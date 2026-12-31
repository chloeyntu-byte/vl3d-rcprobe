// rc-coupling: coupling neighbours of the selected net. Each neighbour gets its own colour, a static link from the
// selected net to the neighbour's strongest coupling location (width follows fF) and a label "net · fF · gap";
// everything else fades. The panel lists the neighbours (sortable, show/hide, click to fly there), filters by
// mechanism (area / fringe / lateral) and sets top-N. Every C is the number the
// Couplings table shows for the same pair. Nothing but this net's neighbours is computed.
import { capText, errorText, pctText, umText } from '../table/format.js';
import { basisHints, CATEGORICAL, DIM_OTHERS, SEE_THROUGH, bboxOf, createFocus, createLink, createNames, el, electricalValues, loadCss, modeSettings, modeSwitch, nameFile, onTechnology, seesThrough, selectionTarget } from './common.js';
import { clearGroup, createLabels, drawLinks } from './draw.js';

const NAME = 'rc-coupling';
const TARGET_COLOR = '#d8e0da';
const MECHANISMS = [['all', 'All'], ['area', 'Area (plates)'], ['fringe', 'Fringe'], ['lateral', 'Lateral (same layer)']];

/**
 * Colour per neighbour net (pure; tested): entries of `book` (Map net -> colour) never change; new nets, strongest
 * first over all mechanisms, get the palette colour least used so far. Filter, sorting and top-N only choose
 * which nets are listed, so a neighbour keeps its colour through all of them.
 */
export function neighbourColors(neighbours, book = new Map(), palette = CATEGORICAL) {
  const used = new Map(palette.map((c) => [c, 0]));
  for (const c of book.values()) used.set(c, (used.get(c) || 0) + 1);
  for (const n of [...(neighbours || [])].sort((a, b) => b.fF - a.fF)) {
    if (n.net === 'substrate' || book.has(n.net)) continue;
    const c = palette.reduce((best, x) => (used.get(x) < used.get(best) ? x : best), palette[0]);
    used.set(c, used.get(c) + 1);
    book.set(n.net, c);
  }
  return book;
}

const valueOf = (neighbour, mechanism) => (mechanism === 'all' ? neighbour.fF : neighbour.byMechanism?.[mechanism] || 0);

/** Denominator of the Share column: C of every neighbour and the substrate within the mechanism (fF). */
export function shareTotal(res, mechanism = 'all') {
  const total = res?.totals?.[mechanism];
  return Number.isFinite(total) ? total : (res?.neighbours || []).reduce((sum, n) => sum + valueOf(n, mechanism), 0);
}

/**
 * /neighbours result -> rows (strongest first), shape colours and links for the chosen mechanism (pure; tested).
 * mechanism: 'all' | 'area' | 'fringe' | 'lateral'; hidden: Set of net names; book: net -> colour (neighbourColors).
 * Row value and share are those of the chosen mechanism.
 */
export function neighbourView(res, { mechanism = 'all', hidden = new Set(), colors = CATEGORICAL, book = new Map(), targetIndices = [] } = {}) {
  const total = shareTotal(res, mechanism);
  const colorOf = neighbourColors(res?.neighbours, book, colors);
  const rows = (res?.neighbours || []).map((n) => ({ ...n, value: valueOf(n, mechanism), color: colorOf.get(n.net) || null, visible: !hidden.has(n.net) }))
    .filter((n) => mechanism === 'all' || n.value > 0).map((n) => ({ ...n, share: total > 0 ? n.value / total : 0 })).sort((a, b) => b.value - a.value);
  const strongest = Math.max(1e-30, ...rows.filter((r) => r.visible).map((r) => r.value));
  const colorOfShape = new Map(targetIndices.map((shape) => [shape, TARGET_COLOR]));
  const links = [];
  for (const row of rows) {
    if (!row.visible || !row.color) continue;
    for (const shape of row.shapeIndices || []) if (!colorOfShape.has(shape)) colorOfShape.set(shape, row.color);
    if (row.strongest?.a && row.strongest.b) links.push({ net: row.net, a: row.strongest.a.at, b: row.strongest.b.at, color: row.color, weight: row.value / strongest, fF: row.value, gap: row.minSpacingUm });
  }
  return { rows, total, colors: { indices: [...colorOfShape.keys()], colors: [...colorOfShape.values()] }, links };
}

/** What the Share column divides by, in words (pure; tested). */
export function shareText(res, mechanism, listed) {
  const what = mechanism === 'all' ? 'C' : `${mechanism} C`;
  const count = res.neighbourCount ?? (res.neighbours || []).length;
  return `Share: ${what} ÷ ${capText(shareTotal(res, mechanism))}, the ${what} of all ${count} neighbours${listed < count ? ' (also those not listed)' : ''}.`;
}

