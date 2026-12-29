import { homedir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

export default {
  id: 'precise-agent',
  async setup(ctx) {
    const root = join(homedir(), '.config', 'precise-agent', 'opencode');
    const { register } = await import(pathToFileURL(join(root, 'src/opencode/main.mjs')).href);
    return register(ctx, root);
  }
};
