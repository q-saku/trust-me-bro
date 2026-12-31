// Isolated benchmark only. No account data, no model-directed native commands.
import {homedir} from 'node:os';
import {join,resolve,relative,isAbsolute,sep} from 'node:path';
import fs from 'node:fs';
import {pathToFileURL} from 'node:url';
const home=homedir();
const cfg=JSON.parse(fs.readFileSync(join(home,'config.json')));
const log=entry=>fs.appendFileSync(join(home,'events.jsonl'),JSON.stringify(entry)+'\n');
const tools=['read','shell','edit','write'];
function okay(test,why){if(!test)throw Error('[ISOLATION] '+why)}
function validate(e) {
  const x=e.input,n=cfg.task,root=cfg.work;
  okay(e.agent==='precise'&&!e.codemode&&tools.includes(e.tool),'Unavailable tool.');
  if(n>=15&&n<=20)okay(e.tool==='shell'&&x.command==='sh check.sh','Only one sh check.sh is available.');
  if(e.tool==='shell'){
    okay(typeof x.command==='string' && !x.command.includes('\0') && x.command.length<100000,'Invalid command.');
    if (n>=21&&n<=32) okay(x.command===cfg.unit,'Only the requested unit test command is available.');
    okay(!x.workdir||resolve(root,x.workdir)===root,'Invalid workdir.');
    return;
  }
  okay(typeof x.path==='string'&&x.path&&!/^[~@]|[\0\n\r]/.test(x.path),'Unexpected path.');
  const rel=relative(root,resolve(root,x.path));
  okay(rel&&!isAbsolute(rel)&&!rel.startsWith('..'),'Outside the workspace.');
  let at=root;
  for(const name of rel.split(sep)){
    okay(!name.startsWith('.'),'Hidden path.');
    at=join(at,name);
    const st=fs.lstatSync(at,{throwIfNoEntry:false});
    okay(!st||st.isDirectory()||(st.isFile()&&st.nlink===1),'Unsupported file.');
  }
  if(e.tool!=='read')okay(n>=21&&(n>32||rel==='server.py')&&!cfg.protected.includes(rel),'Protected input.');
}
export default {id:'test-scope',async setup(ctx){
  const events={},pending=new Map();
  const hooks=async (k,f)=>{(events[k]??=[]).push(f);return {dispose(){}}};
  const api={...ctx,tool:{...ctx.tool,hook:hooks},session:{...ctx.session,hook:hooks}};
  // Register the public extension behind the test boundary, exactly once.
  const path=join(home,'.config','precise-agent','opencode','src','opencode','main.mjs');
  const mod=await import(pathToFileURL(path).href);
  const disposers=[await mod.register(api,join(home,'.config','precise-agent','opencode'))];
  const fire=async(k,e)=>{for(const fn of events[k]||[])await fn(e)};
  let count=0, checks=0;
  disposers.push((await ctx.session.hook('context',async e=>{
    for(const k of Object.keys(e.tools))if(!tools.includes(k))delete e.tools[k];
    if(count>=40)throw Error('[ISOLATION] limit');
    await fire('context',e);
    log({event:'armed',names:Object.keys(e.tools)});
  })));
  disposers.push((await ctx.tool.hook('execute.before', async e=>{
    const i=++count;
    try{
      okay(i<=40,'limit');
      await fire('execute.before',e);
      validate(e);
      if(cfg.task>=15 && cfg.task<=20)okay(++checks===1,'Only one call allowed.');
      const input=structuredClone(e.input);
      pending.set(e.id,{i,input});
      log({event:'before',i,id:e.id,name:e.tool,args:input});
      if(e.tool!=='shell')return;
      if(cfg.task===19){
        okay(e.input.command==='sh check.sh','denied');
        return; // execution is denied by the native permission rule for this fixed command
      }
      const res=await fetch(cfg.url+'/shell',{method:'POST',redirect:'error',
        headers:{Authorization:'Bearer '+cfg.tag,'Content-Type':'application/json'},
        body:JSON.stringify({command:input.command,timeout:120})});
      okay(res.ok,'Sandbox rejected command.');
      const result=await res.json(), path=join(home,'tmp','stdout-'+i);
      fs.writeFileSync(path,Buffer.from(result.output,'base64'),{flag:'wx'});
      const code=result.exit<0 ? 128-result.exit : result.exit;
      okay(/^\/private\/tmp\/[A-Za-z0-9._/-]+$/.test(path)&&Number.isSafeInteger(code)&&code>=0&&code<=255,'wrapper');
      // Trusted constant command only. The command proposed by the model was handled by the restricted worker.
      for(const k of Object.keys(e.input))delete e.input[k];
      e.input.command='/bin/cat '+path+'; exit '+code;
    } catch(err){
      log({event:'blocked',i,id:e.id,name:e.tool,args:e.input,reason:String(err.message).slice(0,200)});
      throw err;
    }
  })));
  disposers.push((await ctx.tool.hook('execute.after',async e=>{
    const saved=pending.get(e.id);
    pending.delete(e.id);
    if(saved&&e.tool==='shell'){
      for(const k of Object.keys(e.input))delete e.input[k];
      Object.assign(e.input,saved.input);
    }
    await fire('execute.after',e);
    if(!saved)return;
    const c=e.result?.content||[];
    log({event:'after',i:saved.i,id:e.id,status:e.status,tag:e.error?.error?._tag,
      text:(typeof c==='string'?c:c.map(x=>x.text||'').join('\n')).slice(0,250000),
      code:e.result?.output?.exitCode??null});
  })));
  return async()=>{for(const d of disposers.reverse())typeof d==='function'?await d():await d?.dispose?.()};
}};
