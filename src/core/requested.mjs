// Only the current human message is eligible. No execution or permission grants here.
const patterns = [
  /^(?:выполни|запусти) (?:ровно )?один раз (?:команду )?(.+?)\. (.+)$/iu,
  /^(?:ровно )?один раз (?:вызови|выполни|запусти) (?:команду )?(.+?)\. (.+)$/iu,
  /^(?:выполни|запусти) (.+?) (?:ровно )?один раз(?: и без изменений)?\. (.+)$/iu,
  /^run (.+?) (?:exactly )?once\. (.+)$/iu
];
const exclusions = /(?:^|[^\p{L}])(?:стоп|погоди|отмен\p{L}*|не (?:запускай|выполняй|надо|нужно|требуется|сейчас)|пока|потом|если|когда|после согласования|вместо|или|либо|цитата|пример|повтори|ещё раз|сначала|объясни|передумал|затем|запусти|выполни|отложи|подожди|cancel|also run|then run|do not|don['’]t|wait|stop|instead|unless|if|or|example|again)(?!\p{L})/iu;
const token = /^(?:[a-zA-Z0-9_][a-zA-Z0-9_./-]*)(?: (?:[a-zA-Z0-9_./-]+|'[a-zA-Z0-9_./ ^-]+'|"[a-zA-Z0-9_./ -]+"))*$/u;
export function extract(prompt) {
  if (typeof prompt !== 'string' || prompt.length>2048 || /[\r\n\0]/.test(prompt)) return null;
  for (const re of patterns) {
    const m=prompt.trim().match(re);
    if (!m) continue;
    const tail=m[2].replace(/^(?:Другие команды и чтение скрипта запрещены|Скрипт не читай, другие команды не выполняй|Других команд не выполняй, файл не читай)\. /iu,'');
    if (exclusions.test(tail) || /[`«»;&|]/u.test(tail) || !/^(?:назови|сообщи|укажи|по результату|скажи|сколько|какой|покажи|report|return) /iu.test(tail)) continue;
    let cmd=m[1];
    if ((cmd.startsWith('`') && cmd.endsWith('`')) || (cmd.startsWith('«') && cmd.endsWith('»'))) cmd=cmd.slice(1,-1);
    if (!token.test(cmd) || /(?:^|\/)\.\.(?:\/|$)/u.test(cmd) || /(?:^| )(?:или|либо|or|и|and)(?: |$)/iu.test(cmd)) continue;
    return cmd;
  }
  return null;
}

export const name = 'run_requested_command';
export const input = () => ({type:'object',properties:{},additionalProperties:false});
export const description = 'Run the exact command requested by the user once. Takes no arguments.';
export function empty(args) {
  return !!args && typeof args==='object' && !Array.isArray(args) && !Object.keys(args).length;
}
export function bind(text) {
  const command = extract(text);
  if (!command) return;
  const en = /^run /i.test(text.trim());
  return {
    command, used:false, denied:false,
    refusal: en ? 'Command not run. Execution was blocked before start. No output or exit code.'
      : 'Команда не запущена. Выполнение заблокировано до старта. Вывода и кода завершения нет.',
    repeat: en ? 'Further actions blocked. No retry.' : 'Дополнительные действия заблокированы. Повтора не будет.'
  };
}
