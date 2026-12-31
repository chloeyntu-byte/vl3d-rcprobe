// rc-quick: one net while it is being drawn. Search or click a net: its R (port to device contacts), its C and the five
// strongest couplings with the places where they are, in the panel and in 3D. Nothing is computed for any other net. After a
// reload of the layout the same net is worked out again, with what changed since.
import { capText, errorText, ohmText } from '../table/format.js';
import { TABLES, endTask, together } from '../table/progress.js';
import { createQuickView, endLabels, quality, whileDraft } from '../table/quickview.js';
import {
  CATEGORICAL, COIL, DIM_OTHERS, SEE_THROUGH, backendName, basisHints, bboxOf, closeBoxes, changeSettings, createFocus, createLink, createNames, el, editedStructure, electricalValues, followJob, layerZ, loadCss, modeSettings, modeSwitch, nameFile, netColors, onTechnology, seesThrough,
  selectionTarget, viewerNetKey,
} from './common.js';
import { clearGroup, createLabels, drawLinks } from './draw.js';

const NAME = 'rc-quick';
const TOP = 5;
const PLAIN = '#5b7fa6';

/**
 * The answer from before a reload, under the shape numbers of now, when no change was near enough to matter (pure; tested). `since`: what
 * `api.layout.changedSince` says about the version it is of. For a net that ends in a coil the metal up to the coil's other end counts as well.
 */
export function stillRight(kept, since, conventions) {
  if (!kept?.c || !kept.r || !since || kept.conventions !== conventions) return null;
  if (since.touches({ shapes: [...kept.shapes, ...kept.joint, ...kept.alongside] }) || kept.boxes.some((bbox) => since.touches({ bbox, margin: kept.c.reachUm }))
    || kept.beyond.some((bbox) => since.touches({ bbox, margin: 0 }))) return null;
  const now = (list) => Array.from(since.map(list));
  return { ...kept, revision: since.revision, shapes: now(kept.shapes), joint: now(kept.joint), alongside: now(kept.alongside), c: { ...kept.c, maps: { ...kept.c.maps, shapeIndices: now(kept.c.maps.shapeIndices) } }, errors: {} };
}

