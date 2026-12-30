// SPDX-License-Identifier: Apache-2.0
// Backend for install.sh. Keep format 1 byte-compatible with install.py.
import fs from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash, randomUUID } from 'node:crypto';
import { isDeepStrictEqual as same } from 'node:util';

const root = fileURLToPath(new URL('../', import.meta.url));
const version = fs.readFileSync(join(root, 'VERSION'), 'utf8').trim();
const common = ['VERSION', 'LICENSE', 'rules/core.md', 'rules/research.md', 'rules/language.md',
  'src/core/file-map.mjs', 'src/core/evidence.mjs', 'src/core/han.mjs', 'src/core/profile.mjs', 'src/core/requested.mjs', 'src/core/ledger.mjs'];
const clients = {
  pi: {
    dir: '.pi/agent/extensions', loader: 'src/pi/extension.js',
    files: ['src/pi/main.mjs', 'src/pi/qguard.mjs', 'src/pi/requested.mjs', 'src/pi/ledger.mjs'],
    legacy: ['qwen-guard.js', 'zz-qwen-map-han.js']
  },
  opencode: {
    dir: '.config/opencode/plugins', loader: 'src/opencode/plugin.js',
    files: ['rules/audit.md', 'src/opencode/main.mjs', 'src/opencode/evidence.mjs', 'src/opencode/requested.mjs', 'src/opencode/ledger.mjs'],
    legacy: ['precise-evidence.js', 'precise-map-han.js']
  }
};
const oc = '.config/opencode/opencode.json';
const encode = value => Buffer.from(JSON.stringify(value, null, 2) + '\n');
const digest = data => createHash('sha256').update(data).digest('hex');
const isObject = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const stat = p => fs.lstatSync(p, {throwIfNoEntry:false});
function requireThat(ok, message) {
  if (!ok) throw new Error(message);
}

// Keep offsets of object members to splice just agents.precise. Parsing and
// re-serializing the whole config could lose precision or reformat credentials.
function decode(raw) {
  let text, value;
  try {
    text = new TextDecoder('utf-8', {fatal:true, ignoreBOM:true}).decode(raw);
    value = JSON.parse(text);
  } catch {
    throw new Error('Expected strict UTF-8 JSON. JSONC is not rewritten.');
  }
  const tokens = text.matchAll(/"(?:[^"\\]|\\.)*"|[{}[\],:]|[^\s{}[\],:"]+/gu);
  let token = tokens.next().value;
  function take() {
    const current = token;
    token = tokens.next().value;
    return current;
  }
  function walk() {
    const open = take();
    const node = {start:open.index, end:open.index + open[0].length};
    if (open[0] !== '{' && open[0] !== '[') return node;
    const fields = new Map();
    const object = open[0] === '{';
    while (token[0] !== '}' && token[0] !== ']') {
      if (object) {
        const key = take();
        const name = JSON.parse(key[0]);
        requireThat(!fields.has(name), 'Duplicate JSON keys, refusing to merge');
        take(); // colon, validated by JSON.parse
        fields.set(name, {key:key.index, ...walk()});
      } else walk();
      if (token[0] === ',') take();
    }
    node.end = take().index + 1;
    if (object) node.fields = fields;
    return node;
  }
  return {text, value, tree:walk()};
}

function splice(text, parent, key, value) {
  const prop = parent.fields.get(key);
  if (!prop) {
    const at = parent.start + 1;
    return text.slice(0, at) + JSON.stringify(key) + ':' + JSON.stringify(value)
      + (parent.fields.size ? ',' : '') + text.slice(at);
  }
  if (value !== null)
    return text.slice(0, prop.start) + JSON.stringify(value) + text.slice(prop.end);
  let lo = prop.key, hi = prop.end;
  const comma = text.slice(hi).match(/^\s*,/);
  if (comma) hi += comma[0].length;
  else if (parent.fields.size > 1) lo = text.lastIndexOf(',', lo);
  return text.slice(0, lo) + text.slice(hi);
}

