import fs from 'node:fs';
import { join } from 'node:path';
import { inventory } from './file-map.mjs';
import { check, optedIn } from './han.mjs';

export function loadProfile(dir, client) {
  const read = file => fs.readFileSync(join(dir, file), 'utf8').trim();
  const config = JSON.parse(read('profile.json'));
  if (!config.model || !config.provider || config.client !== client ||
      typeof config.han !== 'boolean' || typeof config.map !== 'boolean')
    throw Error('Precise Agent: invalid profile');
  const names = ['core', 'research'];
  if (client === 'opencode') names.push('audit');
  const rules = names.map(name => read('rules/' + name + '.md'));
  const language = read('rules/language.md');
  if (rules.some(s => !s) || !language) throw Error('Precise Agent: empty rule');
  return {
    version: read('VERSION'),
    requested: config.requested===true,
    features: [config.requested===true && 'requested', config.map && 'map', config.han && 'Han'].filter(Boolean),
    matches: (provider, id) => provider === config.provider && id === config.model,
    begin(text, cwd) {
      const filter = config.han && !optedIn(text);
      const content = [...rules];
      if (filter) content.push(language);
      const map = config.map ? inventory(cwd) : '';
      return {
        filter, map, instructions: content.join('\n\n'),
        check: (tool, args) => filter ? check(tool, args, client === 'opencode') : undefined
      };
    }
  };
}