export async function activate(api, ctx) {
  const { kit } = api.ui;
  const { params, signal } = ctx;
  const dropCss = loadCss('./modes.css');
  const link = createLink(api);
  const { client } = link;
  const names = createNames(params.names);
  let seeThrough = seesThrough(api, params);
  const focus = createFocus(api, NAME, seeThrough);
  const labels = createLabels(api, 'rcp-q');
  const pathLabels = createLabels(api, 'rcp-qr');
  let settings = modeSettings(api, params);
  let tech = electricalValues(api);
  if (params.ui) api.storage.set('uiUrl', params.ui);
  let run = null;                  // AbortController of the net being worked out
  let shown = null;                // { net, c, r, through, shapes, joint }
  let before = params.last || null; // { net, cTotalFF, ohm } of the layout version before
  let asked = null;                // the net to work out again after a reload that comes in between
  let pathOn = null;               // the R row coloured in 3D
  let ownKey = null;               // the selection this mode made itself
  let hover = null;
  let firstRun = true;
  const selectionKey = (target) => target.netKeys.join() || target.label;
  const now = selectionTarget(api);
  let picked = params.restored ? params.picked ?? null : null;

  // ---------------------------------------------------------------- panel
  const panel = el('div', 'rcp-panel rcp-quick');
  ctx.panel.append(panel);
  const status = el('div', 'rcp-status');
  status.setAttribute('role', 'status');
  const more = el('details', 'rcp-q-more');
  more.append(el('summary', '', 'Options'));
  const view = createQuickView(kit, {
    names, onWait: (text) => say(`Indexing… then ${text}`), onNone: (text) => say(`No net matches “${text}”.`, 'warn'), open: async () => {
      if (link.id() && !names.stale && names.version >= 0) return true;
      say('Indexing the layout…');
      try { await ready(); } catch (error) { if (!signal.aborted) say(errorText(error), 'error'); return false; }
      if (/^Indexing/.test(status.textContent)) say('');
      return !signal.aborted;
    },
    onChoose: (net) => work({ net }, { select: true }), onGo: () => flyTo(shown.shapes), onCoupling: flyToCoupling, onPath: showPath, basis: () => basisHints(api, settings, link.session), isPathOn: (path) => pathOn === path, onExact: () => work({ net: shown.net }, { tier: 'full' }),
    emptyText: 'Click it in the 3D view or type its name. You get its resistance, its capacitance and the five strongest couplings.',
    couplingHint: 'click to go there', pathHint: 'click to see the drop along the way in 3D',
  });
  const render = () => view.render(shown, before);
  panel.append(view.search, status, view.body, more);
  modeSwitch(api, panel, NAME, () => shown?.net);
  const say = (text, kind = '') => { status.textContent = text; status.className = `rcp-status${kind ? ` is-${kind}` : ''}`; };
  kit.form(more, {
    fields: [
      { ...SEE_THROUGH, value: seeThrough },
      { id: 'fly', type: 'checkbox', label: 'Go to the net at once', value: api.storage.get('quick.fly', false), help: 'Without a GPU a new view takes seconds to draw' },
      { id: 'accuracy', type: 'segmented', label: 'Precision', value: settings.accuracy, options: [['coarse', 'Coarse'], ['fine', 'Fine', 'finer mesh, slower']] },
      { id: 'deviceMode', type: 'select', label: 'Device interiors', value: settings.deviceMode, options: [['ideal', 'Ideal: neighbours only'], ['exclude', 'Left out'], ['conductor', 'Ordinary wiring']] },
      { id: 'devicePatterns', type: 'text', label: 'Device cells', value: settings.devicePatterns, placeholder: 'nch*, mom*', help: 'Name patterns, for layouts without device scopes' },
    ],
    onChange: (values, changed) => {
      if (changed === 'fly') { api.storage.set('quick.fly', values.fly); return; }
      if (changed === 'seeThrough') { ({ seeThrough } = values); api.storage.set('seeThrough', seeThrough); focus.seeThrough(seeThrough); return; }
      settings = changeSettings(api, { accuracy: values.accuracy, deviceMode: values.deviceMode, devicePatterns: values.devicePatterns });
      if (changed !== 'accuracy') names.stale = true;
      if (shown) work({ net: shown.net }, { fly: false });
    },
  });

  // ---------------------------------------------------------------- search
  let opening = null;
  /** The session and the names of its nets, opened by the first thing that needs them. */
  function ready() {
    opening ||= link.open(settings).then(async () => { await names.load(client, link.id(), { from: nameFile(api) }); names.stale = false; }).finally(() => { opening = null; });
    return opening;
  }
  // ---------------------------------------------------------------- 3D
  const links = () => api.overlay.group('rc-quick-links');
  function flyTo(indices) { const bbox = bboxOf(api, indices); if (bbox) api.camera.flyTo({ bbox }, { padding: 0.35 }); }
  function flyToCoupling(row) {
    const a = row.at.at; const b = row.other?.at || a;
    const { bounds } = api.layout.info();
    const pad = Math.max(3, 8 * (row.minSpacingUm || 0.5), 0.02 * Math.hypot(bounds.maxX - bounds.minX, bounds.maxY - bounds.minY));
    api.camera.flyTo({ bbox: { min: [Math.min(a.x, b.x) - pad, Math.min(a.y, b.y) - pad], max: [Math.max(a.x, b.x) + pad, Math.max(a.y, b.y) + pad] }, zUm: a.zUm }, { padding: 0.5 });
  }
  function clear3d() {
    hover = null;
    clearGroup(links());
    labels.set([]);
    pathLabels.set([]);
    api.overlay.remove('rcp-hover');
  }
  function draw() {
    const { c, joint, net, shapes } = shown;
    clear3d();
    if (!c) {                                            // the net itself, at once; the values follow
      const indices = [...shapes, ...joint];
      focus(indices);
      api.overlay.shapeColors(NAME, { indices, colors: indices.map((_, i) => (i < shapes.length ? PLAIN : COIL)) }, { dimOthers: DIM_OTHERS });
      api.overlay.legend(NAME, null);
      api.requestRender();
      return;
    }
    const scale = netColors(c.maps, joint, api.overlay.colormap('viridis'));
    focus(scale.indices);
    api.overlay.shapeColors(NAME, { indices: scale.indices, colors: scale.colors }, { dimOthers: DIM_OTHERS });
    api.overlay.legend(NAME, { title: `${names.short(net, 28)}: C per shape`, unit: 'fF', min: scale.min, max: scale.max, colormap: 'viridis' });
    hover = { values: new Map(c.maps.shapeIndices.map((shape, i) => [shape, c.maps.capFF[i]])), text: (v) => `C = ${capText(v)}` };
    drawCouplings();
    api.requestRender();
  }
  /** Where the net's own label goes: the shape with the most capacitance. */
  function anchor({ shapeIndices, capFF }) {
    const best = shapeIndices[capFF.reduce((top, v, i) => (v > capFF[top] ? i : top), 0)];
    const [shape] = best == null ? [] : api.layout.shapes({ indices: [best] }) || [];
    return shape ? { x: (shape.bbox.min[0] + shape.bbox.max[0]) / 2, y: (shape.bbox.min[1] + shape.bbox.max[1]) / 2, zUm: layerZ(api, shape.layer) } : null;
  }
  function drawCouplings() {
    if (!shown?.c) return;
    const rows = shown.c.couplings;
    const strongest = Math.max(1e-30, ...rows.map((row) => row.fF));
    drawLinks(api, links(), rows.map((row, i) => ({ row, color: CATEGORICAL[i % CATEGORICAL.length] })).filter(({ row }) => row.other)
      .map(({ row, color }) => ({ a: row.at.at, b: row.other.at, color, weight: row.fF / strongest })));
    const place = anchor(shown.c.maps);
    labels.set([...(place ? [{ at: place, text: names.short(shown.net, 28), kind: 'info' }] : []), ...rows.map((row, i) => ({ at: row.other?.at || row.at.at, text: `${i + 1}  ${names.short(row.net, 20)}  ${capText(row.fF)}`, kind: 'value', color: row.other ? CATEGORICAL[i % CATEGORICAL.length] : undefined }))]);
  }
  /** Colours the way from one end point to the other by the voltage drop for 1 A; the same row again brings C back. */
  async function showPath(path) {
    if (pathOn === path) { pathOn = null; draw(); render(); return; }
    const mine = shown;
    pathOn = path;
    render();
    say(`${mine.net}: resistance along the way…`);
    try {
      await link.open(settings);
      const result = await client.runJob('/r', { sessionId: link.id(), net: mine.net, terminals: [path.from.spec, path.to.spec], accuracy: settings.accuracy, maps: true, ...(tech ? { tech } : {}) }, { signal: run?.signal || signal, task: { id: 'path', title: `Resistance along ${names.short(mine.net, 24)}` } });
      if (shown !== mine || pathOn !== path) return;
      clear3d();
      const { shapeIndices, potentialOhm } = result.maps;
      focus(shapeIndices);
      api.overlay.shapeScalars(NAME, { indices: shapeIndices, values: potentialOhm }, { colormap: 'inferno', dimOthers: DIM_OTHERS, legend: { title: `R to ${endLabels({ paths: [path] })(path.to)}`, unit: 'Ω' } });
      hover = { values: new Map(shapeIndices.map((shape, i) => [shape, potentialOhm[i]])), text: (v) => `${ohmText(v)} to the end` };
      pathLabels.set((result.bottlenecks || []).slice(0, 3).map(({ bbox: [x0, y0, x1, y1], ...spot }) => ({ at: { x: (x0 + x1) / 2, y: (y0 + y1) / 2, zUm: layerZ(api, spot.layer) }, kind: 'value',
        text: `${spot.type === 'via' ? `${spot.layer} ×${spot.cuts}` : spot.layer}  ${ohmText(spot.ohm)}` })));
      api.requestRender();
      say('');
    } catch (error) { if (shown === mine && error.code !== 'RCP-E0499') { pathOn = null; render(); say(errorText(error), 'error'); } }
  }

  // ---------------------------------------------------------------- the work
  function forget() {
    run?.abort();
    run = null;
    shown = null;
    pathOn = null;
    clear3d();
    focus(null);
    api.overlay.clearShapes(NAME);
    api.overlay.legend(NAME, null);
    api.requestRender();
  }
  /** `want`: { net } or { indices, label } or { instance }. C and R are asked for side by side; each is shown as soon as it is there. */
  async function work(want, { fly = api.storage.get('quick.fly', false), select = false, tier = 'quick' } = {}) {
    const label = want.net != null ? names.shown(want.net) : want.label;
    run?.abort();
    const mine = new AbortController();
    run = mine;
    asked = want.net ?? null;
    signal.addEventListener('abort', () => mine.abort(), { once: true, signal: mine.signal });
    const live = () => run === mine && !signal.aborted;
    const started = performance.now();
    let row = null;
    // nothing of the former net stays readable; its colours go with the first picture of the new one, a moment later
    clear3d();
    shown = null;
    pathOn = null;
    // after a reload the numbers of before stay readable, marked, until the new ones are there
    if (params.restored && params.kept?.net === want.net && params.kept?.c && firstRun) view.render({ ...params.kept, errors: {}, old: true }, null); else view.body.replaceChildren();
    firstRun = false;
    say(link.id() ? `${label}…` : 'Indexing the layout…');
    try {
      if (!link.id() || names.stale || names.version < 0) await ready();
      if (!live()) return;
      say(`${label}…`);
      const where = want.net != null ? { net: want.net } : want.instance ? { instance: want.instance } : { indices: want.indices.slice(0, 4000), names: want.names };
      const errors = {};
      const jobs = { c: {}, r: {} };
      row = api.ui.tasks.start({ id: 'quick', title: `R and C of ${names.short(want.net ?? label, 24)}`, kind: `quick ${tier} ${label}`, cancel: () => { mine.abort(); if (run === mine) { run = null; say('Stopped'); if (shown) { shown = { ...shown, errors: { c: true, r: true } }; render(); } } } });
      const tell = (part, job) => { jobs[part] = job; row.update(together(Object.values(jobs))); };
      const quickly = (body, part) => client.runJob('/quick', { sessionId: link.id(), ...body, parts: [part], top: TOP, tier, accuracy: settings.accuracy, ...(tech ? { tech } : {}) }, { signal: mine.signal, interval: 60, report: (job) => tell(part, job) });
      // a net known by name needs no round trip before its numbers are on their way
      const early = want.net != null ? Object.fromEntries(['c', 'r'].map((part) => [part, quickly({ net: want.net }, part)])) : null;
      for (const answer of Object.values(early || {})) answer.catch(() => {});                 // looked at below
      const metal = await client.netMetal({ sessionId: link.id(), ...where });
      if (!live()) return;
      // `revision` and the boxes tell after a reload whether the answer still holds; they are of the layout the answer is of, so they are made now and not when it is gone
      shown = { net: metal.net, shapes: metal.shapeIndices, joint: metal.joint, alongside: metal.alongside || [], errors, through: null, revision: api.layout.revision?.() };
      names.learn([metal]);
      asked = metal.net;
      if (metal.aliases !== names.version) names.load(client, link.id(), { from: nameFile(api) }).then(() => { if (live()) { render(); drawCouplings(); } }, () => {});
      render();
      draw();
      const ask = async (part) => {
        const first = early?.[part];
        if (first) delete early[part];
        const answer = await (first || quickly({ net: metal.net }, part));
        if (!live()) return;
        tell(part, { state: 'done' });
        names.learn(answer[part]?.couplings);
        shown = { ...shown, tier: answer.tier, [part]: answer[part], ...(part === 'r' ? { through: answer.through } : {}) };
        render();
        if (part === 'c' && !pathOn) draw();
      };
      const failed = (await Promise.all(['c', 'r'].map((part) => ask(part).then(() => null, (error) => { errors[part] = error; return error; })))).find(Boolean);
      if (!live()) return;
      // the camera last: without a GPU its frame takes longer than the numbers, and nothing else happens meanwhile
      if (select || fly) setTimeout(() => { if (!live()) return; if (select) follow(metal.net); if (fly) flyTo(metal.shapeIndices); }, 30);
      if (failed) { endTask(row, failed); render(); say(errorText(failed), 'error'); return; }
      row.done();
      const seconds = (performance.now() - started) / 1000;
      const other = want.net == null && want.label && !want.instance && want.label !== metal.net && want.label !== names.shown(metal.net) && !/ metal$/.test(want.label);
      say(`${other ? `${want.label} is part of ${names.shown(metal.net)}. ` : ''}${metal.net === before?.net && params.restored ? 'Updated' : 'Done'} in ${seconds.toFixed(1)} s`);
      if (shown.revision != null && shown.revision === api.layout.revision()) {
        const boxes = (indices) => closeBoxes(indices.length ? api.layout.shapes({ indices }) || [] : []);
        shown = { ...shown, boxes: boxes(shown.shapes), beyond: boxes([...shown.joint, ...shown.alongside]) };
      }
      await whileDraft(() => shown, () => ask('c'), live, { follow: solved });
    } catch (error) {
      if (row) endTask(row, error);
      if (!live() || error?.code === 'RCP-E0499') return;
      forget();
      view.render(null);
      say(errorText(error), 'error');
    }
  }
  /** A draft that was kept over a reload goes on to its final values. */
  const solved = (jobId, onEnd) => followJob(api, client, jobId, TABLES, { onEnd });
  async function settle(kept) {
    const live = () => shown?.net === kept.net && !run && !signal.aborted;
    if (quality(kept) !== 'draft') return;
    await ready();
    await whileDraft(() => shown, async () => {
      const answer = await client.runJob('/quick', { sessionId: link.id(), net: kept.net, parts: ['c'], top: TOP, tier: 'quick', accuracy: settings.accuracy, ...(tech ? { tech } : {}) }, { signal });
      if (!live()) return;
      shown = { ...shown, c: answer.c };
      render();
      if (!pathOn) draw();
    }, live, { follow: solved });
  }
  /** The viewer's own selection goes with the net found by name, or goes away when the viewer knows no such net. */
  function follow(net) {
    ownKey = viewerNetKey(api, net);
    const current = api.selection.get()?.netKeys?.join() || '';
    if (ownKey && current !== ownKey) api.selection.selectNet(ownKey, { fly: false }); else if (!ownKey && current) api.selection.clear();
  }
  function fromSelection(selection) {
    const target = selectionTarget(api, selection);
    const instance = !target && selection?.instancePaths?.length === 1 ? selection.instancePaths[0] : null;
    // a net the viewer has a name for, but no shape
    const bare = !target && selection?.netKeys?.length ? { indices: [], netKeys: [...selection.netKeys], name: null, label: backendName(api, selection.netKeys[0]) } : null;
    const chosen = target || bare;
    const key = chosen ? selectionKey(chosen) : instance;
    if (key === picked) return;
    picked = key;
    if (!key || key === ownKey) return;
    if (!chosen) { if (api.layout.devices?.().some((device) => device.kind === 'inductor' && (device.hierPath === instance || device.hierPath.startsWith(`${instance}/`)))) work({ instance, label: instance.split('/').pop() }, { fly: false }); return; }
    // the viewer may know a net by its pin figures only: the backend then goes by its names
    const known = [...chosen.netKeys.map((netKey) => backendName(api, netKey)), chosen.name].filter(Boolean);
    work({ indices: chosen.indices, names: known, label: chosen.name ?? chosen.label }, { fly: false });
  }
  /** Metal without a net name - most of it, in a layout with labels in the top cell only - is no selection of the viewer. */
  function fromPick(pick) {
    if (!pick || pick.shapeIndex == null || pick.netKey || pick.pin || pick.button === 2) return;
    if (shown && (shown.shapes.includes(pick.shapeIndex) || shown.joint.includes(pick.shapeIndex))) return;
    work({ indices: [pick.shapeIndex], label: `${pick.layer} metal` }, { fly: false });
  }

  const off = [
    api.on('selection:changed', ({ selection }) => fromSelection(selection)),
    api.on('pick', fromPick),
    api.on('hover', (at) => {
      const v = at?.shapeIndex != null ? hover?.values.get(at.shapeIndex) : null;
      if (v == null) { api.overlay.remove('rcp-hover'); return; }
      api.overlay.label('rcp-hover', { at: at.point, text: `${at.layer || '?'} · ${hover.text(v)}`, kind: 'info', anchor: 'top' });
    }),
    api.on('view:changed', () => { if (shown?.c && !pathOn) drawCouplings(); }),
    onTechnology(api, ({ values, structure }) => {
      tech = values;
      if (structure) names.stale = true;                              // another session
      if (shown) { remember(); work({ net: shown.net }, { fly: false }); }
    })];
  const conventions = () => JSON.stringify([settings.tech, settings.linkOptions, settings.deviceMode, settings.devicePatterns, settings.convention, settings.deviceCoupling, settings.contactCoupling, settings.floatingMetal, settings.accuracy, tech, editedStructure(api)]);
  function remember() { if (shown?.c || shown?.r) before = { net: shown.net, cTotalFF: shown.c?.cTotalFF, ohm: shown.r?.ohm, cEstimate: shown.c?.estimate, rEstimate: shown.r?.estimate }; }

  view.render(null);
  const same = params.kept ? stillRight(params.kept, api.layout.changedSince?.(params.kept.revision), conventions()) : null;
  if (same) {
    shown = same;
    asked = same.net;
    render();
    draw();
    say('No change near this net');
    settle(same).catch((error) => { if (!signal.aborted) say(errorText(error), 'error'); });
  } else if (params.net) work({ net: String(params.net) }, { fly: !params.restored, select: !params.restored });
  else if (!params.restored) {
    if (now) fromSelection(api.selection.get());
    // also gets the backend ready for the first net, so that it does not wait for the index
    if (!run) ready().then(() => { if (view.searching()) view.list(); }, (error) => { if (!signal.aborted) say(errorText(error), 'error'); });
  }

  return {
    deactivate() {
      run?.abort();
      for (const stop of off) stop();
      labels.destroy();
      pathLabels.destroy();
      clearGroup(links());
      dropCss();
    },
    capture() {
      remember();
      const kept = shown?.c && shown.r && shown.boxes ? { ...shown, errors: null, conventions: conventions() } : null;
      return { net: shown?.net ?? asked ?? undefined, last: before, kept, names: names.table, picked, seeThrough, restored: true };
    },
  };
}
