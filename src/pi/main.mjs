import { mapWindow } from '../core/file-map.mjs';
import { ledgerPi } from './ledger.mjs';
import { requestedPi } from './requested.mjs';
import { guard } from './qguard.mjs';
import { loadProfile } from '../core/profile.mjs';
import { hasHan, notice } from '../core/han.mjs';

export function register(pi, dir) {
  const profile = loadProfile(dir, 'pi');
  if (profile.requested) requestedPi(pi, m=>profile.matches(m?.provider,m?.id));
  const maps=mapWindow();
  for (const event of ['session_start','model_select','session_compact','session_tree','session_shutdown'])
    pi.on(event,()=>maps.reset());
  pi.on('context',(e,ctx)=>{
    if (!turn || !profile.matches(ctx.model?.provider,ctx.model?.id)) return;
    const messages=maps.apply(e.messages,turn.map);
    if (messages!==e.messages) return {messages};
  });
  let turn;
  const reset = () => { turn = undefined; };
  pi.on('session_start', reset);
  pi.on('model_select', reset);
  guard(pi, {
    version: profile.version,
    features: profile.features,
    selected: model => profile.matches(model?.provider, model?.id),
    prompt(e, ctx) {
      const user = e.messageType === 'user';
      turn = profile.begin(user ? e.prompt : '', user ? ctx.cwd : undefined);
      return turn.instructions + maps.begin(ctx.cwd,turn.map);
    },
    checkEdit: (name, args) => turn?.check(name, args),
    finish(e, ctx) {
      const last = e.messages.findLast(m => m.role === 'assistant');
      if (turn?.filter && last?.content?.some(p => p.type === 'text' && hasHan(p.text)))
        ctx.ui.notify(notice, 'warning');
      reset();
    }
  });
  ledgerPi(pi, m=>profile.matches(m?.provider,m?.id));
}