const agent = s => ({mode:'primary', description:'Precise Agent', model:s.provider + '/' + s.model});
function merge(raw, prior, desired, meta) {
  const {text, value:cfg, tree} = decode(raw ?? Buffer.from('{}\n'));
  requireThat(isObject(cfg) && (!Object.hasOwn(cfg, 'agents') || isObject(cfg.agents)),
    'Expected an OpenCode Desktop 2.x agents object');
  requireThat(!Object.hasOwn(cfg,'agent') && !Object.hasOwn(cfg,'provider'), 'OpenCode 1.x is unsupported');
  const agents = cfg.agents ?? {};
  if (prior) {
    requireThat(same(agents.precise, agent(prior.settings)), 'agents.precise changed or missing.');
  } else requireThat(!Object.hasOwn(agents, 'precise'), 'agents.precise already exists.');
  meta.created_config = prior ? prior.created_config : raw === null;
  meta.created_agents = prior ? prior.created_agents : !tree.fields.has('agents');
  let updated;
  if (!desired && meta.created_agents && Object.keys(agents).length === 1) {
    delete cfg.agents;
    if (meta.created_config && !Object.keys(cfg).length) return null;
    updated = splice(text, tree, 'agents', null);
  } else if (!tree.fields.has('agents')) {
    cfg.agents = {precise:agent(desired)};
    updated = splice(text, tree, 'agents', cfg.agents);
  } else {
    if (desired && same(agents.precise, agent(desired))) return raw;
    if (desired) agents.precise = agent(desired);
    else delete agents.precise;
    updated = splice(text, tree.fields.get('agents'), 'precise', agents.precise ?? null);
  }
  const bytes = Buffer.from(updated);
  requireThat(same(decode(bytes).value, cfg), 'Configuration merge failed.');
  return bytes;
}

function read(path) {
  const st = stat(path);
  if (!st) return null;
  requireThat(st.isFile() && st.nlink === 1, 'Expected a regular file without links: ' + path);
  return fs.readFileSync(path);
}

// Reject symlinked parents before reading and immediately before each write.
function parents(home, key, created) {
  let dir = home;
  for (const part of dirname(key).split('/')) {
    dir = join(dir, part);
    const st = stat(dir);
    if (st) requireThat(st.isDirectory(), 'Unexpected symlink or file: ' + dir);
    else if (created) {
      fs.mkdirSync(dir, {mode:0o700});
      created.push(dir);
    } else break;
  }
}

function plan(home, client, desired) {
  const base = '.config/precise-agent/' + client;
  const spec = clients[client], entry = spec.dir + '/precise-agent.js';
  const index = base + '/manifest.json';
  const files = new Map([...common, ...spec.files].map(p => [base + '/' + p, fs.readFileSync(join(root,p))]));
  files.set(base + '/profile.json', encode(desired));
  files.set(entry, fs.readFileSync(join(root, spec.loader)));
  for (const key of [...files.keys(), index, ...(client === 'opencode' ? [oc] : [])])
    parents(home, key);
  const original = read(join(home, index));
  const prior = original ? decode(original).value : null;
  if (original) {
    requireThat(prior?.format === 1 && prior.settings?.client === client && isObject(prior.files),
      'Invalid ownership manifest');
    const keys = Object.keys(prior.files).sort();
    const expected = [...files.keys()].sort();
    const previous = expected.filter(k => !k.endsWith('/ledger.mjs'));
    const old = previous.filter(k => !k.endsWith('/requested.mjs'));
    requireThat([expected, previous, old].some(list => same(keys, list) || same(keys, list.filter(k => k !== base + '/LICENSE'))),
      'Unexpected manifest file set');
    if (client === 'opencode')
      requireThat(typeof prior.created_agents === 'boolean' && typeof prior.created_config === 'boolean',
        'Invalid OpenCode manifest');
  } else if (!desired) return [];
  if (desired) for (const old of spec.legacy)
    requireThat(!stat(join(home, spec.dir, old)), 'Legacy extension detected: ' + old);

  const changes = [];
  function record(key, before, after) {
    if (!same(before, after)) changes.push({key, before, after});
  }
  const meta = {format:1, version, settings:desired, files:{}};
  for (const [key, data] of files) {
    const managed = prior && Object.hasOwn(prior.files,key);
    if (!managed && !desired) continue;
    const before = read(join(home,key));
    if (managed)
      requireThat(before && digest(before) === prior.files[key], 'Managed file missing or locally modified: ' + key);
    else requireThat(before === null, 'File already exists: ' + key);
    meta.files[key] = digest(data);
    record(key, before, desired ? data : null);
  }
  if (client === 'opencode') {
    requireThat(!stat(join(home, oc+'c')), 'Merge JSONC manually before installing');
    const before = read(join(home, oc));
    record(oc, before, merge(before, prior, desired, meta));
  }
  record(index, original, desired ? encode(meta) : null);
  return changes;
}

