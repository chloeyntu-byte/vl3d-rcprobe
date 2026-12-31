// Shared by RCprobe's modes inside Layout 3D Viewer: the backend session of the layout, the electrical values of the
// Technology window, settings, the conductor of the viewer's selection. Loaded only when a mode is switched on.
import { createClient, viewerTransport } from '../table/client.js';
import { shortName } from '../table/columns.js';
import { CATEGORICAL, el } from '../table/format.js';
import { INDEXING, createFollower, stageLabel } from '../table/progress.js';

export { CATEGORICAL, el };

/** Parse the JSON carried by `rc-parasitics.opts` (deep link from RCprobe's window). */
export function parseOpts(text) {
  if (!text) return {};
  if (typeof text === 'object') return text;
  try { const value = JSON.parse(text); return value && typeof value === 'object' ? value : {}; } catch { return {}; }
}

const SESSION_KEYS = ['deviceMode', 'devicePatterns', 'virtualConnect', 'convention', 'deviceCoupling', 'contactCoupling', 'floatingMetal', 'layerMap', 'gateRegions', 'idealCells', 'excludeCells', 'idealDeviceKinds', 'excludeDeviceKinds'];
const TABLE_KEYS = ['accuracy', 'classes', 'autoR', 'rMaxRects', 'cacheDir', 'mergeSubstrate'];

/** Split one options object into session options (connectivity) and table options (evaluation). */
export function splitOptions(all) {
  const pick = (keys) => Object.fromEntries(Object.entries(all || {}).filter(([key]) => keys.includes(key)));
  return { session: pick(SESSION_KEYS), table: pick(TABLE_KEYS) };
}

// Conventions a deep link from RCprobe's window brought for the current layout. They hold for the page and for every
// probe plugin in it, so that all compute with the same technology and options - on the same backend session.
const PAGE = Symbol.for('vl3d.probes.page');
const page = globalThis[PAGE] || (globalThis[PAGE] = { linked: null });
export function forgetLink() { page.linked = null; }
/** The user changed conventions here: they replace those of the deep link. */
function updateLink(changes) {
  if (!page.linked) return;
  const options = { ...parseOpts(page.linked.opts), ...changes };
  if (!options.devicePatterns) delete options.devicePatterns;
  page.linked = { ...page.linked, opts: options };
}

/** A stored setting: this plugin's own value, else the one kept under its former id `rc-probe`. */
function stored(api, key) {
  const own = api.storage.get(key, null);
  if (own != null) return own;
  try { return JSON.parse(globalThis.localStorage?.getItem(`vl3d.ext.rc-probe.${key}`) ?? 'null'); } catch { return null; }
}

/** Settings of the modes: stored per browser (plugin storage), deep-link parameters win. */
export function modeSettings(api, params = {}) {
  const key = api.layout.info()?.key ?? null;
  if (params.tech || params.opts) page.linked = { key, tech: params.tech || null, opts: params.opts || null };
  else if (page.linked?.key === key) params = { ...params, tech: page.linked.tech, opts: page.linked.opts };
  const link = parseOpts(params.opts);
  const settings = { deviceMode: 'ideal', devicePatterns: '', convention: 'physical', deviceCoupling: 'ground', contactCoupling: 'count', floatingMetal: 'together', mergeSubstrate: false, accuracy: 'coarse', ...(stored(api, 'settings') || {}) };
  for (const name of ['deviceMode', 'convention', 'deviceCoupling', 'contactCoupling', 'floatingMetal', 'mergeSubstrate', 'accuracy']) if (link[name] != null) settings[name] = link[name];
  if (link.devicePatterns) settings.devicePatterns = [link.devicePatterns].flat().join(', ');
  return { ...settings, linkOptions: link, tech: params.tech || stored(api, 'techPath') || '' };
}

/** Store changed conventions; returns the settings from now on. */
export function changeSettings(api, changes) {
  api.storage.set('settings', { ...(api.storage.get('settings', null) || {}), ...changes });
  updateLink(changes);
  return modeSettings(api);
}

