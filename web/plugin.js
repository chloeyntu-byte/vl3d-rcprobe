// RCprobe - Layout 3D Viewer plugin (contract apiVersion 1, lazy analysis modes).
//
// Modes in the viewer's Analysis menu, declared in vl3d-extension.json so nothing here runs until one of them is
// switched on. A switch on top of their panels goes from Quick to Full extraction and back:
//   rc-quick       one net: R, C and its five strongest couplings
//   rc-parasitics  full extraction: a table (nets / couplings, search, grouping) in a dock; rows <-> 3D selection
//   rc-coupling    the other view of Full: coupling neighbours of the selected net with links to the strongest locations
// Each mode imports its own module on activation and releases everything on deactivation.
// Numbers come from the shared probe backend, pack `rcprobe` (engineering estimate, not sign-off).
export const id = 'rcprobe';

const MODES = [
  { id: 'rc-quick', load: () => import('./modes/quick.js') },
  { id: 'rc-parasitics', load: () => import('./modes/parasitics.js') },
  { id: 'rc-coupling', load: () => import('./modes/coupling.js') },
];

export function activate(api) {
  for (const mode of MODES) {
    let handle = null;
    const end = () => { const old = handle; handle = null; old?.deactivate(); };
    api.modes.register({
      id: mode.id,
      async activate(ctx) {
        const module = await mode.load();
        if (ctx.signal.aborted) return;
        const made = await module.activate(api, ctx);
        if (ctx.signal.aborted) made.deactivate(); else handle = made;
      },
      deactivate: end,
      capture: () => handle?.capture?.(),
    });
  }
}
