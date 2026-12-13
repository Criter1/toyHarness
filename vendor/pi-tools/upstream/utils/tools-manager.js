import { access } from 'node:fs/promises';
import { constants } from 'node:fs';
import { delimiter, join } from 'node:path';
import { getBinDir } from '../config.js';
export async function ensureTool(name) {
  if (!['rg', 'fd'].includes(name)) throw Object.assign(new Error('Unsupported executable'), {code:'tool_unavailable'});
  for (const directory of [getBinDir(), ...(process.env.PATH || '').split(delimiter)]) {
    const candidate = join(directory, name);
    try { await access(candidate, constants.X_OK); return candidate; } catch {}
  }
  throw Object.assign(new Error(`Required executable ${name} is not installed`), {code:'tool_unavailable'});
}
