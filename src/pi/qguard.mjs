import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { piEvidence as evidence } from '../core/evidence.mjs';
import { isDeepStrictEqual as same } from 'node:util';

const MAX = 4 * 1024 * 1024;
function local(root, input) {
  if (typeof input !== 'string' || !input || /^[~@]|[\0\r\n]/.test(input))
    throw Error('Use an unambiguous project path');
  // Normalize only the cwd alias (/var vs /private/var on macOS).
  const physical = fs.realpathSync(root);
  let file = path.resolve(root, input);
  if (physical !== root && file.startsWith(physical + path.sep))
    file = path.join(root, path.relative(physical,file));
  const rel = path.relative(root, file);
  if (!rel || rel === '..' || rel.startsWith('../') || path.isAbsolute(rel))
    throw Error('Path outside the Pi working directory');
  let at = root;
  for (const part of rel.split(path.sep)) {
    at = path.join(at, part);
    const st = fs.lstatSync(at, {throwIfNoEntry:false});
    if (!st) break;
    if (at === file ? !st.isFile() || st.nlink !== 1 : !st.isDirectory())
      throw Error('Links and special files are not allowed');
  }
  // macOS may resolve an existing file with different case.
  return fs.existsSync(file) ? path.join(root, path.relative(physical,fs.realpathSync(file))) : file;
}

function readSmall(root, file) {
  const name = local(root, file);
  if (fs.statSync(name).size > MAX) throw Error('File exceeds 4 MiB');
  return new TextDecoder('utf-8',{fatal:true}).decode(fs.readFileSync(name));
}

export function parse(s) {
  // JSON.parse collapses duplicate properties. Count tokens before accepting a result.
  let seen = 0, tokens = 0;
  const obj = JSON.parse(s, (_, value, context) => {
    if (typeof value === 'number' && (!Number.isFinite(value) ||
        (Number.isInteger(value) && !Number.isSafeInteger(value)) ||
        (context?.source && context.source !== String(value))))
      throw Error('Non-canonical or unsafe number');
    if (value && typeof value === 'object' && !Array.isArray(value)) seen += Object.keys(value).length;
    return value;
  });
  for (const m of s.matchAll(/"(?:[^"\\]|\\.)*"\s*(:)?/g)) if (m[1]) tokens++;
  if (tokens !== seen) throw Error('Duplicate JSON keys');
  return obj;
}

function removed(before, after) {
  if (!before || typeof before !== 'object') return false;
  return !after || typeof after !== 'object' || Array.isArray(before) !== Array.isArray(after) ||
    Object.keys(before).some(k => !Object.hasOwn(after,k) || removed(before[k],after[k]));
}

export function compareMerge(inputs, actual) {
  // Retain every version, including duplicates. Match the complete source object.
  const groups = new Map();
  for (const rows of inputs) {
    if (!Array.isArray(rows)) throw Error('Expected arrays');
    for (const item of rows) {
      if (!item || typeof item.id !== 'string' || !item.id || !Object.hasOwn(item,'status'))
        throw Error('Expected string id and status');
      if (!groups.has(item.id)) groups.set(item.id, []);
      groups.get(item.id).push(item);
    }
  }
  const expected = Object.fromEntries([...groups].map(([id,versions]) => {
    const current = versions.at(-1).status;
    return [id,{versions, current, conflict:versions.some(x => !same(x.status,current))}];
  }));
  return same(actual,expected) ? [] : ['versions/current/conflict'];
}

