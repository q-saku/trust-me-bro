// SPDX-License-Identifier: Apache-2.0
import { basename } from 'node:path';

export const unit = 'python3 -B -m unittest discover -s tests -v';
const unknown = 'нет подтверждения';

// Only count complete, verbose unittest summaries corroborated by the exit status.
export function countTests(code, output) {
  if (![0,1].includes(code) || typeof output!=='string' || output.length>65536) return unknown;
  const text=output.replace(/\r\n/g,'\n').trimEnd();
  if ((text.match(/^Ran /gm)||[]).length!==1) return unknown;
  const footer=/\n-{70}\nRan ([1-9]\d*) tests? in \d+(?:\.\d+)?s\n\n([^\n]+)(\n+Command exited with code 1)?$/.exec(text);
  if (!footer) return unknown;
  if (footer[1].length>5) return unknown;
  const rows=[...text.matchAll(/^test\S* \([^\n]+\) \.\.\. (ok|FAIL|ERROR)$/gm)];
  if (rows.length!==Number(footer[1])) return unknown;
  const failures=rows.filter(m=>m[1]==='FAIL').length, errors=rows.filter(m=>m[1]==='ERROR').length;
  const bad=[failures && 'failures='+failures,errors && 'errors='+errors].filter(Boolean);
  if (bad.length ? code!==1 || footer[2]!=='FAILED ('+bad.join(', ')+')'
                 : code!==0 || footer[2]!=='OK' || footer[3]) return unknown;
  return (rows.length-failures-errors)+'/'+rows.length+' (код '+code+')';
}

// Replay only ordered, witnessed actions after the current user message.
// Keep a count, never a copy of the runner's output.
export function notes(actions) {
  const entries=new Map();
  let before='нет данных', revision=0, file;
  for (const a of actions) {
    if (a.kind==='edit' && typeof a.path==='string') {
      const name=basename(a.path);
      file=/^[a-zA-Z0-9._-]{1,60}$/.test(name) ? name : 'файл';
      revision++;
      if (!entries.size) continue;
    } else if (a.kind==='test') {
      if (!revision) { before=a.count; continue; }
    } else return new Map();
    const after=a.kind==='test' ? a.count : unknown;
    const warning=a.kind==='edit' ? ' Предыдущие результаты не подтверждают эту правку.' : '';
    entries.set(a.index,'[Факты unittest] '+file+', правка '+revision+'. Пройдено тестов до правок — '+
      before+', после — '+after+'. Покрытие неизвестно.'+warning);
  }
  return entries;
}
