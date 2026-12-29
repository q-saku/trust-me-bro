import { homedir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

export default async function precise(pi) {
  const root = join(homedir(), '.config', 'precise-agent', 'pi');
  const { register } = await import(pathToFileURL(join(root, 'src/pi/main.mjs')).href);
  register(pi, root);
}