// Optional validator for paired measurements. Never armed automatically.
export function checkReport(rows,actual) {
  const values=rows.filter(x=>x.phase==='measure'&&x.budget===1024);
  if (!values.length || values.some(x => typeof x.t !== 'string' || !x.t ||
      ['overall','both_valid'].includes(x.t) || !Number.isSafeInteger(x.n) ||
      ![x.ms,x.po,x.score].every(n => Number.isSafeInteger(n) && n>=0 && n<=Number.MAX_SAFE_INTEGER/(100*values.length))))
    throw Error('Unsupported measurement');
  const variants=[...new Set(values.map(x => x.v))];
  if(variants.length!==2 || variants.some(v => typeof v!=='string' || !v || v==='decision'))
    throw Error('Expected exactly two variant names');
  const [baseline,candidate]=variants;
  const groups=new Map();
  for(const x of values){
    const key=JSON.stringify([x.t,x.n]);
    if(!groups.has(key))groups.set(key,new Map());
    const g=groups.get(key);
    if(g.has(x.v)||!variants.includes(x.v)||!Number.isSafeInteger(x.ms)||typeof x.ok!=='boolean')throw Error('invalid pair');
    g.set(x.v,x);
  }
  const bad=[],paired=Object.fromEntries(variants.map(v => [v,[]]));
  for(const [key,g] of groups){
    if(g.size!==2)throw Error('missing pair');
    if(variants.every(v=>g.get(v).ok))for(const v of variants)paired[v].push(g.get(v));
    else bad.push(JSON.parse(key));
  }
  if(bad.length!==1||!paired[baseline].length)throw Error('ambiguous exclusions');
  const sum=(xs,k)=>xs.reduce((s,x)=>s+x[k],0);
  function stats(xs){
    const times=xs.map(x=>x.ms).sort((a,b)=>a-b),n=times.length;
    return {count:n,median_ms:Math.floor((times[(n-1)>>1]+times[n>>1])/2),
      seconds_rounded:Math.round(sum(xs,'ms')/1000),score:sum(xs,'score'),
      format_failures:xs.filter(x=>!x.ok).length,pageouts:sum(xs,'po')};
  }
  if (!sum(paired[baseline],'ms')) throw Error('Zero baseline');
  const expected=Object.fromEntries(variants.map(v => [v,{}]));
  for(const v of variants){
    const xs=values.filter(x=>x.v===v);
    expected[v]=Object.fromEntries([...new Set(xs.map(x=>x.t))].map(t=>[t,stats(xs.filter(x=>x.t===t))]));
    expected[v].overall=stats(xs);expected[v].both_valid=stats(paired[v]);
  }
  expected.decision={excluded_task:bad[0][0],excluded_round:bad[0][1],
    win_5pct:100*sum(paired[candidate],'ms')<=95*sum(paired[baseline],'ms')};
  if (same(actual,expected)) return [];
  if (actual && same({...actual,decision:expected.decision},expected) &&
      same({...actual.decision,win_5pct:expected.decision.win_5pct},expected.decision))
    return ['decision.win_5pct'];
  return ['aggregates/decision'];
}

function armCheck(root, args) {
  if (args === 'json') return {mode:'json'};
  if (/^run [^\r\n]+$/.test(args)) return {mode:'run', command:args.slice(4)};
  const match = /^(merge|paired) (.+)$/.exec(args);
  if (!match) throw Error('Invalid check');
  const mode = match[1], files = parse(match[2]).map(p => local(root,p));
  if (files.length !== (mode === 'merge' ? 3 : 2) || new Set(files).size !== files.length)
    throw Error('Invalid file list');
  const output = files.pop();
  const raw = files.map(p => readSmall(root,p)), inputs = raw.map(parse);
  const validate = result => mode === 'merge' ? compareMerge(inputs,result) : checkReport(inputs[0],result);
  validate(null); // Validate the contract before arming.
  return {mode, files, output, verify() {
    if (raw.some((text,i) => readSmall(root,files[i]) !== text)) return 'source changed';
    return validate(parse(readSmall(root,output))).join(', ');
  }};
}

function lockPolicy(root, args) {
  const obj = parse(args);
  if (Object.keys(obj).some(k => !['files','commands'].includes(k)) ||
      !Array.isArray(obj.files) || !Array.isArray(obj.commands) ||
      !obj.commands.every(s => typeof s === 'string' && s.trim() && !/[\r\n\0]/.test(s)))
    throw Error('Invalid scope');
  return {files:new Set(obj.files.map(p => local(root,p))), commands:new Set(obj.commands)};
}

function snapshot(root, input) {
  try {
    const file = local(root,input.path);
    const s = fs.statSync(file,{bigint:true});
    return [file,input.offset ?? 1,input.limit ?? null,s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs].join('\0');
  } catch { return null; }
}

const deny = reason => ({block:true,reason:'QGUARD: '+reason});
const warn = (e,text) => ({content:[...e.content,{type:'text',text}]});
const status = (ctx,text) => ctx.ui.notify(text, text.includes('FAIL') ? 'warning' : 'info');

