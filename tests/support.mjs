import fs from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export function project(t, client, han=true) {
  const d = fs.mkdtempSync(join(tmpdir(), 'precise-unit-'));
  t.after(() => fs.rmSync(d, { recursive:true, force:true }));
  const root = fileURLToPath(new URL('../', import.meta.url));
  fs.cpSync(join(root, 'rules'), join(d, 'rules'), {recursive:true});
  fs.copyFileSync(join(root, 'VERSION'), join(d, 'VERSION'));
  fs.writeFileSync(join(d, 'profile.json'), JSON.stringify({client, provider:'local',model:'demo',map:true,han}));
  const cwd = join(d, 'work');
  fs.mkdirSync(cwd);
  fs.writeFileSync(join(cwd, 'server.py'), 'original');
  return {d,cwd};
}
