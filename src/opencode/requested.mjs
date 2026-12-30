import { bind, input, description, empty, name } from '../core/requested.mjs';

// Keep the native shell identity for OpenCode's permissions. No alternate executor.
export async function requestedOpenCode(ctx, selected) {
  const turns = new Map(), hooks = [], stop = new AbortController();
  const dispose = async () => {
    stop.abort();
    turns.clear();
    await Promise.all(hooks.map(h => h.dispose()));
  };
  try {
    hooks.push(await ctx.session.hook('context', async e => {
      const id=e.sessionID, user=e.messages.findLast(m=>m.role==='user');
      if (!id || !user?.id || e.agent!=='precise' || !selected(e.model)) {
        turns.delete(id);
        return;
      }
      let state=turns.get(id);
      if (state?.turn!==user.id) {
        turns.delete(id);
        const c=user.content;
        const text=typeof c==='string' ? c : c?.length===1 && c[0].type==='text' ? c[0].text : undefined;
        const bound=bind(text);
        if (!bound) return;
        if (!e.tools?.shell) throw Error(bound.refusal);
        state={...bound,turn:user.id};
        turns.set(id,state);
      }
      // A context hook failure is a local terminal event. No synthetic user turn.
      if (state.denied) throw Error(state.refusal);
      if (state.repeated) throw Error(state.repeat);
      // Keep native permissions and the independent one-use check in execute.before.
      const keep = !state.used || !!e.options;
      for (const key of Object.keys(e.tools)) if (key!=='shell' || !keep) delete e.tools[key];
      if (state.used && e.options) e.options.tool_choice='none';
      if (keep && e.tools.shell)
        e.tools.shell={description:name+' — '+description,input:input()};
    }));
    hooks.push(await ctx.tool.hook('execute.before', async e => {
      const t=turns.get(e.sessionID);
      if (!t || e.agent!=='precise') return;
      if (t.used) {
        t.repeated=true;
        throw Error(t.denied ? t.refusal : t.repeat);
      }
      if (t.denied || e.codemode || e.tool!=='shell' || !empty(e.input)) {
        t.denied=true;
        throw Error(t.refusal);
      }
      t.used=true;
      t.id=e.id;
      e.input.command=t.command;
    }));
    hooks.push(await ctx.tool.hook('execute.after', async e => {
      const t=turns.get(e.sessionID);
      if (!t?.used || t.id!==e.id || e.agent!=='precise' || e.tool!=='shell') return;
      if (e.status==='error' && ['Permission.BlockedError','Permission.RejectedError'].includes(e.error?.error?._tag)
          && !Number.isInteger(e.result?.output?.exitCode)) {
        t.denied=true;
        e.error.message=t.refusal;
      }
    }));
    const types=['session.execution.succeeded','session.execution.failed','session.deleted'];
    async function watch() {
      for await (const event of ctx.event.subscribe({types,signal:stop.signal})) {
        if (stop.signal.aborted) break;
        if (types.includes(event.type)) turns.delete(event.data?.sessionID);
      }
    }
    watch().catch(()=>{if (!stop.signal.aborted) console.warn('Precise: command lifecycle events unavailable');});
    return dispose;
  } catch (error) {
    await dispose();
    throw error;
  }
}