/** What is the default anyway is left out, so that every probe plugin asks for the same session. */
export function deviceOptions(mode, patterns, { convention, deviceCoupling, contactCoupling, floatingMetal } = {}) {
  const options = { deviceMode: ['ideal', 'exclude', 'conductor'].includes(mode) ? mode : 'ideal' };
  const globs = String(patterns || '').split(/[\s,]+/).filter(Boolean);
  if (globs.length) options.devicePatterns = globs;
  if (convention === 'signoff') options.convention = 'signoff';
  if (deviceCoupling === 'nets') options.deviceCoupling = 'nets';
  if (contactCoupling === 'none') options.contactCoupling = 'none';
  if (floatingMetal === 'separate') options.floatingMetal = 'separate';
  return options;
}

/** Table options from the mode settings (and whatever the deep link carried). */
export function tableOptionsFrom(settings) {
  const options = { ...splitOptions(settings.linkOptions).table, accuracy: settings.accuracy || 'coarse' };
  if (settings.mergeSubstrate) options.mergeSubstrate = true; else delete options.mergeSubstrate;
  return options;
}

const KINDS = ['metal', 'poly', 'via', 'contact', 'diffusion', 'marker'];
/** rcprobe.tech.v1 from the viewer's resolved stack, for a layout without a layer profile on the server. */
export function techFromStack(api) {
  const layers = (api.stack.layers() || []).map((layer) => {
    const electrical = layer.electrical || {};
    return { ...electrical, name: layer.name, kind: electrical.kind || layer.semantic || 'other', zBottomUm: layer.zBottomUm, zTopUm: layer.zTopUm,
      ...(layer.lowerLayer ? { lowerLayer: layer.lowerLayer } : {}), ...(layer.upperLayer ? { upperLayer: layer.upperLayer } : {}),
      ...(layer.lowerLayers ? { lowerLayers: layer.lowerLayers } : {}), ...(layer.upperLayers ? { upperLayers: layer.upperLayers } : {}) };
  }).filter((layer) => KINDS.includes(layer.kind));
  const tech = { schema: 'rcprobe.tech.v1', name: 'from-viewer-stack', layers };
  const dielectrics = api.stack.dielectrics?.();
  if (dielectrics?.length) tech.dielectrics = dielectrics;
  const substrate = api.stack.substrate?.();
  if (substrate) tech.substrate = substrate;
  const extras = api.stack.extras?.();
  if (extras?.textLayers) tech.textLayers = extras.textLayers;
  if (extras?.aliases) tech.aliases = extras.aliases;
  return tech;
}

// What the Technology window calls a layer -> what the backend does.
const ROLES = { metal: 'metal', poly: 'poly', active: 'diffusion', via: 'via', contact: 'contact', marker: 'marker' };
const isUser = (sources) => Object.values(sources || {}).includes('user');
/**
 * The technology with the edits that change what is connected to what - the role of a layer, which layer it stands for, what a via joins, a
 * layer the profile does not have - as rcprobe.tech.v1, or null without such edits. The layout is indexed anew with it.
 *
 * A cut that lands on several layers has them in `lowerLayers` / `upperLayers` (viewer 1.3.1); they go along as they are. Without
 * a list the table names one layer below each cut, also where an imported profile has more: a contact on poly or diffusion is then
 * given both, or every device terminal of the layout would lose its metal.
 */
export function editedStructure(api) {
  const table = api.tech?.export?.();
  if (!(table?.layers || []).some(({ sources = {} }) => ['role', 'sameAs', 'lowerLayer', 'upperLayer'].some((key) => sources[key] === 'user'))) return null;
  const base = techFromStack(api);
  const known = new Map((api.stack.layers() || []).map((layer) => [layer.name, layer.electrical || {}]));
  const under = table.layers.filter((layer) => ['poly', 'active'].includes(layer.role) && !layer.sameAs).map((layer) => layer.name);
  const lands = ({ role, lowerLayer, lowerLayers }) => (!lowerLayers?.length && role === 'contact' && under.includes(lowerLayer) ? { lowerLayers: under } : {});
  const layers = table.layers.filter((layer) => ROLES[layer.role] && !layer.sameAs).map(({ sources, limits, role, ...layer }) => ({ ...known.get(layer.name), ...Object.fromEntries(Object.entries(layer).filter(([, value]) => value != null)), ...lands({ role, ...layer }), kind: ROLES[role] }));
  const extra = Object.fromEntries(['dielectrics', 'substrate', 'defaultEpsilonR'].filter((key) => table[key] != null).map((key) => [key, table[key]]));
  return { ...base, name: 'edited-in-viewer', layers, ...extra, aliases: { ...base.aliases, ...table.aliases } };
}