export async function activate(api, ctx) {
  const { kit } = api.ui;
  const { params, signal } = ctx;
  const dropCss = loadCss('./modes.css');
  const link = createLink(api);
  const names = createNames();
  const tags = createLabels(api, 'rcp-nb');
  let seeThrough = seesThrough(api, params);
  const focus = createFocus(api, NAME, seeThrough);
  const settings = modeSettings(api, params);
  let tech = electricalValues(api);
  let target = null;               // { label, net | null, indices }
  let result = null;
  let token = 0;
  let table = null;
  let restored = Boolean(params.restored);   // the first result after a reload keeps what was hidden
  let hidden = new Set(params.hidden || []);
  let book = new Map();            // neighbour net -> colour, kept while the same net is shown
  let mechanism = MECHANISMS.some(([id]) => id === params.mechanism) ? params.mechanism : 'all';
  let top = Math.min(32, Math.max(1, Number(params.top) || api.storage.get('coupling.top', 8)));
  let labels = api.storage.get('coupling.labels', true);

  // ---------------------------------------------------------------- panel
  const panel = el('div', 'rcp-panel');
  ctx.panel.append(panel);
  const facts = el('dl', 'rcp-facts');
  const status = el('div', 'rcp-status');
  status.setAttribute('role', 'status');
  const formBox = el('div');
  const listBox = el('div');
  const shareNote = el('p', 'rcp-fine rcp-share');
  panel.append(facts, status, formBox, listBox, shareNote);
  modeSwitch(api, panel, NAME, () => target?.net);
  const say = (text, kind = '') => { status.textContent = text; status.className = `rcp-status${kind ? ` is-${kind}` : ''}`; };
  kit.form(formBox, {
    fields: [
      { id: 'mechanism', type: 'select', label: 'Mechanism', value: mechanism, options: MECHANISMS },
      { id: 'top', type: 'number', label: 'Neighbours', value: top, min: 1, max: 32, integer: true, help: 'The strongest ones, 32 at most' },
      { id: 'labels', type: 'checkbox', label: 'Labels in the 3D view', value: labels },
      { ...SEE_THROUGH, value: seeThrough },
    ],
    onChange: (values, changed) => {
      ({ mechanism, top, labels, seeThrough } = values);
      if (changed === 'seeThrough') { api.storage.set('seeThrough', seeThrough); focus.seeThrough(seeThrough); return; }
      if (changed === 'top') { api.storage.set('coupling.top', top); if (target) compute(target); return; }
      if (changed === 'labels') api.storage.set('coupling.labels', labels);
      draw();
    },
  });

  /** The former net is gone from the panel and from 3D. */
  function showNothing() {
    target = null;
    result = null;
    focus(null);
    clearGroup(links());
    drawLabels([]);
    api.overlay.clearShapes(NAME);
    api.requestRender();
    showEmpty();
  }
  function showEmpty() {
    table?.destroy();
    table = null;
    facts.textContent = '';
    listBox.textContent = '';
    listBox.className = '';
    shareNote.textContent = '';
    say('');
    kit.empty(listBox, { title: 'No net selected', icon: 'target', text: 'Click a net in the 3D view, or run a physical trace, to see what couples to it.' });
  }
  function showList(rows) {
    if (!table) {
      listBox.textContent = '';
      listBox.className = 'rcp-neighbours';
      table = kit.table(listBox, {
        noun: 'neighbour', rowKey: 'net', rows, search: false, columnMenu: false, sort: { key: 'value', desc: true }, exportName: 'coupling-neighbours',
        columns: [
          // numbers with their unit as one text: the inspector is too narrow for a unit column each
          { key: 'net', title: 'Neighbour', width: 84, fixed: true, grow: true, value: (row) => row.net, render: nameCell },
          { key: 'value', title: 'C', kind: 'cap', width: 70, format: capText },
          { key: 'share', title: 'Share', kind: 'percent', width: 56, format: pctText, help: 'C ÷ the C of every neighbour and the substrate, within the mechanism' },
          { key: 'minSpacingUm', title: 'Min gap', kind: 'um', width: 74, format: umText },
        ],
        onSelect: flyToSpot, onActivate: flyToSpot,
      });
    } else table.setRows(rows);
  }
  /** Net name with a check box in the neighbour's colour: shows or hides it in 3D. */
  function nameCell(row) {
    const cell = el('span', 'rcp-neighbour');
    if (row.color) {
      const box = el('input');
      box.type = 'checkbox';
      box.checked = !hidden.has(row.net);
      box.style.accentColor = row.color;
      box.style.outline = `2px solid ${row.color}`;
      box.dataset.color = row.color;
      box.setAttribute('aria-label', `Show ${row.net} in 3D`);
      box.addEventListener('change', () => { if (box.checked) hidden.delete(row.net); else hidden.add(row.net); draw({ list: false }); });
      cell.append(box);
    }
    cell.append(el('span', '', row.net === 'substrate' ? row.net : names.short(row.net, 16)));
    cell.title = row.net === 'substrate' ? 'Substrate: an ideal plane below the stack, no link drawn' : names.note(row.net);
    return cell;
  }
  function flyToSpot(row) {
    const from = row.strongest?.a?.at;
    if (!from) return;
    const to = row.strongest.b?.at || from;
    const { bounds } = api.layout.info();
    const pad = Math.max(4, 10 * (row.minSpacingUm || 1), 0.06 * Math.hypot(bounds.maxX - bounds.minX, bounds.maxY - bounds.minY));
    api.camera.flyTo({ bbox: { min: [Math.min(from.x, to.x) - pad, Math.min(from.y, to.y) - pad], max: [Math.max(from.x, to.x) + pad, Math.max(from.y, to.y) + pad] } }, { padding: 0.6 });
  }

  // ---------------------------------------------------------------- 3D
  const links = () => api.overlay.group('rc-coupling-links');
  function drawLabels(list) {
    tags.set((labels ? list.slice(0, 32) : []).map((entry) => ({ at: entry.b, text: `${names.short(entry.net, 20)} · ${capText(entry.fF)}${entry.gap != null ? ` · ${umText(entry.gap)}` : ''}`, kind: 'value', color: entry.color })));
  }
  function draw({ list = true } = {}) {
    if (!result) return;
    const view = neighbourView(result, { mechanism, hidden, book, targetIndices: target.indices });
    if (view.colors.indices.length) api.overlay.shapeColors(NAME, view.colors, { dimOthers: DIM_OTHERS });
    drawLinks(api, links(), view.links);
    drawLabels(view.links);
    if (list) showList(view.rows);        // the rows stay as they are while neighbours are hidden and shown
    shareNote.textContent = shareText(result, mechanism, view.rows.length);
    api.requestRender();
  }

  async function compute(next, { fly = false } = {}) {
    const mine = ++token;
    const same = target && (target.net || target.label) === (next.net || next.label);
    say('Computing neighbours…');
    try {
      await link.open(settings);
      if (names.version < 0) await names.load(link.client, link.id(), { from: nameFile(api) }).catch(() => {});
      const ask = (selection) => link.client.neighbours({ sessionId: link.id(), ...selection, top, accuracy: settings.accuracy, ...(tech ? { tech } : {}) },
        { signal, task: { id: 'neighbours', title: `Neighbours of ${names.short(next.net || next.label, 24)}` } });
      // a net the backend has no such name for (it names metal by its topmost label): its shapes will do
      const byName = () => ask({ net: next.net }).catch((error) => { if (error.code === 'RCP-E2001' && next.indices?.length) return ask({ indices: next.indices }); throw error; });
      const [answer, shapes] = await Promise.all([next.net ? byName() : ask({ indices: next.indices }),
        next.indices || link.client.netShapes({ sessionId: link.id(), net: next.net }).then((found) => found.indices)]);
      if (mine !== token || signal.aborted) return;
      target = { ...next, indices: shapes };
      result = answer;
      if (!same && !restored) hidden = new Set();
      if (!same) book = new Map();
      restored = false;
      focus([...new Set([...shapes, ...answer.neighbours.flatMap((n) => n.shapeIndices || [])])]);     // hiding, filter: only these change
      draw();
      facts.textContent = '';
      for (const [name, value] of [['Net', names.shown(target.label)], ['C total', capText(answer.C_total)]]) facts.append(el('dt', '', name), el('dd', '', value));
      const { c: hint } = basisHints(api, settings, link.session);
      if (hint) facts.lastChild.append(' ', hint);
      say('');
      if (fly) { const bbox = bboxOf(api, shapes); if (bbox) api.camera.flyTo({ bbox }, { padding: 0.3 }); }
    } catch (error) { if (mine === token && !signal.aborted) { showNothing(); say(errorText(error), 'error'); } }
  }

  function fromSelection(selection) {
    const next = selectionTarget(api, selection);
    if (next) compute({ label: next.label, net: next.name, indices: next.indices });
    return Boolean(next);
  }

  let timer = 0;
  const off = [
    onTechnology(api, ({ values }) => { tech = values; if (target) compute(target); }),
    api.on('selection:changed', ({ selection }) => { clearTimeout(timer); timer = setTimeout(() => fromSelection(selection), 200); }),
    api.on('view:changed', () => { if (result) drawLinks(api, links(), neighbourView(result, { mechanism, hidden, book, targetIndices: target.indices }).links); })];

  showEmpty();
  if (params.net) compute({ label: params.net, net: params.net }, { fly: !params.restored }); else fromSelection();

  return {
    deactivate() {
      token += 1;
      clearTimeout(timer);
      for (const stop of off) stop();
      tags.destroy();
      clearGroup(links());
      table?.destroy();
      dropCss();
    },
    capture: () => ({ net: target?.net || undefined, mechanism, top, seeThrough, hidden: [...hidden], restored: true }),
  };
}
