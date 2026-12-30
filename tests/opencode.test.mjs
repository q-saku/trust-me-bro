import fs from 'node:fs';
import {join} from 'node:path';
import test from 'node:test';
import assert from 'node:assert/strict';
import { register } from '../src/opencode/main.mjs';
import { project } from './support.mjs';

test('OpenCode scopes each turn, annotates tools, leaves other agents untouched',async t=>{
  const {d,cwd}=project(t,'opencode');
  const hooks={};
  let disposed=0;
  const hook=async(k,h)=>{hooks[k]=h;return {dispose(){disposed++}}};
  const close=await register({
    session:{hook,get:async({sessionID})=>({location:{directory:sessionID==='elsewhere'?'/':cwd}})},
    location:{directory:cwd},tool:{hook},event:{async *subscribe(){}}
  },d);
  async function turn(sessionID,id,content,modelID='demo',agent='precise') {
    const event={agent,sessionID,system:[],messages:[{id,role:'user',content}],model:{providerID:'local',modelID}};
    await hooks.context(event);
    await hooks.context(event);
    return event.system;
  }
  assert.equal((await turn('a','1','hi')).length,2);
  assert.equal((await turn('elsewhere','1','hi')).length,1);
  assert.equal((await turn('a2','1','hi','demo','build')).length,0);
  await turn('b','2','[allow-han] example');
  const edit=sessionID=>hooks['execute.before']({sessionID,agent:'precise',tool:'edit',input:{newString:'中'}});
  await assert.rejects(edit('a'),/HAN_CHECK/);
  await edit('b');
  await turn('b','3','next');
  await assert.rejects(edit('b'),/HAN_CHECK/);
  const e={agent:'precise',sessionID:'a',tool:'read',status:'completed',result:{content:'text'}};
  await hooks['execute.after'](e);
  assert.match(e.result.content,/QGUARD SUCCESS/);
  await turn('a','4','other','different');
  await edit('a');
  e.result.content='untouched';
  await hooks['execute.after'](e);
  assert.equal(e.result.content,'untouched');
  await close();
  assert.equal(disposed,3);
});


test('OpenCode keeps a per-session base and replays file changes only on the matching turns', async t=>{
  const {d,cwd}=project(t,'opencode');
  const hooks={},hook=async(k,h)=>{hooks[k]=h;return {dispose(){}}};
  const close=await register({session:{hook,get:async()=>({location:{directory:cwd}})},
    location:{directory:cwd},tool:{hook},event:{async *subscribe(){}}},d);
  t.after(close);
  const turns=[];
  async function view(sessionID='a') {
    const e={agent:'precise',sessionID,system:[],messages:structuredClone(turns),model:{providerID:'local',modelID:'demo'}};
    await hooks.context(e);
    return e;
  }
  turns.push({role:'user',id:'1',content:'first'});
  const old=await view();
  fs.writeFileSync(join(cwd,'add.py'),'never read this');
  turns.push({role:'user',id:'2',content:[{type:'text',text:'changes'}]});
  const next=await view();
  assert.deepEqual(old.system,next.system);
  assert.deepEqual(next.messages[0],turns[0]);
  assert.match(next.messages[1].content[0].text,/\+ add\.py/);
  assert.deepEqual(next,await view());
  assert.doesNotMatch(JSON.stringify(next),/never read this/);
  assert.match(JSON.stringify((await view('b')).system),/add\.py/);
  fs.renameSync(join(cwd,'add.py'),join(cwd,'new.py'));
  turns.push({role:'user',id:'3',content:'third'});
  const last=await view();
  assert.deepEqual(last.messages.slice(0,2),next.messages);
  assert.match(last.messages[2].content,/- add\.py\n\+ new\.py/);
  fs.writeFileSync(join(cwd,'.qwen-no-map'),'');
  turns.push({role:'user',id:'4',content:'end'});
  const off=await view();
  assert.deepEqual(off.messages,turns);
  assert.doesNotMatch(JSON.stringify(off.system),/new\.py|server\.py/);
});