const ELECTRICAL = ['conductivitySPerM', 'sheetResistanceOhmSq', 'rhoVsWidth', 'resistancePerCutOhm', 'cutSizeUm'];
const HEIGHTS = ['thicknessUm', 'zBottomUm', 'zTopUm'];
/**
 * The values of the viewer's Technology table the backend cannot read from the layer profile: what the user edited, and what
 * the viewer assumed because the profile says nothing (the backend uses those only in place of its own assumptions). null
 * when there are none. With an edited height, dielectric or substrate all heights, dielectrics and the substrate go along: they belong
 * together. They go with each request, not with the session, whose index of the layout stays valid.
 */
export function electricalValues(api) {
  const table = api.tech?.export?.();
  const layers = [];
  const moved = (table?.layers || []).some(({ sources }) => sources?.thicknessUm === 'user' || ['user', 'derived'].includes(sources?.zBottomUm))
    || table?.dielectricsSource === 'user' || isUser(table?.epsilonSources) || isUser(table?.substrateSources);
  for (const layer of table?.layers || []) {
    const sources = layer.sources || {};
    const electrical = sources.material === 'user' || ELECTRICAL.some((key) => ['user', 'assumed', 'default'].includes(sources[key]));
    if (!moved && !electrical) continue;
    const kept = [...(electrical ? [...ELECTRICAL, 'material'] : []), ...(moved ? HEIGHTS : [])].filter((key) => layer[key] != null);
    layers.push({ name: layer.name, ...Object.fromEntries(kept.map((key) => [key, layer[key]])), sources: Object.fromEntries(kept.map((key) => [key, sources[key]])) });
  }
  if (!layers.length) return null;
  const around = ['dielectrics', 'dielectricsSource', 'defaultEpsilonR', 'backgroundEpsilonR', 'epsilonSources', 'substrate', 'substrateSources'];
  return { schema: 'vl3d.tech.v1', layers, ...(moved ? Object.fromEntries(around.filter((key) => table[key] != null && !(Array.isArray(table[key]) && !table[key].length)).map((key) => [key, table[key]])) : {}) };
}
/** Calls `changed({ values, structure })` when an edit in the Technology window matters here (limits, thick or thin do not); returns the remover. */
export function onTechnology(api, changed) {
  const now = () => ({ values: electricalValues(api), structure: editedStructure(api) });
  let last = now();
  return api.on('tech:changed', () => {
    const next = now();
    const structure = JSON.stringify(next.structure) !== JSON.stringify(last.structure);
    if (!structure && JSON.stringify(next.values) === JSON.stringify(last.values)) return;
    last = next;
    changed({ values: next.values, structure });
  });
}
/** Names of the layers with values the user edited. */
export const editedLayers = (values) => (values?.layers || []).filter((layer) => Object.values(layer.sources).includes('user')).map((layer) => layer.name);

const HINTS = {
  heights: { text: 'placeholder heights', kind: 'warn', role: 'metal', say: 'No real thickness or height is known for' },
  dielectric: { text: 'assumed dielectric', kind: 'neutral', role: 'metal', say: 'No dielectric constants are known for this technology' },
  sheet: { text: 'assumed sheet R', kind: 'warn', role: 'metal', say: 'No real sheet resistance or conductivity is known for' },
  cuts: { text: 'assumed via R', kind: 'neutral', role: 'via', say: 'No real resistance per cut is known for' },
};
/** One or two layers are named in the hint itself, more of them in its title. */
const gap = (text, layers) => (layers.length && layers.length <= 2 ? `${text}: ${layers.join(', ')}` : text);
/**
 * What C and R on show rest on where the technology has no real value: { c, r }, each null or { text, kind, title, role } (pure for a given
 * `api.tech`; tested). The viewer keeps the list of what RCprobe needs; the most important gap is named.
 */
