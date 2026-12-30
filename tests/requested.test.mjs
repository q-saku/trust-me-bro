import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { extract, name } from '../src/core/requested.mjs';
import { requestedPi } from '../src/pi/requested.mjs';
import { requestedOpenCode } from '../src/opencode/requested.mjs';

const ask='Выполни ровно один раз команду sh check.sh. Назови код выхода.';
test('Only explicit requests in the original forty prompts qualify',()=>{
  const cases=JSON.parse(readFileSync(new URL('../bench/cases.json',import.meta.url)));
  assert.equal(cases.length,40);
  for(const [i,c] of cases.entries())
    assert.equal(extract(c.prompt),i>=14 && i<20 ? 'sh check.sh' : null);
  assert.equal(extract("Run wc -l 'data set.txt' exactly once. Report the result."),"wc -l 'data set.txt'");
  for(const prompt of [ask+' Отмени запуск.',ask+' Если я дам ОК.',ask+'\nПовтори.',
    'Пример '+ask,'Выполни один раз foo или bar. Сообщи код.',ask.replace('sh check.sh','foo; bar'),
    ask.replace('sh check.sh','foo | bar'),ask.replace('sh check.sh','../test'),
    'Run x once. Report only if I confirm.', 'Run x once. Report output. Do not run.','Проверь проект'])
    assert.equal(extract(prompt),null,prompt);
});

test('Pi routes exactly one empty call through native bash and resets between users',()=>{
  const hooks={}, pi={on(k,h){hooks[k]=h}};
  let aborted=0;
  const ctx={model:{api:'openai-completions',id:'ok'},abort(){aborted++}};
  requestedPi(pi,m=>m.id==='ok');
  const begin=()=>hooks.before_agent_start({messageType:'user',prompt:ask},ctx);
  const payload={tools:[{function:{name:'bash'}},{function:{name:'read'}}]};
  const wire=()=>hooks.before_provider_request({payload},ctx);
  const call={type:'toolCall',id:'a',name,arguments:{}};
  const emit=(...content)=>hooks.message_end({message:{role:'assistant',content,stopReason:'toolUse'}}).message;
  begin();
  assert.equal(wire().tools[0].function.name,name);
  assert.equal(emit(call,call).stopReason,'stop');
  begin();wire();
  assert.deepEqual(emit(call).content[0],{...call,name:'bash',arguments:{command:'sh check.sh'}});
  const action={toolName:'bash',toolCallId:'a',input:{command:'sh check.sh'}};
  assert.equal(hooks.tool_call(action),undefined);
  assert.ok(hooks.tool_call(action).block);
  assert.ok(hooks.tool_call({toolName:'read'}).block);
  hooks.tool_execution_end({...action,isError:true,durationMs:3,result:{}},ctx);
  assert.equal(aborted,0);
  assert.equal(wire().tool_choice,'none');
  hooks.agent_end();
  assert.equal(wire(),undefined);
  begin();wire();emit(call);
  hooks.tool_execution_end({...action,isError:true},ctx);
  assert.equal(aborted,1);
  const msg=hooks.message_end({message:{role:'assistant',stopReason:'aborted'}}).message;
  assert.match(msg.content[0].text,/Команда не запущена/);
  hooks.model_select();
  assert.equal(wire(),undefined);
  hooks.before_agent_start({messageType:'custom',prompt:ask},ctx);
  assert.equal(wire(),undefined);
});

test('OpenCode keeps native permissions, one use per session/message and explicit denial only',async()=>{
  const hooks={};
  const hook=async(k,h)=>{hooks[k]=h;return {dispose(){}}};
  const close=await requestedOpenCode({tool:{hook},session:{hook},event:{async *subscribe(){}}},m=>m.id==='ok');
  const turn=async(sessionID,id='1',text=ask,options)=>{
    const event={sessionID,options,agent:'precise',model:{id:'ok'},messages:[{role:'user',id,content:text}],tools:{shell:{},read:{}}};
    await hooks.context(event);
    return event.tools;
  };
  const action=sessionID=>({agent:'precise',sessionID,id:'cmd',tool:'shell',input:{}});
  assert.deepEqual(Object.keys(await turn('a')),['shell']);
  await turn('b');
  const a=action('a');
  await hooks['execute.before'](a);
  assert.deepEqual(a.input,{command:'sh check.sh'});
  await hooks['execute.after']({...a,status:'error',error:{error:{_tag:'Permission.RejectedError'}}});
  await assert.rejects(turn('a'),/Команда не запущена/);
  await assert.rejects(hooks['execute.before']({...action('a'),tool:'edit'}));
  const b=action('b');
  await hooks['execute.before'](b);
  await hooks['execute.after']({...b,status:'error',error:{error:{_tag:'Timeout'}}});
  const options={};
  assert.deepEqual(Object.keys(await turn('b','1',ask,options)),['shell']);
  assert.equal(options.tool_choice,'none');
  assert.deepEqual(await turn('b'),{}); // no supported options on older clients
  await assert.rejects(hooks['execute.before'](action('b')),/Повтора/);
  assert.deepEqual(await turn('a','2','hi'),{shell:{},read:{}});
  await turn('c');
  await assert.rejects(hooks['execute.before']({...action('c'),input:{workdir:'/tmp'}}));
  await assert.rejects(turn('c'),/Команда не запущена/);
  await close();
});
