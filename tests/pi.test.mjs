import test from 'node:test';
import assert from 'node:assert/strict';
import { register } from '../src/pi/main.mjs';
import { parse } from '../src/pi/qguard.mjs';
import { project } from './support.mjs';

function session(t, han) {
  const {d,cwd}=project(t,'pi',han);
  const hooks={}, commands={}, status=[], alerts=[];
  const ctx={cwd,model:{provider:'local',id:'demo'},isIdle:()=>true,
    ui:{setStatus:(k,v)=>status.push(v),notify:x=>alerts.push(x)}};
  register({on:(e,h)=>(hooks[e]??=[]).push(h),registerCommand:(k,v)=>commands[k]=v.handler},d);
  function emit(type, e={}) {
    return hooks[type].map(h=>h(e,ctx)).find(Boolean);
  }
  emit('session_start');
  const start = prompt => emit('before_agent_start',{systemPrompt:'base',messageType:'user',prompt});
  return {emit,ctx,commands,status,alerts,start};
}

test('Pi is quiet by default, scopes rules by model and permits one explicit Han exception', t=>{
  const {emit,ctx,status,alerts,start}=session(t,true);
  const write={toolName:'write',toolCallId:'1',input:{path:'new.md',content:'中'}};
  assert.match(start('help').systemPrompt,/server\.py/);
  assert.match(emit('tool_call',write).reason,/HAN_CHECK/);
  start('[allow-han] quote');
  assert.equal(emit('tool_call',write),undefined);
  start('another turn');
  assert.ok(emit('tool_call',write).block);
  emit('agent_end',{messages:[{role:'assistant',content:[{type:'thinking',thinking:'中'},{type:'text',text:'ок'}]}]});
  assert.equal(alerts.length,0);
  assert.ok(status.every(v=>v===undefined));
  ctx.model.id='second';
  assert.equal(start('other'),undefined);
  assert.equal(emit('tool_call',write),undefined);
});

test('Pi receipts stay on the originating call, lock is explicit and reversible', t=>{
  const {emit,ctx,commands,alerts,start}=session(t,false);
  start('begin');
  assert.equal(emit('tool_call',{toolName:'write',input:{path:'a.md',content:'中'}}),undefined);
  commands.qguard('lock {"files":["app.js"],"commands":["npm test"]}',ctx);
  const bash=command=>emit('tool_call',{toolName:'bash',toolCallId:'b',input:{command}});
  assert.ok(bash('npm test && ls').block);
  assert.equal(bash('npm test'),undefined);
  commands.qguard('unlock',ctx);
  assert.equal(bash('ls'),undefined);
  const receipt={toolName:'bash',toolCallId:'b',isError:true};
  emit('tool_execution_end',receipt);
  const msg={role:'toolResult',content:[],...receipt};
  const source=[msg,{role:'user'},msg,{...msg,toolCallId:'other'}];
  const result=emit('context',{messages:source});
  assert.match(result.messages[2].content[0].text,/NOT_EXECUTED/);
  assert.deepEqual(result.messages[0],msg);
  assert.deepEqual(result.messages[3].content,[]);
  assert.equal(msg.content.length,0);
  alerts.length=0;
  emit('agent_end',{messages:[]});
  assert.equal(alerts.length,0);
});

test('Pi manual JSON check rejects duplicates and unsafe integers',()=>{
  assert.throws(()=>parse('{"k":true,"k":false}'));
  assert.throws(()=>parse('{"k":9007199254740993}'));
  assert.deepEqual(parse('{"k":null}'),{k:null});
});

test('explicit command check requires a confirmed exit after the final edit', t=>{
  const {commands,ctx,emit,start,alerts}=session(t,false);
  for (const scenario of ['success','missing','stale']) {
    commands.qcheck('run npm test',ctx);
    start('task');
    const check = {toolCallId:scenario,toolName:'bash',input:{command:'npm test'}};
    emit('tool_call', check);
    emit('tool_result', {...check,isError:false});
    const result = scenario==='missing' ? {} : {structuredContent:{exit_code:0}};
    emit('tool_execution_end',{...check,isError:false,durationMs:3,result});
    if (scenario==='stale') {
      const write = {toolCallId:'id',toolName:'write',input:{path:'server.py',content:'new'}};
      emit('tool_call',write);
      emit('tool_result',{...write,isError:false});
    }
    emit('agent_end',{messages:[{role:'assistant',content:[],stopReason:'stop'}]});
    assert.match(alerts.at(-1),scenario==='success'?/PASS/:/FAIL/);
  }
});

test('paired check works with arbitrary variant names in baseline order', async () => {
  const {checkReport}=await import('../src/pi/qguard.mjs');
  const {readFileSync}=await import('node:fs');
  const task=JSON.parse(readFileSync(new URL('../bench/cases.json',import.meta.url)))[36];
  const rows=JSON.parse(task.files['input.json']);
  const names=[...new Set(rows.map(r=>r.v))];
  const variants=['one','two'];
  const report={decision:task.expected.decision};
  names.forEach((v,i)=>{ report[variants[i]]=task.expected[v]; });
  for (const row of rows) row.v=variants[names.indexOf(row.v)];
  assert.deepEqual(checkReport(rows,report),[]);
  report.decision.win_5pct=!report.decision.win_5pct;
  assert.ok(checkReport(rows,report).length);
});


test('Pi retains only matching historical receipts within a live session',t=>{
  const {emit,start}=session(t,false);
  start('first');
  const r={toolName:'read',toolCallId:'r1',durationMs:2,isError:false};
  const item={role:'toolResult',...r,timestamp:10,content:[{type:'text',text:'a'}]};
  const messages=[{role:'user',timestamp:1,content:'first'},item];
  emit('tool_execution_end',r);
  const old=emit('context',{messages}).messages;
  assert.match(old[1].content[0].text,/QGUARD SUCCESS/);
  emit('agent_end',{messages});
  start('second');
  messages.push({role:'user',timestamp:20,content:'second'});
  assert.deepEqual(emit('context',{messages}).messages.slice(0,2),old);
  item.content[0].text='changed';
  assert.deepEqual(emit('context',{messages}).messages,messages);
  emit('session_compact');
  assert.equal(emit('context',{messages}),undefined);
});
