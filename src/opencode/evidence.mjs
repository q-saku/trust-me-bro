import { openCodeEvidence as evidence } from '../core/evidence.mjs';
const tools = new Set(['shell', 'read', 'edit', 'write']);

export function annotate(event) {
  if (!tools.has(event.tool) || event.codemode) return;
  const text = '[QGUARD ' + evidence(event) + ']';
  if (event.status === 'error' && typeof event.error?.message === 'string') {
    event.error.message = text + '\n' + event.error.message;
    return;
  }
  const parts = event.result?.content;
  if (typeof parts === 'string' || Array.isArray(parts)) {
    const content = typeof parts === 'string' ? text + '\n' + parts
      : [{type:'text', text}, ...parts];
    event.result = {...event.result, content};
  }
}
