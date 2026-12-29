import { bind, input, description, empty, name } from '../core/requested.mjs';

// Change only the model-facing schema. The original bash tool, its permissions,
// /qguard, /qcheck and the actual command line remain on Pi's normal path.
export function requestedPi(pi, selected) {
  let turn;
  const clear = () => { turn = undefined; };
  for (const event of ['session_start','model_select','agent_end','session_shutdown']) pi.on(event, clear);
  pi.on('before_agent_start', (e,ctx) => {
    clear();
    if (e.messageType==='user' && !e.images?.length && selected(ctx.model) &&
        ctx.model?.api==='openai-completions') {
      const bound = bind(e.prompt);
      if (bound) turn = {...bound,prompt:e.prompt};
    }
  });
  pi.on('before_provider_request', (e,ctx) => {
    if (!turn || !selected(ctx.model)) return;
    if (turn.denied) return void ctx.abort();
    const tools = e.payload?.tools;
    if (!turn.active) {
      if (!Array.isArray(tools) || !tools.some(t => t.function?.name==='bash') ||
          tools.some(t => t.function?.name===name)) return clear();
      turn.active = true;
    }
    const tool = {type:'function',function:{name,description,parameters:input()}};
    return {...e.payload,tools:turn.used ? [] : [tool],tool_choice:turn.used ? 'none' : 'auto'};
  });
  pi.on('message_end', e => {
    const m = e.message;
    if (turn && m.role==='user' && (turn.active || m.content?.length!==1 ||
        m.content[0]?.type!=='text' || m.content[0].text!==turn.prompt)) return clear();
    if (!turn?.active || m.role!=='assistant') return;
    if (turn.denied && m.stopReason==='aborted') {
      return {message:{...m,stopReason:'stop',errorMessage:undefined,content:[{type:'text',text:turn.refusal}]}};
    }
    if (!['toolUse','stop'].includes(m.stopReason)) return;
    const calls = m.content.filter(p => p.type==='toolCall');
    if (!calls.length) return;
    const [call] = calls;
    if (turn.used || calls.length!==1 || call.name!==name || !empty(call.arguments) || !call.id) {
      return {message:{...m,stopReason:'stop',content:[{type:'text',text:turn.used ? turn.repeat : turn.refusal}]}};
    }
    turn.used = true;
    turn.id = call.id;
    const bash = {...call,name:'bash',arguments:{command:turn.command}};
    return {message:{...m,content:m.content.map(p => p===call ? bash : p)}};
  });
  pi.on('tool_call', e => {
    if (!turn?.active) return;
    if (!turn.sent && turn.id && e.toolCallId===turn.id && e.toolName==='bash' &&
        !e.parentToolCallId && e.input?.command===turn.command && Object.keys(e.input).length===1) {
      turn.sent = true;
      return;
    }
    return {block:true,reason:turn.sent ? turn.repeat : turn.refusal,terminate:true};
  });
  pi.on('tool_execution_end', (e,ctx) => {
    if (!turn?.active || !turn.id || e.toolCallId!==turn.id || e.toolName!=='bash' || e.parentToolCallId) return;
    if (e.isError===true && e.durationMs===undefined && !Number.isInteger(e.result?.structuredContent?.exit_code)) {
      turn.denied = true;
      if (ctx.hasUI) ctx.ui.notify(turn.refusal,'warning');
      ctx.abort();
    }
  });
}