function replace(path, bytes, mode) {
  if (bytes === null) return fs.unlinkSync(path);
  const tmp = join(dirname(path), '.precise-' + randomUUID());
  const fd = fs.openSync(tmp, 'wx', 0o600);
  try {
    try {
      fs.writeFileSync(fd,bytes);
      fs.fchmodSync(fd,mode);
      fs.fsyncSync(fd);
    } finally { fs.closeSync(fd); }
    fs.renameSync(tmp,path);
  } catch (error) {
    fs.rmSync(tmp, {force:true});
    throw error;
  }
}

function apply(home, changes) {
  const written = [], created = [];
  try {
    for (const item of changes) {
      const {key, before, after} = item;
      parents(home,key,created);
      const path = join(home,key);
      requireThat(same(read(path), before), 'File changed during installation: ' + key);
      const mode = before === null ? 0o600 : stat(path).mode & 0o777;
      replace(path,after,mode);
      written.push({...item, path, mode});
    }
  } catch (error) {
    const skipped = [];
    for (const {key, path, before, after, mode} of written.reverse()) {
      try {
        parents(home,key);
        if (!same(read(path), after)) skipped.push(key);
        else replace(path,before,mode);
      } catch { skipped.push(key); }
    }
    for (const dir of created.reverse()) {
      try { fs.rmdirSync(dir); } catch { /* Leave non-empty directories alone. */ }
    }
    if (skipped.length) console.error('Rollback incomplete: ' + skipped.join(', '));
    throw error;
  }
}

function main(args) {
  const [client,target,han,map,verbose,mode,remove,requested] = args;
  requireThat(args.length === 8 && Object.hasOwn(clients, client) &&
    [han,map,verbose,remove,requested].every(v => v === '0' || v === '1') &&
    ['preview','apply'].includes(mode), 'Run sh install.sh --help.');
  const pos = target.indexOf('/');
  const provider = target.slice(0,pos), model = target.slice(pos+1);
  const valid = id => [...id].length <= 256 && id.split('/').every(p => p && p !== '.' && p !== '..');
  if (remove === '1') requireThat(!target && han==='0' && map==='1' && requested==='0', 'Unexpected removal options');
  else requireThat(pos > 0 && valid(provider) && valid(model) &&
    /^[\p{L}\p{N}_.-]+$/u.test(provider) && /^[\p{L}\p{N}_./:@+-]+$/u.test(model),
    'Specify valid provider/model IDs');
  requireThat(process.env.HOME?.startsWith('/'), 'Expected an absolute HOME');
  const home = fs.realpathSync(process.env.HOME);
  requireThat(home !== '/' && stat(home).isDirectory(), 'Invalid HOME');
  const desired = remove === '1' ? null : {client,provider,model,han:han==='1',map:map==='1'};
  if (requested === '1') desired.requested = true;
  const changes = plan(home,client,desired);
  console.log(['Precise ' + version,client,target || 'remove',desired?.map && 'map',
    desired?.han && 'Han',desired?.requested && 'requested'].filter(Boolean).join(' · '));
  if (!changes.length) return console.log('No changes.');
  const base = '.config/precise-agent/' + client + '/';
  const internal = changes.filter(c => c.key.startsWith(base)).length;
  if (verbose === '0' && internal) console.log('~ ' + base.slice(0,-1) + ' (' + internal + ' managed files)');
  for (const {key,before,after} of changes) {
    if (verbose === '0' && key.startsWith(base)) continue;
    console.log((!before ? '+ ' : !after ? '- ' : '~ ') + key + (key===oc ? ' (agents.precise only)' : ''));
  }
  if (mode === 'apply') {
    apply(home,changes);
    console.log('Applied. Start a new client session.');
  } else console.log('Preview only. Repeat with --apply to write.');
}

try { main(process.argv.slice(2)); }
catch (error) {
  console.error('No installation completed: ' + error.message);
  process.exitCode = 1;
}
