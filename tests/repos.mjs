// Where the plugins are, for tests that need more than one: `plugins/<id>` of a common checkout, this repository itself, or
// another repository in the directory VL3D_SUITE. The same file is in every repository that needs it.
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const suite = process.env.VL3D_SUITE ? resolve(process.env.VL3D_SUITE) : null;

export function manifest(dir) {
  try { return JSON.parse(readFileSync(join(dir, 'vl3d-extension.json'), 'utf8')); } catch { return null; }
}

/** Directory of a plugin, or null when it is not there. */
export function pluginDir(id) {
  const beside = suite && existsSync(suite) ? readdirSync(suite).map((name) => join(suite, name)) : [];
  return [join(root, 'plugins', id), root, ...beside].find((dir) => manifest(dir)?.id === id) ?? null;
}