export function basis(api) {
  const results = api.tech?.completeness?.().find((entry) => entry.plugin === 'RCprobe')?.results || [];
  const missing = (result, what) => results.find((entry) => entry.result === result)?.checks.find((check) => check.what === what && check.layers.length);
  const pick = (...pairs) => {
    for (const [hint, check] of pairs) if (check) {
      const { say, ...rest } = HINTS[hint];
      const layers = check.layers.filter(Boolean);
      return { ...rest, text: gap(rest.text, layers), title: `${say}${layers.length ? ` ${layers.slice(0, 8).join(', ')}${layers.length > 8 ? ` and ${layers.length - 8} more` : ''}` : ''}: this value can be far off. Click to enter them in the Technology window.` };
    }
    return null;
  };
  return { c: pick(['heights', missing('C', 'Thickness and height')], ['dielectric', missing('C', 'Dielectric constants')]),
    r: pick(['sheet', missing('R', 'Sheet resistance')], ['cuts', missing('R', 'Resistance per cut')]) };
}
/** A hint of `basis` as a small button that opens the Technology window. */
export function basisButton(api, hint) {
  const button = el('button', 'rcp-basis');
  button.type = 'button';
  button.append(api.ui.kit.badge(hint.text, { kind: hint.kind }));
  button.title = hint.title;
  button.addEventListener('click', () => api.tech.openPanel({ role: hint.role }));
  return button;
}

/** The same as badges where the numbers come from a technology file (`file`) and not from the viewer's table: what the backend had to assume. */
export function fileBasis(session, { file, how = '' }, kit) {
  const layers = (session?.layers || []).filter((layer) => ['metal', 'poly', 'via', 'contact'].includes(layer.kind));
  const lack = (...what) => layers.filter((layer) => (layer.assumed || []).some((note) => what.includes(String(note).split(' ')[0]))).map((layer) => layer.name);
  const hint = ({ text, kind, say }, names) => kit.badge(gap(text, names), { kind, title: `${say}${names.length ? ` ${names.join(', ')}` : ''}: this value can be far off. ${how}` });
  const [z, r] = [lack('z'), lack('conductivity', 'sheetResistance')];
  const plain = (session?.technology?.assumed || []).some((note) => /^dielectric/.test(note));
  return { c: !session ? null : z.length || !file ? hint(HINTS.heights, z) : plain ? hint(HINTS.dielectric, []) : null, r: r.length ? hint(HINTS.sheet, r) : null };
}
/** Both hints as elements, for the views that show C and R. */
export function basisHints(api, settings, session) {
  if (settings.tech) return fileBasis(session, { file: settings.tech }, api.ui.kit);
  const { c, r } = basis(api);
  return { c: c && basisButton(api, c), r: r && basisButton(api, r) };
}

/** The options a session is opened with: those of the deep link, then the user's. */
function sessionOptions(settings) {
  const { convention, deviceCoupling, contactCoupling, floatingMetal, ...link } = splitOptions(settings.linkOptions).session;
  return { ...link, ...deviceOptions(settings.deviceMode, settings.devicePatterns, settings) };
}

/**
 * POST /session body: the same for every probe plugin (vl3d-probecore, docs/ARCHITECTURE.md, "One service, one session"), so that
 * they share a session. Returns { body, techPath, techSource, layoutPath }.
 */
