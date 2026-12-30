// SPDX-License-Identifier: Apache-2.0
import { isDeepStrictEqual as same } from 'node:util';
import { countTests, note, unit } from '../core/ledger.mjs';

// One instance per session and user turn. Never trust a previous chat transcript alone.
export function createLedger() {
  const receipts=new Map();
  let pending, invalid=false;
  function before(e) {
    if (invalid || e.tool==='read') return;
    if (!e.id || pending || e.codemode || receipts.has(e.id)) { invalid=true; return; }
    pending={id:e.id,tool:e.tool,input:structuredClone(e.input)};
  }
  function after(e) {
    if (invalid || e.tool==='read') return;
    const r=e.result;
    if (!pending || e.id!==pending.id || e.tool!==pending.tool || !same(pending.input,e.input)
        || e.status!=='completed' || !Array.isArray(r?.content)) { invalid=true; return; }
    let action;
    if (e.tool==='shell' && e.input?.command===unit) {
      const code=r.metadata?.exit, output=r.output;
      if (r.metadata?.status!=='completed' || r.metadata.truncated!==false ||
          ![0,1].includes(code) || output?.exitCode!==code || output.truncated!==false ||
          typeof output.output!=='string' || !r.content.some(p=>p.type==='text' && p.text===output.output)) {
        invalid=true;
        return;
      }
      action={kind:'test',count:countTests(code,output.output)};
    } else if (['edit','write'].includes(e.tool) && r.metadata?.files?.length) {
      action={kind:'edit',path:e.input?.path};
    } else { invalid=true; return; }
    receipts.set(e.id,{...pending,action});
    pending=undefined;
  }
  function attach(messages) {
    if (invalid || pending || !receipts.size) return;
    const user=messages.findLastIndex(m=>m.role==='user');
    if (user<0 || !messages[user].id) return;
    const actions=[], ids=receipts.keys();
    let expected;
    for (const m of messages.slice(user+1)) {
      if (m.role==='assistant') {
        if (expected) return;
        for (const call of Array.isArray(m.content)?m.content:[]) {
          if (call.type!=='tool-call' || call.name==='read') continue;
          const rec=receipts.get(call.id);
          if (expected || !rec || ids.next().value!==call.id || call.providerExecuted ||
              rec.tool!==call.name || !same(rec.input,call.input)) return;
          expected=rec;
        }
      } else if (m.role==='tool' && Array.isArray(m.content)) {
        for (const part of m.content) {
          if (part.type!=='tool-result' || part.name==='read') continue;
          if (!expected || part.id!==expected.id || part.name!==expected.tool || part.providerExecuted ||
              part.result?.type!=='content' || !Array.isArray(part.result.value)) return;
          actions.push({...expected.action,index:part});
          expected=undefined;
        }
      }
    }
    if (expected || actions.length!==receipts.size) return;
    const entry=note(actions);
    if (!entry) return;
    const part=entry.index;
    if (!part.result.value.some(p=>p.text===entry.text))
      part.result={...part.result,value:[...part.result.value,{type:'text',text:entry.text}]};
  }
  return {before,after,attach};
}
