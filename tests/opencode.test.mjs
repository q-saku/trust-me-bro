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