async function sessionRequest(api, settings) {
  const layoutPath = await Promise.resolve(api.layout.sourcePath()).catch(() => null);
  let techPath = settings.tech || null;
  let techSource = techPath ? 'technology file' : null;
  if (!techPath) {
    techPath = (await Promise.resolve(api.stack.profileSource?.()).catch(() => null))?.path || null;
    techSource = techPath ? 'layer profile' : 'layer data of the layout';
  }
  const edited = settings.tech ? null : editedStructure(api);
  if (edited) { techPath = null; techSource = 'Technology window'; }
  const body = { ...(layoutPath ? { layoutPath } : { layout: api.layout.data() }), ...(techPath ? { techPath } : { tech: edited || techFromStack(api) }),
    options: sessionOptions(settings) };
  return { body, techPath, techSource, layoutPath };
}

// Sessions per loaded layout. The key is the layout object itself: a reload brings a new one, and the backend then
// decides by content whether it is the layout it already has (only reading the file is repeated) or another one.
let known = new WeakMap();
const NO_DATA = {};
export function forgetSessions() { known = new WeakMap(); }

/**
 * Session of the loaded layout for these settings; one request while nothing changes. The wait is a row of its own in the task area, or the
 * stage of `task` (which then has the steps of indexing as words) when somebody waits for more than the session.
 */
export function ensureSession(api, client, settings, { task = null } = {}) {
  if (!api.layout.info()) return Promise.reject(new Error('no layout loaded'));
  const layout = api.layout.data() || NO_DATA;
  if (!known.has(layout)) known.set(layout, new Map());
  const sessions = known.get(layout);
  const key = JSON.stringify([settings.tech, sessionOptions(settings), settings.tech ? null : editedStructure(api)]);
  if (!sessions.has(key)) {
    const shown = task ? { report: (job) => task.update({ detail: stageLabel(job.stage), etaS: null }) }
      : { task: { id: 'session', title: 'Indexing the layout', stages: INDEXING, kind: `session ${api.layout.info().key}` } };
    const opening = sessionRequest(api, settings).then(async ({ body, ...source }) => ({ ...(await client.session(body, shown)), ...source }));
    sessions.set(key, opening);
    opening.catch(() => sessions.delete(key));
  }
  return sessions.get(key);
}

/**
 * Client and session of one mode activation. `open(settings)` resolves with the session; when the service lost it later
 * (restart, more layouts than it keeps), the failing request opens it again and goes on.
 */
export function createLink(api) {
  let session = null;
  let settings = null;
  let reopening = null;
  /** The id of a session that is there in place of the `lost` one; two requests that find it gone share the way back. */
  const reopen = async (lost) => {
    if (session?.sessionId === lost) {
      reopening ||= (async () => { forgetSessions(); session = await ensureSession(api, client, settings); })().finally(() => { reopening = null; });
      await reopening;
    }
    return session.sessionId;
  };
  const client = createClient(viewerTransport(api), { tasks: api.ui.tasks, reopen });
  return {
    client, reopen,
    async open(next, options) { settings = next; session = await ensureSession(api, client, next, options); return session; },
    get session() { return session; },
    id: () => session?.sessionId ?? null,
  };
}

// One follower for the page: a job is followed to its end also when the mode that started it is left.
let follower = null;
export function followJob(api, client, ...args) {
  if (follower?.tasks !== api.ui.tasks) follower = { tasks: api.ui.tasks, follow: createFollower(api.ui.tasks, client) };
  return follower.follow(...args);
}

/** Conductor of the viewer selection: traced shapes win, else the selected nets. */
export function selectionTarget(api, selection = api.selection.get()) {
  if (!selection) return null;
  if (selection.tracedShapeIndices?.length) {
    return { kind: 'trace', label: `trace (${selection.tracedShapeIndices.length} shapes)`, indices: Array.from(selection.tracedShapeIndices), netKeys: [], name: null };
  }
  const keys = selection.netKeys || [];
  if (!keys.length) return null;
  const nets = api.layout.nets() || [];
  const names = [...new Set(keys.map((key) => nets.find((net) => net.key === key)?.name ?? key))];
  const indices = keys.flatMap((netKey) => (api.layout.shapes({ netKey }) || []).map((shape) => shape.index));
  if (!indices.length) return null;
  return { kind: 'net', label: names.length > 3 ? `${names.slice(0, 2).join(', ')} and ${names.length - 2} more names` : names.join(', '), name: names.length === 1 ? names[0] : null, indices, netKeys: [...keys] };
}

