import { createLedger } from './ledger.mjs';
import { requestedOpenCode } from './requested.mjs';
import { loadProfile } from '../core/profile.mjs';
import { hasHan, notice } from '../core/han.mjs';
import { annotate } from './evidence.mjs';

export async function register(ctx, dir) {
  const profile = loadProfile(dir, 'opencode');
  const sessions = new Map(), hooks = [], stop = new AbortController();
  const dispose = async () => {
    stop.abort();
    sessions.clear();
    await Promise.all(hooks.map(h => h.dispose()));
  };
  function selected(e) {
    return e.agent === 'precise' &&
      profile.matches(e.model?.providerID, e.model?.modelID ?? e.model?.id);
  }
  function active(e) {
    if (e.agent !== 'precise' || (e.model && !selected(e))) return;
    return sessions.get(e.sessionID);
  }
  try {
    if (profile.requested) hooks.push({dispose:await requestedOpenCode(ctx,
      m=>profile.matches(m?.providerID,m?.modelID ?? m?.id))});
    hooks.push(await ctx.session.hook('context', async e => {
      const id = e.sessionID;
      if (!selected(e)) { sessions.delete(id); return; }
      const user = e.messages.findLast(m => m.role === 'user');
      let state = sessions.get(id);
      if (!state || !user?.id || state.turn !== user.id) {
        const content = user?.content;
        const text = Array.isArray(content) ? content.find(p => p.type === 'text')?.text : content;
        const info = await ctx.session.get({sessionID:id}).catch(() => undefined);
        const cwd = info?.location?.directory === ctx.location.directory ? ctx.location.directory : undefined;
        state = {turn:user?.id, ledger:createLedger(), ...profile.begin(text, cwd)};
        if (stop.signal.aborted) return;
        sessions.set(id, state);
      }
      state.ledger.attach(e.messages);
      for (const text of [state.instructions, state.map]) {
        if (text && !e.system.some(p => p.text === text))
          e.system.push({type:'text', text});
      }
    }));
    hooks.push(await ctx.tool.hook('execute.before', async e => {
      const state = active(e);
      state?.ledger.before(e);
      const reason = state?.check(e.tool, e.input);
      if (reason) throw Error(reason);
    }));
    hooks.push(await ctx.tool.hook('execute.after', async e => {
      const state = active(e);
      if (state) {
        state.ledger.after(e);
        annotate(e);
      }
    }));
    const types = ['session.text.ended','session.execution.succeeded','session.execution.failed','session.deleted'];
    async function watch() {
      for await (const event of ctx.event.subscribe({types, signal:stop.signal})) {
        if (stop.signal.aborted) break;
        const id = event.data?.sessionID;
        if (event.type === 'session.text.ended') {
          if (sessions.get(id)?.filter && hasHan(event.data.text)) console.warn(notice);
        } else sessions.delete(id);
      }
    }
    watch().catch(() => { if (!stop.signal.aborted) console.warn('Precise Agent: session events unavailable'); });
    return dispose;
  } catch (error) {
    await dispose();
    throw error;
  }
}
