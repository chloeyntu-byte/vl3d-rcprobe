// rc-parasitics: full extraction. R and C of every net in a dock under the 3D view, once the user asks for it; the net or
// pair on show in detail in the inspector. Selecting a row selects the net, flies to it and colours its shapes by capacitance
// contribution; a coupling row shows both nets in two colours plus a link at the strongest coupling location; a net picked
// in 3D selects its row. After a change of the layout, the technology or the conventions the table stays as it was, marked
// outdated, until the user updates it; only the net on show is worked out again.
import { capText, errorText, ohmText, pctText, umText } from '../table/format.js';
import { createClient, viewerTransport } from '../table/client.js';
import { createDetail } from '../table/detail.js';
import { EXTRACTION, INDEXED, followTable } from '../table/progress.js';
import { createParasiticsTable } from '../table/table.js';
import {
  basisHints, CATEGORICAL, DIM_OTHERS, SEE_THROUGH, bboxOf, changeSettings, createFocus, createLink, createNames, editedLayers, editedStructure, el, electricalValues, followJob, layerZ, loadCss, modeSettings, modeSwitch, nameFile, netColors, onTechnology, pickOnce, pickTerminal, selectionTarget,
  backendName, seesThrough, tableOptionsFrom, uiLink, viewerNetKey,
} from './common.js';
import { clearGroup, createLabels, drawLinks } from './draw.js';

const NAME = 'rc-parasitics';
const FILL = '#c2a36b';

/** Values > 0 of a result map as arguments of overlay.shapeScalars, or null (pure; tested). */
function scalars(indices, values, options) {
  const kept = { indices: [], values: [], options };
  (indices || []).forEach((shape, i) => { if (Number.isFinite(values?.[i]) && values[i] > 0) { kept.indices.push(shape); kept.values.push(values[i]); } });
  return kept.indices.length ? kept : null;
}
export const scalarsFromC = (result, net) => scalars(result?.maps?.shapeIndices, result?.maps?.capFF,
  { colormap: 'viridis', dimOthers: DIM_OTHERS, legend: { title: `${net}: C contribution per shape`, unit: 'fF' } });
/** Resistance between each shape and the second end point: the potential for 1 A between the two. */
export const scalarsFromR = (result, to) => scalars(result?.maps?.shapeIndices, result?.maps?.potentialOhm,
  { colormap: 'inferno', dimOthers: DIM_OTHERS, legend: { title: `R to ${to}`, unit: 'Ω' } });

/** Two nets in two colours: shapeColors arguments (pure; tested). */
export function pairColors(a, b, colors = CATEGORICAL) {
  const colorOf = new Map([...(b || []).map((shape) => [shape, colors[1]]), ...(a || []).map((shape) => [shape, colors[0]])]);
  return { indices: [...colorOf.keys()], colors: [...colorOf.values()] };
}

/** Strongest coupling location between a net and `other`, from /neighbours of the net (pure; tested). */
export function strongestLink(result, other) {
  const hit = (result?.neighbours || []).find((entry) => entry.net === other);
  if (!hit?.strongest?.a || !hit.strongest.b) return null;
  return { a: hit.strongest.a.at, b: hit.strongest.b.at, fF: hit.fF, minSpacingUm: hit.minSpacingUm, layers: [hit.strongest.a.layer, hit.strongest.b.layer] };
}

/** A table's sort order from the activation parameters: an object (after a reload) or "key" / "-key" (URL). */
export function sortParam(value) {
  if (value && typeof value === 'object') return value;
  return value ? { key: String(value).replace(/^-/, ''), desc: String(value).startsWith('-') } : null;
}

// The last full extraction of every layout, for the page: the table is read from the session it was made on, also when the
// layout has changed since. Nothing else is kept.
const runs = new Map();            // layout key -> { layout, sessionId, conventions, options, tech, seconds }
export function forgetRuns() { runs.clear(); }

/**
 * The session an extraction goes on with when the backend no longer has its own - it was restarted (pure for a given `link`; tested).
 * Once, for one that is under way and of what is on screen; otherwise `null`: what it had found is gone, and starting over is for the user.
 */
export async function sessionInstead(run, lost, link, { settings, stale }) {
  if (run.sessionId !== lost) return run.sessionId;                   // the other table has been here
  if (stale || run.seconds || run.reopened) return null;
  run.reopened = true;
  await link.open(settings);                                          // the one that is remembered may be the lost one
  run.sessionId = await link.reopen(lost);
  run.jobId = null;
  run.pages.clear();
  return run.sessionId;
}

/** What the task area shows of the extraction, for the panel: the same numbers at the same time; null without a row that knows (pure; tested). */
export function shareInTasks(list) {
  const row = list.find((task) => task.source === 'rcprobe' && ['full', 'final'].includes(task.id) && task.state === 'running');
  return row ? { ...(row.id === 'full' && row.detail ? { label: `extracting: ${row.detail}` } : {}), value: row.known && row.fraction != null ? Math.min(0.99, Math.floor(row.fraction * 100 + 1e-6) / 100) : undefined, max: undefined } : null;
}