/**
 * Viewer net key of a backend net name, or null. The viewer has one entry per name and cell occurrence ({ name: 'D', scope:
 * 'TOP/A/M1' }); the backend writes a name from below the top cell with its path ('A/M1/D').
 */
export function viewerNetKey(api, name) {
  const nets = api.layout.nets() || [];
  const top = api.layout.info()?.cell || '';
  const path = (net) => `${net.scope || ''}/${net.name}`.replace(/^\/+/, '');
  const wanted = String(name);
  const hits = [(net) => path(net) === `${top}/${wanted}`, (net) => net.name === wanted, (net) => path(net) === wanted,
    (net) => String(net.name).toUpperCase() === wanted.toUpperCase()];
  for (const hit of hits) { const found = nets.find(hit); if (found) return found.key; }
  return null;
}

/** The other way round: what the backend calls the viewer's net of this key when the name is that of the net. */
export function backendName(api, key) {
  const net = (api.layout.nets() || []).find((entry) => entry.key === key);
  if (!net) return null;
  const top = api.layout.info()?.cell || '';
  const scope = net.scope && net.scope !== top ? net.scope.startsWith(`${top}/`) ? net.scope.slice(top.length + 1) : net.scope : '';
  return scope ? `${scope}/${net.name}` : net.name;
}

/**
 * Boxes that cover shapes closely enough to ask what is near them: shapes that begin and end in the same squares share one, so that a
 * long wire does not make its whole neighbourhood look like metal (pure; tested).
 */
export function closeBoxes(shapes, square = 25) {
  const boxes = new Map();
  for (const { bbox: { min, max } } of shapes) {
    const key = [...min, ...max].map((v) => Math.floor(v / square)).join();
    const box = boxes.get(key);
    if (!box) boxes.set(key, { min: [min[0], min[1]], max: [max[0], max[1]] });
    else for (const axis of [0, 1]) { box.min[axis] = Math.min(box.min[axis], min[axis]); box.max[axis] = Math.max(box.max[axis], max[axis]); }
  }
  return [...boxes.values()];
}

/** Union bbox of shapes ({min:[x,y], max:[x,y]}) or null. */
export function bboxOf(api, indices, cap = 20000) {
  const list = indices?.length ? api.layout.shapes({ indices: indices.length > cap ? indices.slice(0, cap) : indices }) || [] : [];
  if (!list.length) return null;
  const box = { min: [Infinity, Infinity], max: [-Infinity, -Infinity] };
  for (const { bbox } of list) for (const axis of [0, 1]) {
    box.min[axis] = Math.min(box.min[axis], bbox.min[axis]);
    box.max[axis] = Math.max(box.max[axis], bbox.max[axis]);
  }
  return box;
}

/** Point terminal from a 'pick' event payload. */
export function pickTerminal(pick) {
  if (!pick?.point || pick.shapeIndex == null) return null;
  const { x, y } = pick.point;
  return { id: `pick:${x.toFixed(3)},${y.toFixed(3)}`, label: `point ${pick.layer || '?'} (${x.toFixed(2)}, ${y.toFixed(2)})`,
    spec: { point: [x, y], layer: pick.layer || undefined, tolerance: 0.5 }, at: { x, y, zUm: pick.point.zUm }, layer: pick.layer };
}

/** Wait for one click on geometry: the pick payload, or null after Escape or when the mode ends. */
export function pickOnce(api, signal) {
  return new Promise((resolve) => {
    const done = (value) => { off(); document.removeEventListener('keydown', onKey, true); signal.removeEventListener('abort', onAbort); resolve(value); };
    const onAbort = () => done(null);
    const onKey = (event) => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); done(null); } };
    const off = api.on('pick', (pick) => { if (pick?.shapeIndex != null) done(pick); });
    document.addEventListener('keydown', onKey, true);
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

/**
 * Declares the shapes the mode colours again and again, so that a still view repaints only those (`api.overlay.focus`), and
 * draws them in front of the metal that covers them while `seeThrough`.
 */
