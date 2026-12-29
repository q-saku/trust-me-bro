export const optedIn = text => typeof text === 'string' && /^\s*\[allow-han\](?:\s|$)/u.test(text);
export const hasHan = text => typeof text === 'string' && /\p{Script=Han}/u.test(text);
export const notice = 'HAN_CHECK · В тексте ответа есть иероглифы. Ответ сохранён без изменений.';
export function check(tool, input, openCode = false) {
  if (tool !== 'write' && tool !== 'edit') return;
  const parts = tool === 'write' ? [input?.content] : openCode ? [input?.newString] :
    Array.isArray(input?.edits) ? input.edits.map(e => e?.newText) : [input?.newText];
  if (!parts.length || parts.some(s => typeof s !== 'string'))
    return 'HAN_CHECK_INVALID · Запись не выполнена. Проверь формат правки.';
  for (const [i, text] of parts.entries()) {
    if (!hasHan(text)) continue;
    const line = text.slice(0, text.search(/\p{Script=Han}/u)).split('\n').length;
    return 'HAN_CHECK · Запись не выполнена. Фрагмент ' + (i+1) + ', строка ' + line +
      '. Убери иероглифы из нового текста. Не обходи проверку через shell.';
  }
}
