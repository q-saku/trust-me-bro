import test from 'node:test';
import assert from 'node:assert/strict';
import {project} from './support.mjs';
import {register as pi} from '../src/pi/main.mjs';
import {register as oc} from '../src/opencode/main.mjs';

const command = 'python3 -B -m unittest discover -s tests -v';
const log = (ok=true) => 'test_a (demo.A) ... '+(ok?'ok':'FAIL')+'\n'+'-'.repeat(70)+
  '\nRan 1 test in 0.001s\n\n'+(ok?'OK':'FAILED (failures=1)')+'\n';
const facts = x => JSON.stringify(x).match(/\[Факты unittest\][^"]*/g) || [];

function session(t) {
  const {d,cwd}=project(t,'pi');
  const hooks={}, ctx={cwd,model:{provider:'local',id:'demo'},ui:{setStatus(){}}};
  pi({on:(e,h)=>(hooks[e]??=[]).push(h),registerCommand(){}},d);
  const emit=(event,e)=>{for(const h of hooks[event]||[])h(e,ctx)};
  emit('session_start',{});
  emit('before_agent_start',{systemPrompt:'base',messageType:'user',prompt:'fix'});
  const messages=[{role:'user',content:'fix'}];
  function step(name,args={},code=0,text='',id=String(messages.length)) {
    const item={toolCallId:id,toolName:name,isError:code!==0,durationMs:25};
    const content=[{type:'text',text}];
    emit('tool_execution_end',{...item,result:{structuredContent:{exit_code:code},content}});
    messages.push({role:'assistant',content:[{type:'toolCall',id,name,arguments:args}]},
      {...item,role:'toolResult',content});
  }
  function view(){
    let e={messages};
    for(const h of hooks.context) e=h(e,ctx)||e;
    return facts(e.messages);
  }
  return {ctx,messages,step,view};
}

test('Pi links the latest run to the edit and invalidates it on another write',t=>{
  const {step,view,messages,ctx}=session(t);
  step('bash',{command},1,log(false));
  step('edit',{path:'server.py'});
  assert.deepEqual(view(),[]);
  step('bash',{command},0,log());
  assert.equal(view().length,1);
  assert.match(view()[0],/до правок — 0\/1 .*после — 1\/1/);
  assert.deepEqual(facts(messages),[]);
  step('write',{path:'server.py'});
  assert.equal(view().length,2);
  assert.match(view()[0],/после — 1\/1/);
  assert.match(view().at(-1),/после — нет подтверждения/);
  ctx.model.id='other';
  assert.deepEqual(view(),[]);
});

test('Pi ignores unknown commands, missing receipts and ambiguous ordering',t=>{
  for (const reason of ['command','receipt','parallel','other turn','reused id']) {
    const {step,view,messages}=session(t);
    step('edit',{path:'server.py'});
    step('bash',{command:reason==='command'?command+' || true':command},0,log(),reason==='reused id'?'1':undefined);
    if(reason==='receipt') messages.at(-1).durationMs++;
    if(reason==='parallel') messages[1].content.push({type:'toolCall',id:'extra',name:'write'});
    if(reason==='other turn') messages.push({role:'user',content:'next'});
    assert.deepEqual(view(),[],reason);
  }
});

test('Pi never reuses a green count after a contradictory or partial run',t=>{
  for (const [status,text] of [[1,log()],[0,log(false)],[0,log()+log()],[0,'OK'],[0,log().replace('1 test','2 tests')]]) {
    const {step,view}=session(t);
    step('edit',{path:'server.py'});
    step('bash',{command},0,log());
    step('bash',{command},status,text);
    assert.equal(view().length,2);
    assert.match(view()[0],/после — 1\/1/);
    assert.match(view().at(-1),/после — нет подтверждения/);
  }
});

test('OpenCode requires matching shell metadata, agent and session',async t=>{
  const {d,cwd}=project(t,'opencode');
  const hooks={};
  const hook=async(k,h)=>{hooks[k]=h;return {dispose(){}}};
  const close=await oc({session:{hook,get:async()=>({location:{directory:cwd}})},
    location:{directory:cwd},tool:{hook},event:{async *subscribe(){}}},d);
  t.after(close);
  for (const mode of ['ok','other','truncated','mismatch','other id','next user','changed command']) {
    const e={agent:mode==='other'?'build':'precise',sessionID:mode,model:{providerID:'local',modelID:'demo'}};
    const msgs=[{role:'user',id:'u',content:'fix'}];
    const view=async()=>{
      const q={...e,messages:structuredClone(msgs),system:[]};
      await hooks.context(q);
      return facts(q.messages);
    };
    await view();
    for(const [name,input] of [['edit',{path:'server.py',oldString:'old',newString:'new'}],['shell',{command}]]){
      const id=name+'1', ev={...e,id,tool:name,input};
      await hooks['execute.before'](ev);
      const text=name==='shell'?log():'edited';
      const result={content:[{type:'text',text}],metadata:name==='shell'?
        {status:'completed',truncated:mode==='truncated',exit:mode==='mismatch'?1:0}:{files:[{file:'server.py'}]},
        output:{exitCode:0,truncated:false,output:text}};
      await hooks['execute.after']({...ev,status:'completed',result});
      msgs.push({role:'assistant',content:[{type:'tool-call',name,id,input}]},
        {role:'tool',content:[{type:'tool-result',name,id,result:{type:'content',value:result.content}}]});
    }
    if(mode==='other id') e.sessionID='absent';
    if(mode==='next user') msgs.push({role:'user',id:'u2',content:'next'});
    if(mode==='changed command') msgs.at(-2).content[0].input.command='different';
    const notes=await view();
    if(mode==='ok') assert.match(notes[0],/после — 1\/1/);
    else assert.deepEqual(notes,[],mode);
  }
});