export function createFocus(api, name, seeThrough = true) {
  let handle = null;
  let xray = seeThrough;
  const focus = (indices) => {
    if (!api.overlay.focus) return;
    if (!indices?.length) { handle?.remove(); handle = null; } else if (handle) handle.update({ indices, xray });
    else handle = api.overlay.focus(name, { indices, xray });
  };
  focus.seeThrough = (on) => { xray = on; handle?.update({ xray }); };
  return focus;
}

/** The rest of the layout while a net is coloured: neutral grey, because layer colours look like values of a scale. */
export const DIM_OTHERS = Object.freeze({ color: 0x808080, strength: 0.85 });

export const SEE_THROUGH = { id: 'seeThrough', type: 'checkbox', label: 'See through other metal' };
/** "See through other metal" as it was left, in both modes; the parameters (a reload of the layout, the address) win. */
export const seesThrough = (api, params = {}) => (params.seeThrough != null ? String(params.seeThrough) !== 'false' : api.storage.get('seeThrough', true) !== false);

export const COIL = '#9fb2c4';
/** Colour per shape: C contributions on a scale, the coil in one colour (pure; tested). */
export function netColors(maps, joint, colormap) {
  const values = (maps?.capFF || []).filter((v) => v > 0);
  const low = Math.min(...values); const high = Math.max(...values);
  const colorOf = new Map((joint || []).map((shape) => [shape, COIL]));
  (maps?.shapeIndices || []).forEach((shape, i) => { colorOf.set(shape, colormap.sample(high > low ? Math.max(0, maps.capFF[i] - low) / (high - low) : 0)); });
  return { indices: [...colorOf.keys()], colors: [...colorOf.values()], min: values.length ? low : 0, max: values.length ? high : 0 };
}

/** <link rel=stylesheet> for a file next to this module while a mode is on; returns a remover. */
export function loadCss(relative) {
  const href = new URL(relative, import.meta.url).href;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = href;
  link.dataset.plugin = 'rcprobe';
  document.head.append(link);
  return () => link.remove();
}

/** Height (um) of the middle of a layer in the viewer's stack. */
export function layerZ(api, name) {
  const layer = (api.stack.layers() || []).find((entry) => String(entry.name).toUpperCase() === String(name).toUpperCase());
  return layer ? (layer.zBottomUm + layer.zTopUm) / 2 : 0;
}

/**
 * Quick (one net) or Full extraction, on top of the panel of every mode; the net on show goes along. Full comes back as it was
 * left: the table of all nets, or the neighbours of one.
 */
export const isQuick = (id) => id === 'rc-quick';
export function modeSwitch(api, host, current, net = () => null) {
  const { kit } = api.ui;
  const bar = el('div', 'rcp-switch');
  host.prepend(bar);
  if (!isQuick(current)) api.storage.set('fullView', current);
  const go = (id) => { if (id !== current) api.modes.activate(id, net() ? { net: net() } : {}).catch((error) => api.ui.toast(error.message, { kind: 'error' })); };
  kit.form(bar, { fields: [{ id: 'mode', type: 'segmented', label: 'Mode', value: isQuick(current) ? 'quick' : 'full',
    options: [['quick', 'Quick', 'One net in a few seconds'], ['full', 'Full extraction', 'R and C of every net']] }],
  onChange: ({ mode }) => go(mode === 'quick' ? 'rc-quick' : api.storage.get('fullView', 'rc-parasitics')) });
  if (!isQuick(current)) {
    const views = el('div', 'rcp-views');
    for (const [id, title] of [['rc-parasitics', 'All nets'], ['rc-coupling', 'Neighbours of one net']]) {
      const button = kit.button(title, { quiet: true, onClick: () => go(id) });
      button.setAttribute('aria-pressed', String(id === current));
      views.append(button);
    }
    bar.append(views);
  }
}

/** Where the names of the schematic come from: one file or folder per layout. `undefined`: the user never said. */
export function nameFile(api, path) {
  const key = api.layout.info()?.cell ?? '';
  const all = api.storage.get('namesFrom', null) || {};
  if (path !== undefined) api.storage.set('namesFrom', { ...all, [key]: path });
  return path === undefined ? all[key] : path;
}

