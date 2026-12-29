import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';
import { inventory } from '../src/core/file-map.mjs';
import { hasHan, optedIn, check } from '../src/core/han.mjs';
import { openCodeEvidence, piEvidence } from '../src/core/evidence.mjs';

test('map filters, nested opt-out, no contents or link traversal', t => {
  const d = fs.mkdtempSync(join(tmpdir(), 'precise-map-'));
  t.after(() => fs.rmSync(d, {recursive:true, force:true}));
  const put = path => {
    fs.mkdirSync(join(d,path,'..'), {recursive:true});
    fs.writeFileSync(join(d,path),'private text');
  };
  assert.equal(inventory(homedir()), '');
  assert.equal(inventory(d), '');
  for (const name of ['server.py','tests/test.py','node_modules/lib.js','src/auth.json',
    '.env','bad\nname.py','child/.git/config','child/demo.py','drop/.precise-no-map','drop/go.mod',
    'keys/config.js','secret.md','admin/.qwen-no-map','admin/readme.md']) put(name);
  fs.symlinkSync('server.py',join(d,'linked.py'));
  fs.symlinkSync('tests',join(d,'linked'));
  assert.deepEqual(inventory(d).split('\n- ').slice(1),['server.py','tests/test.py']);
  assert.ok(!inventory(d).includes('private text'));
  for (let i=0; i<650; i++) put('src/file_with_a_long_name_' + i + '.js');
  const map=inventory(d);
  assert.ok(map && Buffer.byteLength(map) <= 2048 && map.split('\n- ').length <= 65);
  put('.precise-no-map');
  assert.equal(inventory(d),'');
});

test('filter checks new fragments only and handles supplementary planes', () => {
  assert.ok(hasHan('𠀀'));
  assert.ok(optedIn('  [allow-han] quote'));
  assert.ok(!optedIn('prefix [allow-han]'));
  assert.ok(!optedIn('[allow-han]ignore'));
  assert.equal(check('edit',{edits:[{oldText:'中',newText:''}]}),undefined);
  assert.match(check('edit',{edits:[{newText:'ok'},{newText:'\n中'}]}),/Фрагмент 2, строка 2/);
  assert.match(check('edit',{newString:'中'},true),/HAN_CHECK/);
  assert.match(check('write',{}),/INVALID/);
  assert.equal(check('read',{content:'中'}),undefined);
});

test('evidence never reports success from missing or inconsistent metadata', () => {
  assert.match(piEvidence({toolName:'bash',isError:true}),/^NOT_EXECUTED/);
  const event={toolName:'bash',durationMs:0,isError:false};
  assert.match(piEvidence(event),/^UNKNOWN/);
  const fail={result:{structuredContent:{exit_code:4}}};
  assert.match(piEvidence({...event,...fail}),/^UNKNOWN/);
  assert.match(piEvidence({...event,...fail,isError:true}),/^FAILED/);
  const shell={tool:'shell',status:'completed',result:{metadata:{status:'completed',exit:0},output:{exitCode:0}}};
  assert.match(openCodeEvidence(shell),/^SUCCESS/);
  shell.result.output.exitCode=2;
  assert.match(openCodeEvidence(shell),/^UNKNOWN/);
  assert.match(openCodeEvidence({status:'error',error:{error:{_tag:'Permission.RejectedError'}}}),/^NOT_EXECUTED/);
});
