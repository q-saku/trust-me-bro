// SPDX-License-Identifier: Apache-2.0
import { countTests, notes, unit } from '../core/ledger.mjs';

export function ledgerPi(pi, selected) {
  const receipts=new Map();
  let invalid=false;
  for (const event of ['session_start','model_select','before_agent_start','agent_end']) {
    pi.on(event,()=>{ receipts.clear(); invalid=false; });
  }
  pi.on('tool_execution_end',(e,ctx)=>{
    if (!selected(ctx.model) || e.parentToolCallId || e.toolName==='read') return;
    const {toolCallId:id,toolName:name,isError,durationMs}=e;
    if (!id || receipts.has(id)) { invalid=true; return; }
    const code=e.result?.structuredContent?.exit_code, blocks=e.result?.content;
    const text=Array.isArray(blocks) && blocks.length===1 && blocks[0]?.type==='text'
      && (code!==0)===isError ? blocks[0].text : undefined;
    receipts.set(id,{name,isError,durationMs,count:countTests(code,text)});
  });
  pi.on('context',(e,ctx)=>{
    if (!selected(ctx.model) || invalid || !receipts.size) return;
    const user=e.messages.findLastIndex(m=>m.role==='user');
    if (user<0) return;
    const actions=[], seen=new Set();
    let pending;
    for (const [index,m] of e.messages.entries()) {
      if (index<=user) continue;
      if (m.role==='assistant') {
        if (pending || !Array.isArray(m.content)) return;
        const calls=m.content.filter(c=>c.type==='toolCall' && c.name!=='read');
        if (calls.length>1) return;
        pending=calls[0];
      } else if (m.role==='toolResult' && m.toolName!=='read') {
        const id=m.toolCallId, r=receipts.get(id);
        if (!r || seen.has(id) || pending?.id!==id || pending.name!==r.name || r.name!==m.toolName ||
            typeof r.isError!=='boolean' || r.isError!==m.isError || r.durationMs!==m.durationMs ||
            !Number.isFinite(r.durationMs) || r.durationMs<0) return;
        const args=pending.arguments;
        if (['edit','write'].includes(r.name) && !r.isError)
          actions.push({index,kind:'edit',path:args?.path});
        else if (r.name==='bash' && args?.command===unit)
          actions.push({index,kind:'test',count:r.count});
        else return;
        seen.add(id);
        pending=undefined;
      }
    }
    if (pending || seen.size!==receipts.size) return;
    const entries=notes(actions);
    if (!entries.size || [...entries.keys()].some(i=>!Array.isArray(e.messages[i].content))) return;
    return {messages:e.messages.map((m,i)=>{
      const text=entries.get(i);
      if (!text || m.content.some(p=>p.text===text)) return m;
      return {...m,content:[...m.content,{type:'text',text}]};
    })};
  });
}
