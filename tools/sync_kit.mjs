// Copy the UI kit of Layout 3D Viewer (public/src/kit, public/kit.css) and its task area (public/src/task-*.js) to web/kit, for RCprobe's own
// window: rcprobe serves that page itself, also when no viewer is configured. Inside the viewer the modes use the
// viewer's kit (`api.ui.kit`), not this copy. Do not edit the copy.
//   node tools/sync_kit.mjs <viewer checkout>           copy
//   node tools/sync_kit.mjs <viewer checkout> --check   compare only (exit 1 on a difference)
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const target = join(dirname(fileURLToPath(import.meta.url)), '..', 'web/kit');

// kit.css also styles the viewer's plugin manager and menus, from this comment on: not needed in the window.
const REST = '/* ---- plugin manager';

/** The rules of the task area among those of the viewer's page. */
const taskRules = (css) => css.split('\n').filter((line) => /^(\.vl3d-task|@keyframes vl3d-task|@media \(prefers-reduced-motion.*\.vl3d-task)/.test(line)).join('\n');

/** [[name in the copy, content in the viewer]] */
export function kitFiles(viewer) {
  const source = join(viewer, 'public/src/kit');
  const page = (name) => readFileSync(join(viewer, 'public', name), 'utf8');
  return [...readdirSync(source).filter((name) => name.endsWith('.js')).map((name) => [name, readFileSync(join(source, name), 'utf8')]),
    ['kit.css', `${readFileSync(join(viewer, 'public/kit.css'), 'utf8').split(REST)[0].trimEnd()}\n`],
    ...['task-area.js', 'task-model.js'].map((name) => [name, page(`src/${name}`)]), ['tasks.css', `${taskRules(page('styles.css'))}\n`]];
}

/** Names whose copy differs from the viewer's file, or is missing or left over. */
export function staleKit(viewer) {
  const files = new Map(kitFiles(viewer));
  const here = readdirSync(target);
  return [...new Set([...files.keys(), ...here])].filter((name) => !files.has(name) || !here.includes(name)
    || readFileSync(join(target, name), 'utf8') !== files.get(name));
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const viewer = process.argv.slice(2).find((arg) => !arg.startsWith('--'));
  if (!viewer) { console.error('usage: node tools/sync_kit.mjs <viewer checkout> [--check]'); process.exit(2); }
  if (process.argv.includes('--check')) {
    const list = staleKit(viewer);
    if (list.length) { console.error(`differs from the viewer: ${list.join(', ')}`); process.exitCode = 1; }
  } else {
    mkdirSync(target, { recursive: true });
    for (const [name, content] of kitFiles(viewer)) writeFileSync(join(target, name), content);
  }
}