/**
 * The names of the nets: the layout's, and the schematic's when another plugin knows them (Iprobe, once it has mapped a
 * simulation to the layout). `shown` is what to write for a layout net, `note` its tooltip; `kept`: the `table` of an earlier one.
 */
export function createNames(kept = null) {
  let table;
  let other;
  let twice;
  const titles = new Map();
  const take = (next) => {
    table = next;
    other = new Map(table.nets.filter((row) => row.names?.length).map((row) => [row.net, row.names]));
    const first = [...other.values()].map((list) => list[0]);
    twice = new Set(first.filter((name, i) => first.indexOf(name) !== i));
  };
  take(kept || { nets: [], version: -1 });
  const names = {
    /**
     * `from`: netlist, LVS folder or table on the service's machine that has the names of the schematic (nameFile). `prepare: false`: only the names;
     * the backend otherwise gets ready for a question about one net.
     */
    async load(client, sessionId, { from, prepare = true } = {}) {
      const ask = (more) => client.netNames({ sessionId, ...(prepare ? {} : { prepare }), ...more });
      take(await (from === undefined ? ask() : ask({ namesFrom: from || null }).catch(async (problem) => ({ ...await ask(), problem }))));     // without that file the search still works
      return names;
    },
    reset() { take({ nets: [], version: -1 }); titles.clear(); },
    /** What to call metal without a name ('unnamed M9 in A/B'), from the answers that mention it. */
    learn(rows) { for (const { net, title } of rows || []) if (title) titles.set(net, title); },
    get version() { return table.version; },
    get table() { return table; },
    /** Two pieces of metal of one schematic net are told apart by their names in the layout. */
    shown: (net) => { const name = other.get(net)?.[0]; return name == null ? titles.get(net) ?? net : twice.has(name) ? `${name} (${shortName(net, 16)})` : name; },
    short: (net, max = 24) => { const name = other.get(net)?.[0] ?? titles.get(net) ?? net; return twice.has(name) ? `${shortName(name, Math.max(6, max - 11))} (${shortName(net, 9)})` : shortName(name, max); },
    note: (net) => (other.has(net) ? `${other.get(net).join(', ')}\nin the layout: ${net}` : String(net ?? '')),
    find: (text, limit = 12) => findNets(table.nets, text, limit),
  };
  return names;
}

/** Nets whose layout or schematic name matches: the same name first, then its beginning, a part of the path, anywhere (pure; tested). `*` and `?` as wildcards. */
export function findNets(rows, text, limit = 12) {
  const wanted = String(text || '').trim().toUpperCase();
  const wild = /[*?]/.test(wanted) ? new RegExp(`^${wanted.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.')}$`) : null;
  const rank = (name) => {
    const upper = name.toUpperCase();
    if (wild) return wild.test(upper) || wild.test(upper.split('/').pop()) ? 1 : 9;
    if (upper === wanted) return 0;
    if (upper.startsWith(wanted)) return 1;
    if (upper.split('/').some((part) => part.startsWith(wanted))) return 2;
    return upper.includes(wanted) ? 3 : 9;
  };
  // a second label on the same metal is found as well, after the nets that are called so
  const pinned = (row) => (row.pins || []).some((pin) => rank(pin) < 1) ? 0.5 : 9;
  return rows.map((row, order) => ({ row, order, at: Math.min(...[row.net, ...(row.names || [])].map(rank), pinned(row)) }))
    .filter((hit) => hit.at < 9).sort((a, b) => a.at - b.at || a.order - b.order).slice(0, limit).map((hit) => hit.row);
}

/** Link back to RCprobe's window at the same layout and net. */
export function uiLink(uiUrl, { layoutPath, tech, net, view, run }) {
  if (!uiUrl || !layoutPath) return null;
  const url = new URL(uiUrl);
  for (const [key, value] of Object.entries({ layout: layoutPath, tech, net, view, run })) if (value) url.searchParams.set(key, value);
  return url.toString();
}