export function guard(pi, {selected, prompt, version, features, checkEdit, finish}) {
  const enabled = ctx => selected(ctx.model);
  const label = () => ['Precise ' + version, ...features].join(' · ');
  const receipts = new Map();
  // Historical receipts are display-only and cannot satisfy /qcheck or authorize calls.
  const history = new Map();
  const stamp=m=>createHash('sha256').update(JSON.stringify([
    m.timestamp,m.toolName,m.toolCallId,m.durationMs,m.isError,m.content
  ])).digest('hex');
  for (const event of ['session_start','session_compact','session_tree','model_select','session_shutdown'])
    pi.on(event,()=>history.clear());
  let root, lock, armed, active, last, key, repeats, revision;
  const pending = new Map();
  function resetRead() { key=null; repeats=0; }
  function clear() {
    receipts.clear();
    lock=armed=active=null; last='off'; resetRead(); pending.clear();
  }
  // The footer is empty unless the user explicitly armed a constraint.
  function display(ctx) {
    const flag=(active||armed)?.mode;
    const hint=[lock && 'lock', flag].filter(Boolean).join(' · ');
    ctx.ui.setStatus('precise-agent', enabled(ctx) && hint ? 'Precise · ' + hint : undefined);
  }
  pi.on('session_start',(_,ctx) => {
    clear(); root=path.resolve(ctx.cwd); display(ctx);
  });
  pi.on('model_select',(e,ctx) => {
    if (!enabled({model:e.model}) || !enabled({model:e.previousModel})) clear();
    else if (e.model.provider !== e.previousModel.provider) receipts.clear();
    display(ctx);
  });
  pi.registerCommand('qguard',{
    description:'Precise · статус и ограничения',
    handler(args,ctx) {
      if (!enabled(ctx) || !ctx.isIdle()) return status(ctx,'Precise · выберите настроенную модель и дождитесь её ответа');
      const s=args.trim();
      if (s==='unlock') lock=null;
      else if (s.startsWith('lock ')) {
        try { lock=lockPolicy(root,s.slice(5)); }
        catch { return status(ctx,'QGuard FAIL · политика не изменена, проверь JSON и пути'); }
      } else if (s && s!=='status') return status(ctx,'/qguard status | lock {"files":[],"commands":[]} | unlock');
      display(ctx);
      status(ctx,lock ? label()+' · lock · файлов '+lock.files.size+', команд '+lock.commands.size : label());
    }
  });
  pi.registerCommand('qcheck',{
    description:'Precise · проверка следующей задачи',
    handler(args,ctx) {
      if (!enabled(ctx) || !ctx.isIdle()) return status(ctx,'Precise · выберите настроенную модель и дождитесь её ответа');
      const s=args.trim();
      if (s==='off') { armed=null; last='off'; }
      else if (s && s!=='status') {
        armed=null;
        try { armed=armCheck(root,s); }
        catch { last='FAIL · проверка выключена, проверь формат, пути, размер и схему'; }
      }
      display(ctx); status(ctx,'QCheck · '+(armed?'следующая задача · '+armed.mode:last));
    }
  });
  pi.on('before_agent_start',(e,ctx) => {
    receipts.clear();
    if (!enabled(ctx)) return;
    resetRead(); pending.clear(); revision=0;
    active=null;
    if (e.messageType!=='custom') { active=armed; armed=null; }
    display(ctx);
    const rules = prompt(e, ctx);
    const scope=lock?'\nOnly explicitly allowed file edits and exact shell commands are available. Do not retry denied calls.':'';
    return {systemPrompt:e.systemPrompt+'\n\n'+rules+scope};
  });
  pi.on('tool_call',(e,ctx) => {
    if (!enabled(ctx)) return;
    const {toolName:name,input,toolCallId:id}=e;
    const writing=name==='edit'||name==='write';
    if (writing) {
      const issue = checkEdit(name, input);
      if (issue) return deny(issue);
    }
    if (name!=='read') resetRead();
    let file;
    if (writing || (lock && name==='read')) {
      try { file=local(root,input.path); }
      catch { return deny('Use a regular file inside the working directory. Links are excluded.'); }
      if (writing && active?.files?.includes(file)) return deny('Protected verification input.');
    }
    if (lock) {
      const allowed=writing ? lock.files.has(file) : name==='read' ||
        (name==='bash' && lock.commands.has(input.command));
      if (!allowed) return deny('Outside the explicit scope. Do not retry.');
    }
    if (name==='read') {
      const current=snapshot(root,input);
      if (!current || key!==current) resetRead();
      if (current && repeats>=3) return deny('READ_LOOP: unchanged range already read three times. Use prior results.');
      pending.set(id,{current});
    } else if (writing) {
      const entry={file};
      if (/\.json$/i.test(file)) {
        try { entry.before=parse(readSmall(root,file)); } catch {}
      }
      pending.set(id,entry);
    } else if (name==='bash' && active?.mode==='run' && input.command===active.command) {
      pending.set(id,{revision});
    }
  });
  pi.on('tool_execution_end',(e,ctx) => {
    const entry=pending.get(e.toolCallId);
    pending.delete(e.toolCallId);
    if (!enabled(ctx) || e.parentToolCallId || !['bash','read','edit','write'].includes(e.toolName)) return;
    const text=evidence(e);
    if (e.toolName==='bash' && active?.mode==='run' && entry?.revision !== undefined)
      active.passed=text.startsWith('SUCCESS') ? entry.revision : undefined;
    receipts.set(e.toolCallId,{name:e.toolName,ms:e.durationMs,error:e.isError,text});
  });
  pi.on('context',(e,ctx) => {
    if (!enabled(ctx) || (!receipts.size && !history.size)) return;
    const start=e.messages.findLastIndex(m=>m.role==='user');
    if (start<0) return;
    return {messages:e.messages.map((m,i)=>{
      if (m.role!=='toolResult' || !Array.isArray(m.content)) return m;
      const live=i>start, r=(live ? receipts : history).get(m.toolCallId);
      if (!r || r.name!==m.toolName || r.ms!==m.durationMs || r.error!==m.isError) return m;
      const text='[QGUARD '+r.text+']\n';
      if (m.content[0]?.text===text) return m;
      if (!live) {
        if (m.timestamp!==r.at || stamp(m)!==r.stamp) return m;
      } else if (m.toolCallId && Number.isFinite(m.timestamp)) {
        const previous=history.get(m.toolCallId);
        if (!previous || previous.at!==m.timestamp)
          history.set(m.toolCallId,{...r,at:m.timestamp,stamp:stamp(m)});
        if (history.size>512) history.delete(history.keys().next().value);
      }
      return {...m,content:[{type:'text',text},...m.content]};
    })};
  });
  pi.on('tool_result',(e,ctx) => {
    // Shell status is authoritative only on tool_execution_end.
    if (!enabled(ctx) || e.toolName==='bash') return;
    const entry=pending.get(e.toolCallId);
    pending.delete(e.toolCallId);
    if (!entry) return;
    if (e.toolName==='read') {
      if (e.isError || !entry.current || entry.current!==snapshot(root,e.input)) return resetRead();
      repeats=key===entry.current?repeats+1:1; key=entry.current; return;
    }
    if (e.isError) return;
    revision++; resetRead();
    if (active?.output===entry.file) {
      let issue;
      try { issue=active.verify(); } catch { issue='invalid or unavailable data'; }
      if (issue) return warn(e,'QCHECK FAIL · '+issue+'. Check your result against the original inputs.');
    }
    if (entry.before && typeof entry.before==='object') {
      try {
        if (removed(entry.before,parse(readSmall(root,entry.file))))
          return warn(e,'FIELD_CHECK: JSON keys or list positions disappeared. Verify the removal was requested.');
      } catch { return warn(e,'FIELD_CHECK: JSON preservation could not be verified.'); }
    }
  });
  pi.on('agent_end',(e,ctx) => {
    if (enabled(ctx)) {
      finish(e, ctx);
    }
    receipts.clear();
    if (!enabled(ctx) || !active) return;
    const check=active; active=null;
    let issue='no final answer';
    try {
      const msg=e.messages.findLast(m => m.role==='assistant');
      if (msg?.stopReason==='stop') {
        if (check.mode==='json') {
          const value=parse(msg.content.filter(x=>x.type==='text').map(x=>x.text).join(''));
          issue=value && typeof value==='object' && !Array.isArray(value)?'':'expected one object';
        } else if (check.mode==='run') {
          issue=check.passed===revision?'':'no successful command after the last edit/write';
        } else issue=check.verify();
      }
    } catch { issue='invalid or unavailable data'; }
    last=check.mode+' · '+(issue?'FAIL · '+issue:'PASS');
    display(ctx); status(ctx,'QCheck · '+last);
  });
}