/** What kit.progress shows: a count of things, or a share as per cent - "0 / 1" would say nothing (pure; tested). */
export const amountOf = (job) => (!(job?.total > 0) ? { value: undefined, max: undefined } : job.total > 1 ? { value: job.done, max: job.total } : { value: job.done / job.total, max: undefined });

/** Why a table is not that of what is on screen, or '' (pure; tested). */
export function staleReason(run, { layout, conventions, tech }) {
  if (!run) return '';
  if (run.layout !== layout) return 'The layout has changed since';
  if (run.conventions !== conventions) return 'The conventions have changed since';
  return JSON.stringify(run.tech) !== JSON.stringify(tech) ? 'The technology has changed since' : '';
}

export async function activate(api, ctx) {
  const { kit } = api.ui;
  const { params, signal } = ctx;
  const dropCss = [loadCss('../table/detail.css'), loadCss('./modes.css')];
  const link = createLink(api);
  const { client } = link;
  // of the session a table was made on: it is not opened again, and what a finished extraction has answered is not asked again
  const { tasks } = api.ui;
  const tableClient = createClient(viewerTransport(api), { tasks, reopen: async (lost) => {
    const id = await sessionInstead(run, lost, link, { settings, stale: staleReason(run, current()) });
    if (!id) throw Object.assign(new Error('The analysis service was started again, and what it had extracted is gone. Run the extraction again.'), { code: 'RCP-E4004' });
    for (const { source, id: row, title, state } of tasks.list()) if (source === 'rcprobe' && row === 'final' && state !== 'done') tasks.start({ id: row, title }).cancelled();      // it comes again
    return id;
  } });
  const askTable = tableClient.table;
  tableClient.table = async (body) => {
    const { pages } = run; const key = JSON.stringify({ ...body, resume: undefined });
    if (pages.has(key)) return pages.get(key);
    const answer = await askTable(body);
    if (answer.jobState === 'done' && !answer.draft && !answer.pendingNets && !answer.pendingR && !answer.spacingPending && !Object.keys(answer.columnJobs || {}).length) { pages.set(key, answer); if (pages.size > 12) pages.delete(pages.keys().next().value); }
    return answer;
  };
  const names = createNames();
  let seeThrough = seesThrough(api, params);
  const focus = createFocus(api, NAME, seeThrough);
  let settings = modeSettings(api, params);
  let electrical = electricalValues(api);
  if (params.ui) api.storage.set('uiUrl', params.ui);
  let token = 0;                   // of the newest thing shown in 3D
  let renewing = 0;                // the token for which the net on show gets its new values: what is answered with the old ones is asked again then
  // what is selected in the viewer; after a reload the viewer selects it again, which is no new pick
  const selectionKey = (target) => target.netKeys.join() || target.label;
  const now = selectionTarget(api);
  let picked = params.restored ? params.picked ?? null : now && selectionKey(now);
  let picking = false;             // an end point is being chosen in 3D
  let ownKey = null;               // the selection this mode made itself for the row
  const views = { nets: {}, couplings: {} };
  const tables = {};
  const first = params.view === 'couplings' ? 'couplings' : 'nets';
  views[first] = { sort: sortParam(params.sort), groupBy: params.group || null, search: params.search || null };

  // ---------------------------------------------------------------- panel: facts, conventions, job, status
  const panel = el('div', 'rcp-panel');
  ctx.panel.append(panel);
  const facts = el('dl', 'rcp-facts');
  const restsOn = el('div', 'rcp-rests');                        // where the technology has no real values: in sight, for all numbers below
  const formBox = el('div');
  const jobBox = el('div');
  const status = el('div', 'rcp-status');
  status.setAttribute('role', 'status');
  const windowBox = el('p', 'rcp-fine');
  const staleBox = el('div', 'rcp-stale');
  staleBox.setAttribute('role', 'status');
  const detailBox = el('div', 'rcp-d-host');
  const more = el('details', 'rcp-q-more');
  more.append(el('summary', '', 'Options'), facts, formBox, windowBox);
  panel.append(staleBox, restsOn, jobBox, status, detailBox, more);
  modeSwitch(api, panel, NAME, () => { const row = detail?.current()?.row; return row ? row.net ?? row.netA : null; });
  const say = (text, kind = '') => { status.textContent = text; status.className = `rcp-status${kind ? ` is-${kind}` : ''}`; };
  const fail = (error) => { if (!signal.aborted && error.code !== 'RCP-E0499') say(errorText(error), 'error'); };

  const form = kit.form(formBox, {
    fields: [
      { id: 'convention', type: 'select', label: 'What counts', value: settings.convention, options: [['physical', 'As the fields are'], ['signoff', 'As sign-off extractors count']], help: 'For comparing with rule-based extraction: a capacitor\u2019s fingers are ground to its own wires, and lines more than 4 \u00b5m apart on one layer do not couple' },
      { id: 'deviceMode', type: 'select', label: 'Device interiors', value: settings.deviceMode, options: [['ideal', 'Ideal: neighbours only'], ['exclude', 'Left out'], ['conductor', 'Ordinary wiring']] },
      { id: 'devicePatterns', type: 'text', label: 'Device cells', value: settings.devicePatterns, placeholder: 'nch*, mom*', help: 'Name patterns, for layouts without device scopes' },
      { id: 'deviceCoupling', type: 'select', label: 'Wiring to device interiors', value: settings.deviceCoupling, options: [['ground', 'Counts as ground'], ['nets', 'To the net inside']], help: 'For ideal devices; ground is what a sign-off extraction does', visible: (values) => values.deviceMode === 'ideal' },
      { id: 'contactCoupling', type: 'select', label: 'Contacts beside a gate', value: settings.contactCoupling, options: [['count', 'Counted'], ['none', 'Left out']], help: 'Decks without contact capacitance leave them out' },
      { id: 'floatingMetal', type: 'select', label: 'Fill metal', value: settings.floatingMetal, options: [['together', 'One net: “floating metal”'], ['separate', 'Every piece a net of its own']], help: 'Pieces without a name that nothing is connected to; tens of thousands of them take long' },
      { id: 'namesFrom', type: 'text', label: 'Schematic names', value: nameFile(api) ?? '', placeholder: '/path/to/netlist.cdl', help: 'Netlist, LVS folder (svdb), DSPF or a two-column table, on the machine of the service' },
      { id: 'accuracy', type: 'segmented', label: 'Precision', value: settings.accuracy, options: [['coarse', 'Coarse'], ['fine', 'Fine', 'finer mesh, slower']] },
      { id: 'mergeSubstrate', type: 'checkbox', label: 'Count substrate as ground', value: Boolean(settings.mergeSubstrate) },
      { id: 'fly', type: 'checkbox', label: 'Fly to the selected row', value: api.storage.get('fly', true) },
      { ...SEE_THROUGH, value: seeThrough },
    ],
    onChange: (values, changed) => {
      if (changed === 'fly') { api.storage.set('fly', values.fly); return; }
      if (changed === 'seeThrough') { ({ seeThrough } = values); api.storage.set('seeThrough', seeThrough); focus.seeThrough(seeThrough); return; }
      if (changed === 'namesFrom') { renameNets(values.namesFrom.trim()); return; }
      const { fly, seeThrough: _, namesFrom, ...conventions } = values;
      settings = changeSettings(api, conventions);
      changedSince();
    },
  });

  async function renameNets(path) {
    nameFile(api, path);
    if (!link.id()) return;
    try {
      await names.load(client, link.id(), { from: path, prepare: false });
      if (signal.aborted) return;
      renderFacts();
      if (names.table.problem) fail(names.table.problem);
      for (const table of Object.values(tables)) table.refresh();
    } catch (error) { fail(error); }
  }

  function renderFacts() {
    facts.textContent = '';
    const { c, r } = basisHints(api, settings, link.session);
    restsOn.replaceChildren(...[c, r].filter(Boolean));
    const add = (name, ...content) => { const value = el('dd'); value.append(...content); facts.append(el('dt', '', name), value); };
    const { session } = link;
    const info = api.layout.info();
    if (info) add('Layout', `${info.cell}, ${info.shapeCount.toLocaleString('en-US')} shapes`);
    if (!session) return;
    const { namesFrom: [from] = [], problem } = names.table;
    if (problem) add('Schematic names', kit.badge('not read', { kind: 'warn', title: errorText(problem) }));
    else if (from) add('Schematic names', `${from.nets.toLocaleString('en-US')} from ${from.file} (${from.how})`);
    const badges = [];
    const edited = editedLayers(electrical);
    if (edited.length) badges.push(kit.badge(`${edited.length} edited`, { kind: 'info', title: `Edited in the Technology window: ${edited.join(', ')}` }));
    const assumed = session.layers.filter((layer) => layer.assumed?.length);
    if (assumed.length) badges.push(kit.badge(`${assumed.length} assumed`, { kind: 'warn', title: `No value in the ${session.techSource}: ${assumed.map((layer) => layer.name).join(', ')}` }));
    add('Technology', session.techSource, ...badges, ...(api.tech ? [kit.button('Edit…', { quiet: true, title: 'Conductivities and resistances per layer; R follows at once', onClick: () => api.tech.openPanel() })] : []));
  }

  async function renderWindowLink(net) {
    const href = uiLink(api.storage.get('uiUrl', ''), { layoutPath: link.session?.layoutPath, tech: link.session?.techPath, net, view: tabs?.active, run: run ? 1 : null });
    windowBox.textContent = '';
    if (href) {
      const anchor = el('a', 'rcp-uilink', 'Open RCprobe window');
      Object.assign(anchor, { href, target: 'rcprobe-ui', rel: 'noopener', title: 'the result browser at the same layout and net' });
      windowBox.append(anchor, net ? ` at ${net}` : '');
    }
    windowBox.hidden = !href;
  }

  function renderStale() {
    if (run && run.layout !== api.layout.data() && api.layout.changedSince?.(run.revision)?.same) Object.assign(run, { layout: api.layout.data(), revision: api.layout.revision() });      // written again as it was
    const reason = staleReason(run, current());
    staleBox.hidden = !reason;
    main.classList.toggle('is-outdated', Boolean(reason));
    if (!reason) return;
    staleBox.replaceChildren(kit.badge('outdated', { kind: 'warn' }), el('span', '', `${reason}: the table is from before.`), kit.button('Update', { icon: 'refresh', primary: true, title: 'Full extraction again; nets that did not change are taken over', onClick: () => extract() }));
  }

  let progress = null;
  let refining = null;             // progress of the final values behind a draft
  function renderJob(state) {
    if (state.draft && !state.missing && !state.cancelled) {
      if (!refining) {
        progress = null;
        jobBox.textContent = '';
        const { nets } = state;
        jobBox.append(el('p', 'rcp-fine', `${nets.toLocaleString('en-US')} nets, preliminary: first use of this technology. The final values replace them by themselves.`));
        refining = kit.progress(jobBox, {});
      }
      refining.update({ label: state.text, ...(shareInTasks(tasks.list()) || amountOf(state.draft.running ? state.draft : null)) });
      return;
    }
    refining = null;
    if (state.pending > 0 && state.missing > 0) {
      const amount = shareInTasks(tasks.list()) || amountOf(state.job);
      if (!progress) { jobBox.textContent = ''; progress = kit.progress(jobBox, { onCancel: () => tables[tabs.active].cancel() }); }
      progress.update({ label: state.text, ...amount });
      return;
    }
    progress = null;
    jobBox.textContent = '';
    if (!state.cancelled) {
      if (run && !run.seconds && run.started && !(state.pending > 0)) run.seconds = (performance.now() - run.started) / 1000;
      if (run?.seconds) jobBox.append(el('p', 'rcp-fine', `${state.nets.toLocaleString('en-US')} nets extracted in ${run.seconds.toFixed(1)} s`));
      if (state.memory?.reduced) jobBox.append(kit.badge('sums only', { kind: 'info', title: state.memory.message }));
      return;
    }
    const row = el('div', 'rcp-stopped');
    row.append(el('span', '', `Stopped with ${state.missing} of ${state.nets} nets open`), kit.button('Continue', { quiet: true, onClick: () => tables[tabs.active].resume() }));
    jobBox.append(row);
  }

  // ---------------------------------------------------------------- dock: the table
  const runKey = () => api.layout.info()?.key ?? '';
  const conventionsNow = () => JSON.stringify([settings.tech, settings.linkOptions, settings.deviceMode, settings.devicePatterns, settings.convention, settings.deviceCoupling, settings.contactCoupling, settings.floatingMetal, settings.mergeSubstrate, settings.accuracy, editedStructure(api)]);
  const current = () => ({ layout: api.layout.data(), conventions: conventionsNow(), tech: electrical });
  let run = runs.get(runKey()) || null;
  const main = el('div', 'rcp-dock-main');
  const dockBody = ctx.dock({ title: 'RCprobe · Full extraction', position: 'bottom', size: Number(params.size) || 330 });
  dockBody.append(main);
  let tabs = null;

  /** Makes the dock high enough for a dozen rows, or low again, with the keys its edge understands. */
  function resizeDock() {
    const dock = dockBody.closest('.vl3d-dock');
    const edge = dock?.querySelector('.vl3d-dock-handle');
    if (!edge) return;
    const tall = dock.offsetHeight >= 380;
    for (let i = 0, last = -1; i < 24 && dock.offsetHeight !== last && (tall ? dock.offsetHeight > 250 : dock.offsetHeight < 420); i += 1) {
      last = dock.offsetHeight;
      edge.dispatchEvent(new KeyboardEvent('keydown', { key: tall ? 'ArrowDown' : 'ArrowUp', bubbles: true }));
    }
  }

  const detail = createDetail(kit, detailBox, {
    client, names, basis: () => basisHints(api, settings, link.session), getSessionId: link.id, accuracy: () => settings.accuracy, tech: () => electrical,
    emptyText: 'Pick a row, or a net in the 3D view, to see where its capacitance goes, its strongest neighbours and the resistance between its end points.',
    describe: () => [`device interiors: ${settings.deviceMode}`, ...(settings.convention === 'signoff' ? ['counted as sign-off extractors do'] : []), `technology: ${link.session?.techSource ?? 'unknown'}${editedLayers(electrical).length ? ', with the values edited in the Technology window' : ''}`,
      'gate regions (poly over diffusion) count as part of the device: channel capacitance is left to the device model, coupling of other wiring to the gate is included'],
    actions: (row, kind) => (kind === 'couplings' ? [{ label: 'Show link', icon: 'target', run: () => showPair(row, { fly: true }) }] : [{ label: 'Fly to', icon: 'target', run: () => showNet(row, { fly: true }) }]),
    onSeparate: () => { settings = changeSettings(api, { floatingMetal: 'separate' }); form.set({ floatingMetal: 'separate' }); extract({ net: undefined }); },
    onNeighbour: (neighbour, row) => { if (!tabs) return; tabs.select('couplings'); tables.couplings.locate({ net: row.net, other: neighbour.net }, { notify: true }).catch(fail); },
    pickPoint: async (row) => {
      say(`Click a point of ${row.net} in the 3D view; Escape cancels.`);
      picking = true;
      const point = pickTerminal(await pickOnce(api, signal).finally(() => { setTimeout(() => { picking = false; }, 0); }));
      say(point ? `End point: ${point.label}` : '');
      return point;
    },
    onResult: (result, { row, to }) => {
      if (renewing === token) return;
      const map = scalarsFromR(result, to.label);
      token += 1;
      clearExtras();
      if (map) paint(map, (value) => `${ohmText(value)} to ${to.label}`);
      hot.set((result.bottlenecks || []).slice(0, 3).map(({ bbox: [x0, y0, x1, y1], ...spot }, i) => ({ at: { x: (x0 + x1) / 2, y: (y0 + y1) / 2, zUm: layerZ(api, spot.layer) }, kind: i ? 'value' : 'warn',
        text: `${spot.type === 'via' ? `${spot.layer} ×${spot.cuts}` : spot.layer}: ${ohmText(spot.ohm)} (${pctText(spot.share)})` })));
      say(`${row.net}: ${ohmText(result.R)}, labels at the largest contributions`);
    },
  });

  // ---------------------------------------------------------------- 3D
  const links = () => api.overlay.group('rc-parasitics-link');
  const hot = createLabels(api, 'rcp-hot');
  let hover = null;                // { values: Map(shape -> value), label(value) }
  const offHover = api.on('hover', (at) => {
    const value = at?.shapeIndex != null ? hover?.values.get(at.shapeIndex) : null;
    if (value == null) { api.overlay.remove('rcp-hover'); return; }
    api.overlay.label('rcp-hover', { at: at.point, text: `${at.layer || '?'} · ${hover.label(value)}`, kind: 'info', anchor: 'top' });
  });
  function paint(map, label, joint = []) {
    focus([...map.indices, ...joint]);
    if (joint.length) {                                // the coil belongs to the picture of the net, not to its values
      const { colormap, legend } = map.options;
      const scale = netColors({ shapeIndices: map.indices, capFF: map.values }, joint, api.overlay.colormap(colormap));
      api.overlay.shapeColors(NAME, scale, { dimOthers: DIM_OTHERS });
      api.overlay.legend(NAME, { ...legend, colormap, min: scale.min, max: scale.max });
    } else api.overlay.shapeScalars(NAME, { indices: map.indices, values: map.values }, map.options);
    hover = { values: new Map(map.indices.map((shape, i) => [shape, map.values[i]])), label };
  }
  function clearExtras() {
    clearGroup(links());
    hover = null;
    for (const name of ['rcp-link', 'rcp-hover']) api.overlay.remove(name);
    hot.set([]);
  }
  /** Nothing shown: no colours, labels or link in 3D, no selected row, an empty detail. */
  function showNothing() {
    token += 1;
    ownKey = null;
    clearExtras();
    focus(null);
    api.overlay.clearShapes(NAME);
    api.overlay.legend(NAME, null);
    for (const table of Object.values(tables)) table.clearSelection();
    detail.clear();
    renderWindowLink(null);
    api.requestRender();
  }
  const flies = () => api.storage.get('fly', true);
  function flyTo(indices) { const bbox = bboxOf(api, indices); if (bbox) api.camera.flyTo({ bbox }, { padding: 0.3 }); }

  const withTech = () => (electrical ? { tech: electrical } : {});
  const neighboursOf = (row) => client.neighbours({ sessionId: link.id(), net: row.netA, top: 32, accuracy: settings.accuracy, ...withTech() }, { signal, task: { id: 'net', title: `Couplings of ${names.short(row.netA, 24)}` } });
  async function showNet(row, { fly = flies(), select = true, as = '' } = {}) {
    const mine = ++token;
    if (row.netClass === 'floating') {                  // where it is; there is no contribution per piece
      say(`${names.shown(row.net)}…`);
      try {
        const { indices } = await client.netShapes({ sessionId: link.id(), net: row.net });
        if (mine !== token || signal.aborted) return;
        clearExtras();
        focus(indices);
        api.overlay.shapeColors(NAME, { indices, colors: indices.map(() => FILL) }, { dimOthers: DIM_OTHERS });
        api.overlay.legend(NAME, null);
        api.requestRender();
        say(`${names.shown(row.net)}: ${indices.length.toLocaleString('en-US')} shapes`);
      } catch (error) { if (mine === token) fail(error); }
      return;
    }
    say(`${names.shown(row.net)}: colouring by C contribution…`);
    try {
      const [shapes, result] = await Promise.all([client.netMetal({ sessionId: link.id(), net: row.net }),
        client.runJob('/c', { sessionId: link.id(), net: row.net, accuracy: settings.accuracy, maps: true, ...withTech() }, { signal, task: { id: 'net', title: `C of ${names.short(row.net, 24)}` } })]);
      if (mine !== token || signal.aborted) return;
      clearExtras();
      if (select) {                                    // the outline in 3D follows, or goes when the viewer has no such net
        ownKey = viewerNetKey(api, row.net);
        const current = api.selection.get()?.netKeys?.join() || '';
        if (ownKey && current !== ownKey) api.selection.selectNet(ownKey, { fly: false }); else if (!ownKey && current) api.selection.clear();
      }
      const map = scalarsFromC(result, row.net);
      if (map) paint(map, (value) => `C = ${capText(value)}`, shapes.joint); else api.overlay.clearShapes(NAME);
      if (fly) flyTo(shapes.shapeIndices);
      api.requestRender();
      say(`${as}${names.shown(row.net)}: C total ${capText(result.C_total)}, ${shapes.shapeIndices.length.toLocaleString('en-US')} shapes`);
      renderWindowLink(row.net);
    } catch (error) { if (mine === token) fail(error); }
  }

  async function showPair(row, { fly = flies() } = {}) {
    const mine = ++token;
    say(`${names.shown(row.netA)} ↔ ${names.shown(row.netB)}…`);
    try {
      const [a, b, neighbours] = await Promise.all([client.netShapes({ sessionId: link.id(), net: row.netA }), client.netShapes({ sessionId: link.id(), net: row.netB }),
        neighboursOf(row)]);
      if (mine !== token || signal.aborted) return;
      clearExtras();
      const colors = pairColors(a.indices, b.indices);
      focus(colors.indices);
      api.overlay.shapeColors(NAME, colors, { dimOthers: DIM_OTHERS });
      api.overlay.legend(NAME, null);
      const spot = strongestLink(neighbours, row.netB);
      if (spot) {
        drawLinks(api, links(), [{ a: spot.a, b: spot.b, color: '#ffffff', weight: 0.6 }]);
        api.overlay.label('rcp-link', { at: spot.b, text: `${names.short(row.netA, 20)} ↔ ${names.short(row.netB, 20)}\n${capText(row.fF)} · gap ${umText(spot.minSpacingUm)}`, kind: 'value' });
      }
      if (fly) flyTo(colors.indices);                  // both nets: a box around the link alone is too close to read
      api.requestRender();
      say(`${names.shown(row.netA)} ↔ ${names.shown(row.netB)}: ${capText(row.fF)}${spot ? `; strongest at ${spot.layers.join(' / ')}` : ''}`);
      renderWindowLink(row.netA);
    } catch (error) { if (mine === token) fail(error); }
  }

  // ---------------------------------------------------------------- tables
  function makeTable(kind, container) {
    tables[kind] = createParasiticsTable(kit, container, {
      kind, client: tableClient, compact: true, sessionId: () => run.sessionId, options: () => run.options, tech: () => run.tech, view: views[kind], names,
      storage: { get: (key, fallback) => api.storage.get(`dock.${kind}.${key}`, fallback), set: (key, value) => api.storage.set(`dock.${kind}.${key}`, value) },
      onSelect: (row) => {
        if (staleReason(run, current())) { showFresh(kind === 'couplings' ? row : row.net); return; }
        detail.show(row, kind);
        if (kind === 'couplings') showPair(row); else showNet(row);
      },
      onJobs: (jobs) => { run.jobId = jobs.table || run.jobId; followTable((...args) => followJob(api, tableClient, ...args), jobs, run, () => { if (!signal.aborted) for (const table of Object.values(tables)) table.refresh(); }); },
      onRowUpdate: (row) => { if (!staleReason(run, current())) detail.update(row, kind); },
      onStatus: (state) => {
        if (state.error) {
          run?.row?.fail(errorText(state.error));       // the row of the click, when no job ever followed
          if (run) run.row = null;
          if (state.error.code === 'RCP-E4004') { runs.delete(runKey()); run = null; prompt(); }
          fail(state.error);
          return;
        }
        if (tabs?.active === kind || !tabs) renderJob(state);
        tabs?.setNote(kind, state.pending > 0 && !state.total ? '…' : state.total.toLocaleString('en-US'));
        const waiting = container.querySelector('.rcp-computing');
        if (state.pending > 0 && !state.total) { if (!waiting) container.append(el('p', 'rcp-computing', kind === 'couplings' ? 'Computing… the first pairs appear when two neighbouring nets are done.' : 'Computing…')); } else waiting?.remove();
      },
    });
  }
  function keepViews() { for (const kind of Object.keys(tables)) views[kind] = tables[kind].view(); }
  function destroyTables() {
    for (const kind of Object.keys(tables)) { tables[kind].destroy(); delete tables[kind]; }
    main.textContent = '';
    tabs = null;
  }
  /** Before the first extraction: what it does, and the button. */
  function prompt() {
    destroyTables();
    progress = null;
    refining = null;
    jobBox.textContent = '';
    renderStale();
    const box = el('div', 'rcp-prompt');
    main.append(box);
    kit.empty(box, { icon: 'columns', title: 'Full extraction', text: 'R and C of every net, with all couplings between them. A small block takes seconds, one with a thousand nets a few minutes; the 3D view stays usable meanwhile.',
      actions: [{ label: 'Run full extraction', primary: true, onClick: () => extract() }] });
  }
  function showTables(active) {
    destroyTables();
    renderStale();
    tabs = kit.tabs(main, { label: 'Table', active, tabs: [['nets', 'Nets'], ['couplings', 'Couplings']].map(([id, title]) => ({ id, title, render: (box) => makeTable(id, box) })) });
    const grow = kit.button('Taller / lower', { icon: 'chevron', iconOnly: true, quiet: true, title: 'More rows, or more of the picture', onClick: resizeDock });
    grow.classList.add('rcp-grow');
    main.append(grow);
  }

  /** The full extraction of what is on screen now; what an earlier one has and the change did not touch is taken over. */
  async function extract({ net = detail.current()?.row.net ?? detail.current()?.row.netA, other = detail.current()?.row.netB, active = tabs?.active || first, fly = false } = {}) {
    const mine = ++token;
    keepViews();
    say('Indexing the layout…');
    if (!tabs) for (const button of main.querySelectorAll('.rcp-prompt button')) button.disabled = true;
    let started = null;                                              // the run this row belongs to, once there is one
    const cancel = async () => {
      if (!started) { if (mine === token) { token += 1; say(''); if (!tabs && !signal.aborted) prompt(); } return; }
      if (started.jobId) say('Stopping…');
      if (started.jobId) await tableClient.cancel(started.jobId).catch(() => {});
      if (run === started && !signal.aborted) { say(''); for (const table of Object.values(tables)) table.refresh(); }
    };
    const row = tasks.start({ ...EXTRACTION, kind: `full ${runKey()}`, cancel });
    row.update({ etaS: null });                                      // not from the last time: how much is known already is not known yet
    try {
      await row.paint();                                             // what comes next may keep the page busy
      if (mine !== token || signal.aborted) { row.cancelled(); return; }
      const wanted = current();
      const asked = performance.now();
      const session = await link.open(settings, { task: row });
      if (mine !== token || signal.aborted) { row.cancelled(); return; }
      row.update(performance.now() - asked < 400 ? { stages: INDEXED, stage: 'prepare' } : { stage: 'prepare' });
      run = started = { row, cancel, key: runKey(), ...wanted, revision: api.layout.revision?.(), sessionId: session.sessionId, options: tableOptionsFrom(settings), started: performance.now(), seconds: 0, pages: new Map() };
      runs.set(runKey(), run);
      await names.load(client, session.sessionId, { from: nameFile(api), prepare: false }).catch(() => {});
    } catch (error) {
      if (mine !== token || signal.aborted) { row.cancelled(); return; }
      row.fail(errorText(error));
      say('');
      if (tabs) { fail(error); return; }
      destroyTables();
      kit.empty(main, { title: 'The layout could not be analysed', text: errorText(error), actions: [{ label: 'Try again', onClick: () => extract({ net, other, active, fly }) }] });
      return;
    }
    if (mine !== token || signal.aborted) return;
    say('');
    detail.clear();
    renderFacts();
    renderWindowLink(net);
    showTables(active);
    if (net) await find({ net, other, active, fly });
  }
  /** Selects a row of the table that is there and shows it. */
  async function find({ net, other, active, fly }) {
    const mine = token;
    if (active === 'couplings') say(`Waiting for the couplings of ${names.shown(net)}…`);
    const found = await tables[active].locate(active === 'couplings' ? { net, ...(other ? { other } : {}) } : { net }).catch(() => false);
    if (signal.aborted || mine !== token) return;
    const row = found ? tables[active].selectedRow() : null;
    if (row) { detail.show(row, active); if (active === 'couplings') showPair(row, { fly }); else showNet(row, { fly }); return; }
    say('');
    if (!params.restored) say(`${names.shown(net)} is not in the table: nets get their names from net fields, pins and text labels.`, 'warn');
  }
  let asked = null;                // in case the layout is read again before the answer is there
  /** One net (or a pair) of the layout as it is now, without the table: `row` is a net name or a row of the Couplings table. */
  async function showFresh(row, options = {}) {
    const mine = ++token;
    const pair = typeof row === 'object';
    asked = pair ? row : { net: row };
    renewing = mine;
    say(`${pair ? `${names.shown(row.netA)} ↔ ${names.shown(row.netB)}` : names.shown(row)}…`);
    try {
      await link.open(settings);
      if (names.version < 0) await names.load(client, link.id(), { from: nameFile(api) }).catch(() => {});
      if (run?.sessionId === link.id() && run.layout !== api.layout.data()) { run.layout = api.layout.data(); renderStale(); }      // written again with the same content
      const fresh = pair ? await freshPair(row) : (await client.netRow({ sessionId: link.id(), net: row, options: tableOptionsFrom(settings), ...withTech() }, { signal, task: { id: 'net', title: `R and C of ${names.short(row, 24)}` } })).row;
      if (mine !== token || signal.aborted) return;
      renderFacts();
      renewing = 0;
      detail.show(fresh, pair ? 'couplings' : 'nets', { keep: true });
      if (pair) await showPair(fresh, options); else await showNet(fresh, options);
    } catch (error) { if (mine === token) { showNothing(); fail(error); } } finally { if (renewing === mine) renewing = 0; }
  }
  /** A pair with the values of the layout as it is now. */
  async function freshPair(row) {
    const answer = await neighboursOf(row);
    const hit = answer.neighbours.find((entry) => entry.net === row.netB);
    if (!hit) return row;
    const { a, b } = hit.strongest;
    return { layerPairs: b ? [{ a: a.layer, b: b.layer, fF: hit.strongest.fF }] : [], ...row, fF: hit.fF, minSpacingUm: hit.minSpacingUm, status: 'done' };
  }
  /** After a reload: the row is selected again in the table that is there, and its net shown as it is now. */
  async function again({ net, other, active, fly }) {
    const pair = active === 'couplings' && other;
    showFresh(pair ? { netA: net, netB: other } : net, { fly, select: false });
    await tables[active].locate(pair ? { net, other } : { net }).catch(() => {});
  }
  /** Something the table depends on is different now: it stays, marked; the net on show follows at once. */
  function changedSince() {
    renderStale();
    renderFacts();
    const shownNow = detail.current();
    if (shownNow) showFresh(shownNow.kind === 'couplings' ? shownNow.row : shownNow.row.net, { fly: false });
  }

  // ---------------------------------------------------------------- the viewer's side
  /** What was picked in 3D, in the lists or with the find box: `key` tells one pick from another. */
  async function follow(target, key) {
    const known = key === picked;
    picked = key;
    if (known || !target || key === ownKey) return;
    showNothing();                                                // whatever comes next, the old net is not it
    const label = target.name ?? target.label;
    say(`Looking for ${label}…`);
    try {
      await link.open(settings);
      // by its metal, not by its name: a name drawn inside a cell is not the name of the net it is connected to
      const { nets } = await client.netOf({ sessionId: link.id(), indices: target.indices.slice(0, 4000) });
      if (signal.aborted || picked !== key) return;
      // drawn as pins or labels only: then the name, with its path below the top cell
      const net = nets.find((entry) => entry.wiring)?.net ?? (nets.length || !target.name ? null : backendName(api, target.netKeys[0]));
      if (!net) { say(nets.length ? `${label} is metal inside devices only: it has no parasitics of its own.` : `${label} has no metal on a layer the technology describes.`, 'warn'); return; }
      const as = net === label ? '' : `${label} is part of `;
      if (!tabs || staleReason(run, current())) { await showFresh(net, { fly: false, select: false, as }); return; }
      tabs.select('nets');
      let found = await tables.nets.locate({ net });
      if (!found && picked === key && tables.nets.view().search) { tables.nets.setSearch(''); found = await tables.nets.locate({ net }); }      // hidden by the search box
      if (signal.aborted || picked !== key) return;
      const row = found ? tables.nets.selectedRow() : null;
      if (!row && !nets.length) { say(`${label} has no metal on a layer the technology describes.`, 'warn'); return; }
      if (!row) { await showFresh(net, { fly: false, select: false, as }); return; }
      detail.show(row, 'nets');
      showNet(row, { fly: false, select: false, as });
    } catch (error) { if (picked === key) fail(error); }
  }
  const off = [offHover,
    api.on('tasks:changed', ({ tasks: list }) => { const share = shareInTasks(list); if (share) (refining || progress)?.update(share); }),
    api.on('pick', (pick) => {                                      // metal without a net name is no selection of the viewer
      if (picking || !pick || pick.shapeIndex == null || pick.netKey || pick.pin || pick.button === 2) return;
      follow({ kind: 'shape', label: `${pick.layer} metal`, name: null, netKeys: [], indices: [pick.shapeIndex] }, `shape ${pick.shapeIndex}`);
    }),
    api.on('selection:changed', ({ selection }) => { const target = selectionTarget(api, selection); follow(target, target ? selectionKey(target) : null); }),
    onTechnology(api, ({ values }) => {
      electrical = values;
      changedSince();
    }),
    api.on('view:changed', () => {                                  // the link is drawn at the old heights
      const current = detail.current();
      if (current?.kind === 'couplings' && links().children.length) showPair(current.row, { fly: false });
    })];

  renderFacts();
  const wanted = params.net ? { net: params.net, other: params.other, active: first, fly: !params.restored } : null;
  if (['1', 'true'].includes(String(params.run)) && !params.restored) extract(wanted || {});
  else if (run) {                                                  // extracted before: on this layout, or on the version before a change
    showTables(first);
    if (!staleReason(run, current())) link.open(settings).then(async () => { await names.load(client, link.id(), { from: nameFile(api) }).catch(() => {}); if (!signal.aborted) { renderFacts(); if (wanted) await find(wanted); } }).catch(fail);
    else if (wanted) again(wanted);
  } else {
    prompt();
    if (wanted) showFresh(wanted.net, { fly: wanted.fly });
  }

  return {
    deactivate() {
      token += 1;
      for (const stop of off) stop();
      hot.destroy();
      destroyTables();
      detail.destroy();
      for (const drop of dropCss) drop();
    },
    /** What a reload of the layout brings back: the tab with its order, search and grouping, and the net on show. */
    capture() {
      const active = tabs?.active || first;
      const row = detail.current()?.row ?? asked;
      const view = tables[active]?.view() || {};
      return { view: active, net: row ? row.net ?? row.netA : undefined, other: row?.netB, sort: view.sort, search: view.search, group: view.groupBy, seeThrough, picked, restored: true };
    },
  };
}
