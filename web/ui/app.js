// RCprobe's own window over the RCprobe HTTP API (rcprobe ui): Quick, one net at a time, and Full extraction, a PEX-style result
// browser that is filled when the user asks for it. It runs without the viewer,
// so its tables, buttons and badges come from the copy of the viewer's kit in web/kit (tools/sync_kit.mjs).
import { createKit } from '../kit/index.js';
import { tasks } from '../kit/task-area.js';
import { createClient, httpTransport } from '../table/client.js';
import { createNames, fileBasis } from '../modes/common.js';
import { createDetail } from '../table/detail.js';
import { INDEXING, EXTRACTION, TABLES, INDEXED, createFollower, endTask, followTable, together } from '../table/progress.js';
import { errorText } from '../table/format.js';
import { createQuickView, whileDraft } from '../table/quickview.js';
import { createParasiticsTable } from '../table/table.js';
import { DEFAULT_SETTINGS, describe, exportSettings, importSettings, sanitize, sessionOptions, tableOptions, withCli } from './settings.js';

const $ = (id) => document.getElementById(id);
const transport = httpTransport('');
const client = createClient(transport, { tasks, reopen: (lost) => reopenSession(lost) });
/** The service was started again and knows the layout no more: it is opened as before, once for all requests that find out. */
let reopening = null;
async function reopenSession(lost) {
  if (app.session?.sessionId === lost) {
    reopening ||= client.runJob('/ui-api/open', app.opened, { lost: false }).then((info) => { app.session = info; }).finally(() => { reopening = null; });
    await reopening;
  }
  return app.session.sessionId;
}
const follow = createFollower(tasks, client);

// ---------------------------------------------------------------- storage (fails soft)
const LS = 'rcprobe.ui.';
const storage = {
  get(k, d) { try { const v = localStorage.getItem(LS + k); return v == null ? d : JSON.parse(v); } catch (_) { return d; } },
  set(k, v) { try { if (v === undefined) localStorage.removeItem(LS + k); else localStorage.setItem(LS + k, JSON.stringify(v)); } catch (_) { /* private mode */ } },
};
const tableStore = (kind) => ({ get: (k, d) => storage.get(`table.${kind}.${k}`, d), set: (k, v) => storage.set(`table.${kind}.${k}`, v) });
const kit = createKit(storage);
const THEME_ICONS = {
  sun: '<circle cx="8" cy="8" r="3"/><path d="M8 1.5v1.25M8 13.25v1.25M1.5 8h1.25M13.25 8h1.25M3.4 3.4l.9.9M11.7 11.7l.9.9M3.4 12.6l.9-.9M11.7 4.3l.9-.9"/>',
  moon: '<path d="M13 9.5A5.5 5.5 0 0 1 6.5 3a5.5 5.5 0 1 0 6.5 6.5Z"/>',
};
const drawnIcon = (body) => `<svg class="vl3d-kit-icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;

const app = {
  config: null, settings: sanitize(storage.get('settings', null)), locked: [],
  session: null, layout: null, tech: null, tables: {}, tab: 'nets', detail: null, lastViewerLink: null,
  mode: 'quick', ran: false, quick: null,
};
window.__RCPROBE_UI = app;

// ---------------------------------------------------------------- small helpers
function setIcon(btn, name, label) { btn.innerHTML = `${THEME_ICONS[name] ? drawnIcon(THEME_ICONS[name]) : kit.icons[name]}${label ? `<span>${label}</span>` : ''}`; }
function status(s) {
  $('statusText').textContent = s.text;
  $('statusDot').className = `status-dot${s.kind === 'error' ? ' error' : s.running ? ' running' : ''}`;
  const button = $('jobBtn');
  button.hidden = !s.action;
  if (!s.action) return;
  button.textContent = s.action.label;
  button.onclick = async () => { button.disabled = true; try { await s.action.run(); } finally { button.disabled = false; } };
}
const base = (p) => String(p || '').split('/').pop();

function renderSummary() {
  const info = app.session;
  $('sumLayout').textContent = info ? `${info.cell || base(app.layout)} · ${info.shapeCount.toLocaleString('en-US')} shapes` : '—';
  $('sumLayout').title = app.layout || '';
  const t = $('sumTech');
  t.textContent = '';
  if (info) {
    const name = (info.technology && info.technology.name) || '—';
    const assumed = (info.technology && info.technology.assumed) || [];
    t.append(document.createTextNode(app.tech ? base(app.tech) : name));
    const chk = info.techCheck;
    const flagged = chk ? chk.errors + chk.warnings : assumed.length;
    if (!app.tech || flagged) {
      const w = document.createElement('span');
      w.className = 'warn';
      w.textContent = !app.tech ? ' · textbook defaults' : chk ? ` · ${chk.errors ? `${chk.errors} errors, ` : ''}${chk.warnings} warnings` : ` · ${assumed.length} assumed`;
      w.title = 'technology check (rcprobe tech check): see the notes under the top bar';
      t.appendChild(w);
    }
    t.title = app.tech || 'no technology file: textbook defaults';
  } else t.textContent = '—';
  $('sumDevices').textContent = info ? `${app.settings.deviceMode}${app.settings.mergeSubstrate ? ' · sub→gnd' : ''}` : '—';
  $('sumAccuracy').textContent = app.settings.accuracy;
}

const restsOn = () => fileBasis(app.session, { file: app.tech, how: 'Give a technology file with Open…' }, kit);

/** Notes about the technology: one line that says how many and names the first; the list opens on request. */
function renderHints(hints) {
  const box = $('hints');
  box.textContent = '';
  const rank = { error: 0, warn: 1 };
  const list = (hints || []).filter((h) => h.level in rank).sort((a, b) => rank[a.level] - rank[b.level]);
  box.hidden = !list.length;
  if (!list.length) return;
  const errors = list.filter((h) => h.level === 'error').length;
  const line = document.createElement('div');
  line.className = `hint${errors ? ' error' : ''}`;
  const count = document.createElement('b');
  count.textContent = [errors && `${errors} ${errors === 1 ? 'problem' : 'problems'}`, list.length - errors && `${list.length - errors} ${list.length - errors === 1 ? 'note' : 'notes'}`].filter(Boolean).join(', ');
  const first = document.createElement('span');
  first.className = 'hint-first';
  first.textContent = list[0].text;
  first.title = list[0].text;
  const all = document.createElement('div');
  all.className = 'hints-list tech-check';
  all.id = 'hintsList';
  all.hidden = true;
  hintLines(all, { ok: false, hints: list }, Infinity);
  const toggle = kit.button('Show', { quiet: true, onClick: () => {
    all.hidden = !all.hidden;
    toggle.firstChild.textContent = all.hidden ? 'Show' : 'Hide';
    toggle.setAttribute('aria-expanded', String(!all.hidden));
  } });
  toggle.classList.add('small');
  toggle.setAttribute('aria-expanded', 'false');
  toggle.setAttribute('aria-controls', all.id);
  line.append(count, first, toggle);
  box.append(line, all);
}

// ---------------------------------------------------------------- viewer link
function viewerState() {
  const v = app.config && app.config.viewer;
  if (v && v.available) return { ok: true, text: v.mode === 'home' ? `starts the viewer from ${v.home}` : `viewer at ${v.url}` };
  return { ok: false, text: (v && v.reason) || 'no viewer configured' };
}
function renderViewerButton() {
  const st = viewerState();
  const b = $('viewerBtn');
  setIcon(b, 'cube', 'Open in Layout 3D Viewer');
  b.disabled = !st.ok || !app.session;
  b.title = st.ok ? (app.session ? `Open this layout in Layout 3D Viewer, parasitics mode (${st.text})` : 'open a layout first') : st.text;
}
async function openInViewer(params) {
  const st = viewerState();
  if (!st.ok) { status({ text: st.text, kind: 'error' }); return null; }
  // open the tab inside the click (popup blockers), point it at the link when it is ready
  let win = null;
  try { win = window.open('', 'rcprobe-vl3d'); } catch (_) { win = null; }
  if (win && win.document && !win.location.href.startsWith('http')) {
    try { win.document.title = 'Opening Layout 3D Viewer…'; win.document.body.textContent = 'Importing the layout into Layout 3D Viewer…'; } catch (_) { /* cross-origin */ }
  }
  status({ text: 'preparing the layout in Layout 3D Viewer…', running: true });
  const row = tasks.start({ id: 'viewer', title: 'Importing into Layout 3D Viewer' });
  try {
    const body = Object.assign({ layout: app.layout, tech: app.tech, options: Object.assign({}, sessionOptions(app.settings, app.config && app.config.options), tableOptions(app.settings)) }, params);
    const res = await transport.json('/ui-api/viewer-link', body);
    app.lastViewerLink = res.url;
    row.done();
    if (win) win.location.href = res.url; else window.open(res.url, 'rcprobe-vl3d');
    status({ text: `opened in Layout 3D Viewer${params.net ? ` at ${params.net}` : ''}` });
    return res.url;
  } catch (error) {
    if (win) { try { win.close(); } catch (_) { /* ignore */ } }
    endTask(row, error);
    status({ text: errorText(error), kind: 'error' });
    return null;
  }
}

// ---------------------------------------------------------------- tables and detail
const rowActions = (kind) => [{
  icon: 'cube', title: 'Open in Layout 3D Viewer at this net',
  disabled: () => (viewerState().ok ? null : viewerState().text),
  run: (row) => openInViewer(target(row, kind)),
}];
const target = (row, kind) => (kind === 'couplings' ? { net: row.netA, other: row.netB, view: 'couplings' } : { net: row.net, view: 'nets' });

/** The table's background job in the status bar: what runs (with Cancel), or that it was stopped (with Continue). */
function jobStatus(state, kind) {
  $(kind === 'couplings' ? 'nCouplings' : 'nNets').textContent = state.total.toLocaleString('en-US');
  if (kind !== app.tab) return;
  const table = app.tables[kind];
  if (state.error) { app.run?.row?.fail(errorText(state.error)); if (app.run) app.run.row = null; status({ text: errorText(state.error), kind: 'error' }); return; }
  const running = state.pending > 0;
  status({ text: state.text, running,
    action: state.draft && !state.missing ? null : running ? { label: 'Cancel', run: () => table.cancel() } : state.cancelled ? { label: 'Continue', run: () => table.resume() } : null });
}

// ---------------------------------------------------------------- Quick | Full extraction
function showMode(mode) {
  app.mode = mode;
  app.modeForm.set({ mode });
  const open = Boolean(app.session);
  $('quick').hidden = !open || mode !== 'quick';
  $('full').hidden = !open || mode !== 'full';
  $('detail').hidden = !open || mode !== 'full';
  $('start').hidden = open;
  document.querySelector('.work').classList.toggle('is-quick', mode === 'quick' || !open);
  $('prompt').hidden = app.ran;
  if (open && mode === 'full' && app.ran) showTab(app.tab);
  if (open && (mode === 'quick' || !app.ran)) status({ text: `${app.session.nets} nets` });
}
/** The full extraction; its tables come from one job on the server. */
function runFull(net) {
  const cancel = async () => { if (run.jobId) await client.cancel(run.jobId).catch(() => {}); if (app.run === run) for (const table of Object.values(app.tables)) table.refresh(); };
  const run = { key: app.layout, jobId: null, cancel };
  run.row = tasks.start({ ...EXTRACTION, stages: INDEXED, kind: `full ${app.layout}`, cancel });
  run.row.update({ etaS: null });
  app.run = run;
  app.ran = true;
  showMode('full');
  if (net) ensureTable(app.tab).locate({ net }, { notify: true }).catch(() => {});
}
/** Values of an earlier layout or of other conventions are not shown on. */
function forgetFull() {
  for (const table of Object.values(app.tables)) table.destroy();
  app.tables = {};
  app.ran = false;
  app.detail.clear();
  $('nNets').textContent = '';
  $('nCouplings').textContent = '';
}

function createQuickPane() {
  const names = createNames();
  const note = Object.assign(document.createElement('p'), { className: 'quick-note' });
  note.setAttribute('role', 'status');
  const say = (text, error = false) => { note.textContent = text; note.classList.toggle('is-error', error); };
  let run = null;
  let shown = null;
  const load = async () => { if (names.version < 0) await names.load(client, app.session.sessionId); };
  const view = createQuickView(kit, {
    names, basis: restsOn, onWait: (text) => say(`Indexing… then ${text}`), onNone: (text) => say(`No net matches “${text}”.`, true), open: async () => { if (!app.session) return false; try { await load(); return true; } catch (error) { say(errorText(error), true); return false; } },
    onChoose: (net) => work(net), onCoupling: (row) => work(row.net), couplingHint: 'click to see that net', onExact: () => work(shown.net, 'full'),
    emptyText: 'Type its name. You get its resistance, its capacitance and the five strongest couplings, without extracting the other nets.',
  });
  async function work(net, tier = 'quick') {
    run?.abort();
    const mine = new AbortController();
    run = mine;
    const live = () => run === mine;
    const started = performance.now();
    const jobs = { c: {}, r: {} };
    const row = tasks.start({ id: 'quick', title: `R and C of ${names.short(net, 24)}`, kind: `quick ${tier} ${net}`, cancel: () => { mine.abort(); if (run === mine) { run = null; say('Stopped'); } } });
    const tell = (part, job) => { jobs[part] = job; row.update(together(Object.values(jobs))); };
    shown = null;
    say(`${names.shown(net)}…`);
    try {
      await load();
      const table = tableOptions(app.settings);
      const errors = {};
      const ask = async (part) => {
        const answer = await client.runJob('/quick', { sessionId: app.session.sessionId, net, parts: [part], tier, accuracy: table.accuracy, ...(table.classes ? { classes: table.classes } : {}) }, { signal: mine.signal, interval: 60, report: (job) => tell(part, job) });
        if (!live()) return;
        tell(part, { state: 'done' });
        names.learn([answer, ...(answer[part]?.couplings || [])]);
        shown = { ...shown, net: answer.net, tier: answer.tier, errors, [part]: answer[part], ...(part === 'r' ? { through: answer.through } : {}) };
        view.render(shown);
      };
      const failed = (await Promise.all(['c', 'r'].map((part) => ask(part).then(() => null, (error) => { errors[part] = error; return error; })))).find(Boolean);
      if (!live()) return;
      if (shown) view.render(shown); else view.render(null);
      if (failed) { endTask(row, failed); say(errorText(failed), true); return; }
      row.done();
      say(`Done in ${((performance.now() - started) / 1000).toFixed(1)} s`);
      syncUrl(shown.net);
      await whileDraft(() => shown, () => ask('c'), live, { follow: (jobId, onEnd) => follow(jobId, TABLES, { onEnd }) });
    } catch (error) { endTask(row, error); if (live()) say(errorText(error), true); }
  }
  $('quick').append(view.search, note, view.body);
  app.quick = { work, prepare: () => load().catch(() => {}), net: () => shown?.net ?? null, clear() { run?.abort(); run = null; shown = null; names.reset(); view.render(null); say(''); } };
}

function makeTable(kind) {
  return createParasiticsTable(kit, kind === 'couplings' ? $('paneCouplings') : $('paneNets'), {
    client, kind, storage: tableStore(kind), rowActions: rowActions(kind),
    sessionId: () => app.session?.sessionId,
    options: () => tableOptions(app.settings),
    onSelect: (row) => { app.detail.show(row, kind); syncUrl(kind === 'couplings' ? row.netA : row.net, kind); },
    onRowUpdate: (row) => app.detail.update(row, kind),
    onActivate: (row) => openInViewer(target(row, kind)),
    onStatus: (state) => jobStatus(state, kind),
    onJobs: (jobs) => { app.run.jobId = jobs.table || app.run.jobId; followTable(follow, jobs, app.run, () => { for (const table of Object.values(app.tables)) table.refresh(); }); },
  });
}

function ensureTable(kind) {
  if (!app.tables[kind]) app.tables[kind] = makeTable(kind);
  return app.tables[kind];
}

function showTab(kind) {
  app.tab = kind;
  for (const [k, tab, pane] of [['nets', 'tabNets', 'paneNets'], ['couplings', 'tabCouplings', 'paneCouplings']]) {
    $(tab).setAttribute('aria-selected', String(k === kind));
    $(tab).tabIndex = k === kind ? 0 : -1;
    $(pane).hidden = k !== kind;
  }
  if (app.session && app.ran) ensureTable(kind);
}

function syncUrl(net, kind) {
  try {
    const u = new URL(window.location.href);
    if (app.layout) u.searchParams.set('layout', app.layout);
    if (net) u.searchParams.set('net', net); else u.searchParams.delete('net');
    if (app.mode === 'full') u.searchParams.set('view', kind || app.tab); else u.searchParams.delete('view');
    if (app.ran) u.searchParams.set('run', '1'); else u.searchParams.delete('run');
    history.replaceState(null, '', u.toString());
  } catch (_) { /* ignore */ }
}

function createDetailPane() {
  app.detail = createDetail(kit, $('detail'), {
    basis: restsOn,
    client,
    getSessionId: () => app.session && app.session.sessionId,
    accuracy: () => app.settings.accuracy,
    describe: () => {
      const out = describe(app.settings);
      const c = app.session && app.session.techCheck;
      if (c) out.push(`technology check: ${c.errors} errors, ${c.warnings} warnings, ${c.info} notes (listed under the top bar)`);
      for (const h of ((app.session && app.session.hints) || []).filter((x) => x.level === 'error' || (x.level === 'warn' && x.fix)).slice(0, 4)) {
        out.push(`${h.text}${h.fix ? ` → ${h.fix}` : ''}`);
      }
      return out;
    },
    actions: (row, kind) => {
      const st = viewerState();
      const off = st.ok ? null : st.text;
      if (kind === 'couplings') {
        return [
          { label: 'Open pair in 3D', icon: 'cube', primary: true, disabled: off, run: () => openInViewer({ net: row.netA, other: row.netB, view: 'couplings' }) },
          { label: `Net ${row.netA}`, icon: 'target', run: () => { showTab('nets'); app.tables.nets.locate({ net: row.netA }, { notify: true }); } },
          { label: `Net ${row.netB}`, icon: 'target', run: () => { showTab('nets'); app.tables.nets.locate({ net: row.netB }, { notify: true }); } },
        ];
      }
      return [
        { label: 'Open in 3D', icon: 'cube', primary: true, disabled: off, title: 'Layout 3D Viewer, parasitics mode, at this net', run: () => openInViewer({ net: row.net, view: 'nets' }) },
        { label: 'Its couplings', icon: 'columns', run: () => { showTab('couplings'); ensureTable('couplings').setSearch(row.net); } },
      ];
    },
    onNeighbour: (n, row) => {
      showTab('couplings');
      const t = ensureTable('couplings');
      t.locate({ net: row.net, other: n.net }, { notify: true });
    },
  });
}

// ---------------------------------------------------------------- open a layout
async function openLayout(layout, tech, { net, view, run } = {}) {
  status({ text: `indexing ${base(layout)}…`, running: true });
  $('welcome').hidden = true;
  try {
    const body = { layout, options: sessionOptions(app.settings, app.config && app.config.options) };
    body.tech = tech || null;
    const info = await client.runJob('/ui-api/open', body, { lost: false, task: { id: 'session', title: `Indexing ${base(layout)}`, stages: INDEXING, kind: `session ${layout}` } });
    app.session = info;
    app.opened = body;
    app.layout = info.layoutPath;
    app.tech = info.techPath || null;
    renderSummary();
    renderHints(info.hints);
    renderViewerButton();
    forgetFull();
    app.quick.clear();
    showTab(view === 'couplings' ? 'couplings' : 'nets');
    showMode(view || run ? 'full' : app.mode);
    if (run) runFull(net); else {
      status({ text: `${info.reused ? 'session re-used' : `indexed in ${info.timing.indexSeconds} s`} · ${info.nets} nets` });
      if (net) app.quick.work(net); else app.quick.prepare();
    }
    syncUrl(net, app.tab);
    return info;
  } catch (error) {
    status({ text: errorText(error), kind: 'error' });
    if (!app.session) { $('welcome').hidden = false; showMode('quick'); }
    throw error;
  }
}

// ---------------------------------------------------------------- dialogs
function hintLines(box, res, limit = 8) {
  box.textContent = '';
  if (!res) return;
  if (res.ok && !res.hints.length) { const p = document.createElement('div'); p.className = 'ok'; p.textContent = 'technology looks complete'; box.appendChild(p); return; }
  for (const h of res.hints.slice(0, limit)) {
    const line = document.createElement('div');
    line.className = `hint ${h.level}`;
    const b = document.createElement('b');
    b.textContent = h.level === 'error' ? 'Problem' : 'Note';
    const s = document.createElement('span');
    s.textContent = h.text + (h.fix ? ` — ${h.fix}` : '');
    line.append(b, s);
    box.appendChild(line);
  }
  if (res.hints.length > limit) { const m = document.createElement('div'); m.textContent = `… ${res.hints.length - limit} more`; box.appendChild(m); }
}

async function showOpenDialog() {
  const dlg = $('openDlg');
  $('openLayout').value = app.layout || (app.config && app.config.layout) || '';
  $('openTech').value = app.tech || (app.config && app.config.tech) || '';
  $('techCheck').textContent = '';
  const ul = $('recentList');
  ul.textContent = '';
  try {
    const { recent } = await transport.json('/ui-api/recent');
    $('recentBox').hidden = !recent.length;
    for (const r of recent) {
      const li = document.createElement('li');
      const b = document.createElement('button');
      b.type = 'button';
      const strong = document.createElement('span');
      strong.textContent = `${r.cell || base(r.layout)}  ·  ${base(r.layout)}`;
      const small = document.createElement('small');
      small.textContent = `${r.layout}${r.tech ? `  ·  ${base(r.tech)}` : ''}${r.openedAt ? `  ·  ${r.openedAt.replace('T', ' ')}` : ''}`;
      b.append(strong, small);
      b.title = r.layout;
      b.addEventListener('click', () => { $('openLayout').value = r.layout; $('openTech').value = r.tech || ''; });
      li.appendChild(b);
      ul.appendChild(li);
    }
  } catch (_) { $('recentBox').hidden = true; }
  dlg.showModal();
  $('openLayout').focus();
}

function fillSettings(s) {
  $('sDeviceMode').value = s.deviceMode;
  $('sDevicePatterns').value = s.devicePatterns;
  $('sMergeSub').checked = s.mergeSubstrate;
  $('sVirtual').value = s.virtualConnect;
  $('sFill').value = s.floatingMetal;
  $('sConvention').value = s.convention;
  $('sGround').value = s.groundPatterns;
  $('sPower').value = s.powerPatterns;
  $('sAccuracy').value = s.accuracy;
  $('sAutoR').checked = s.autoR;
  $('sRMax').value = String(s.rMaxRects);
  $('sCache').value = s.cacheDir;
  $('sViewer').value = s.viewerUrl;
  $('sLayerMap').value = s['layerMap'] || '';
  const lockMap = { deviceMode: 'sDeviceMode', devicePatterns: 'sDevicePatterns', virtualConnect: 'sVirtual', floatingMetal: 'sFill', convention: 'sConvention', cacheDir: 'sCache', viewerUrl: 'sViewer', layerMap: 'sLayerMap' };
  for (const [k, id] of Object.entries(lockMap)) {
    const locked = app.locked.includes(k);
    $(id).disabled = locked;
    $(id).title = locked ? 'set on the rcprobe ui command line' : '';
  }
  const st = viewerState();
  $('sViewerState').textContent = st.ok ? `Now: ${st.text}.` : `Now: ${st.text}`;
}
function readSettings() {
  return sanitize({
    deviceMode: $('sDeviceMode').value, devicePatterns: $('sDevicePatterns').value, mergeSubstrate: $('sMergeSub').checked,
    virtualConnect: $('sVirtual').value, floatingMetal: $('sFill').value, convention: $('sConvention').value, groundPatterns: $('sGround').value, powerPatterns: $('sPower').value,
    accuracy: $('sAccuracy').value, autoR: $('sAutoR').checked, rMaxRects: $('sRMax').value, cacheDir: $('sCache').value.trim(),
    viewerUrl: $('sViewer').value.trim(), layerMap: $('sLayerMap').value.trim(),
  });
}
async function applySettings(next) {
  const before = app.settings;
  app.settings = next;
  const stored = Object.assign({}, next);
  for (const k of app.locked) stored[k] = storage.get('settings', DEFAULT_SETTINGS)[k] ?? DEFAULT_SETTINGS[k];
  storage.set('settings', stored);
  if (next.viewerUrl !== before.viewerUrl && !app.locked.includes('viewerUrl')) {
    const res = await transport.json('/ui-api/viewer-config', { url: next.viewerUrl });
    app.config.viewer = res.viewer;
  }
  renderViewerButton();
  renderSummary();
  const sessChanged = JSON.stringify(sessionOptions(before)) !== JSON.stringify(sessionOptions(next));
  const tabChanged = JSON.stringify(tableOptions(before)) !== JSON.stringify(tableOptions(next));
  const net = app.quick.net();
  if (app.layout && sessChanged) await openLayout(app.layout, app.tech, { net });
  else if (tabChanged && app.session) { forgetFull(); showMode(app.mode); if (net) app.quick.work(net); }
}

function wire() {
  app.modeForm = kit.form($('mode'), { fields: [{ id: 'mode', type: 'segmented', label: 'Mode', value: 'quick', options: [['quick', 'Quick', 'One net in a few seconds'], ['full', 'Full extraction', 'R and C of every net']] }],
    onChange: ({ mode }) => { showMode(mode); syncUrl(mode === 'quick' ? app.quick.net() : null); } });
  kit.empty($('prompt'), { icon: 'columns', title: 'Full extraction', text: 'R and C of every net, with all couplings between them. A small block takes seconds, one with a thousand nets a few minutes.',
    actions: [{ label: 'Run full extraction', primary: true, onClick: () => runFull(app.quick.net()) }] });
  setIcon($('openBtn'), 'folder', 'Open…');
  setIcon($('settingsBtn'), 'settings', 'Settings');
  setIcon($('envBtn'), 'pulse', 'Environment');
  $('envBtn').addEventListener('click', showEnvironment);
  wireTechTools();
  const themeIcon = () => {
    const light = document.documentElement.dataset.theme === 'light';
    document.body.classList.toggle('light-theme', light);          // the kit's own name for it
    setIcon($('themeBtn'), light ? 'moon' : 'sun');
  };
  themeIcon();
  $('themeBtn').addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('rcprobe.ui.theme', next); } catch (_) { /* ignore */ }
    themeIcon();
  });
  $('openBtn').addEventListener('click', showOpenDialog);
  $('welcomeOpen').addEventListener('click', showOpenDialog);
  $('openCancel').addEventListener('click', () => $('openDlg').close());
  $('checkTech').addEventListener('click', async () => {
    $('techCheck').textContent = 'checking…';
    try { hintLines($('techCheck'), await transport.json('/ui-api/tech-check', { tech: $('openTech').value.trim() || null, layout: $('openLayout').value.trim() || null })); }
    catch (e) { $('techCheck').textContent = e.message; }
  });
  $('openForm').addEventListener('submit', (ev) => {
    ev.preventDefault();
    const layout = $('openLayout').value.trim();
    if (!layout) return;
    $('openDlg').close();
    openLayout(layout, $('openTech').value.trim() || null).catch(() => {});
  });
  $('viewerBtn').addEventListener('click', () => {
    if (app.mode === 'quick') { openInViewer({ quick: true, ...(app.quick.net() ? { net: app.quick.net() } : {}) }); return; }
    const row = app.tables[app.tab] && app.tables[app.tab].selectedRow();
    const net = row ? (app.tab === 'couplings' ? row.netA : row.net) : null;
    openInViewer(Object.assign({ view: app.tab }, net ? { net } : {}, row && app.tab === 'couplings' ? { other: row.netB } : {}));
  });
  $('settingsBtn').addEventListener('click', () => { fillSettings(app.settings); $('settingsDlg').showModal(); });
  $('setCancel').addEventListener('click', () => $('settingsDlg').close());
  $('setReset').addEventListener('click', () => fillSettings(withCli(Object.assign({}, DEFAULT_SETTINGS), app.config).settings));
  $('settingsForm').addEventListener('submit', (ev) => { ev.preventDefault(); $('settingsDlg').close(); applySettings(readSettings()).catch((e) => status({ text: e.message, kind: 'error' })); });
  $('setExport').addEventListener('click', () => {
    const blob = new Blob([exportSettings(readSettings())], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'rcprobe-settings.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
  });
  $('setImport').addEventListener('change', async (ev) => {
    const f = ev.target.files && ev.target.files[0];
    if (!f) return;
    try { fillSettings(withCli(importSettings(await f.text()), app.config).settings); }
    catch (e) { $('sViewerState').textContent = `Import failed: ${e.message}`; }
    ev.target.value = '';
  });
  for (const id of ['tabNets', 'tabCouplings']) {
    $(id).addEventListener('click', () => showTab(id === 'tabNets' ? 'nets' : 'couplings'));
    $(id).addEventListener('keydown', (ev) => {
      if (ev.key === 'ArrowRight' || ev.key === 'ArrowLeft') {
        const next = app.tab === 'nets' ? 'couplings' : 'nets';
        showTab(next);
        $(next === 'nets' ? 'tabNets' : 'tabCouplings').focus();
      }
    });
  }
}

// ---------------------------------------------------------------- environment and technology tools
async function showEnvironment() {
  const box = $('envBox');
  box.textContent = 'checking…';
  $('envDlg').showModal();
  try {
    const rep = await transport.json('/ui-api/doctor');
    box.textContent = '';
    const t = document.createElement('table');
    t.className = 'env-table';
    t.innerHTML = '<thead><tr><th>Check</th><th>Status</th><th>Found</th></tr></thead>';
    const tb = document.createElement('tbody');
    for (const it of rep.items) {
      const tr = document.createElement('tr');
      const cells = [it.check, it.status, it.found];
      cells.forEach((v, i) => { const td = document.createElement('td'); td.textContent = v; if (i === 1) td.className = `st-${v}`; tr.appendChild(td); });
      if (it.impact) { const td = document.createElement('td'); td.className = 'impact'; td.colSpan = 3; td.textContent = it.impact; const r2 = document.createElement('tr'); r2.append(td); tb.append(tr, r2); } else tb.appendChild(tr);
    }
    t.appendChild(tb);
    box.appendChild(t);
  } catch (e) { box.textContent = errorText(e); }
}

let mapRows = [];
async function suggestMap() {
  const box = $('mapBox');
  box.textContent = 'suggesting…';
  try {
    const res = await transport.json('/ui-api/suggest-map', { layout: app.layout, tech: app.tech, streamMap: $('mapStream').value.trim() || null });
    mapRows = res.rows;
    app.lastMapSuggestion = res;
    box.textContent = '';
    const t = document.createElement('table');
    t.innerHTML = '<thead><tr><th>Use</th><th>Layout layer</th><th>Technology layer</th><th>Role</th><th class="r">Confidence</th><th>Why</th></tr></thead>';
    const tb = document.createElement('tbody');
    for (const r of res.rows) {
      const tr = document.createElement('tr');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = (r.confidence || 0) >= 0.5;
      cb.dataset.layer = r.layout;
      cb.setAttribute('aria-label', `use the mapping of ${r.layout}`);
      const td0 = document.createElement('td');
      td0.appendChild(cb);
      const conf = document.createElement('span');
      conf.className = `conf${(r.confidence || 0) < 0.5 ? ' low' : ''}`;
      conf.textContent = `${Math.round(100 * (r.confidence || 0))}%`;
      const tdc = document.createElement('td');
      tdc.appendChild(conf);
      const why = document.createElement('td');
      why.innerHTML = '';
      why.appendChild(document.createTextNode((r.reasons || []).slice(0, 2).join('; ')));
      if (r.create) { const sm = document.createElement('small'); sm.textContent = ' (layer created with textbook values)'; why.appendChild(sm); }
      for (const v of [r.layout, r.tech || '—', r.role || '—']) { const td = document.createElement('td'); td.textContent = v; tr.appendChild(td); }
      tr.prepend(td0);
      tr.append(tdc, why);
      tb.appendChild(tr);
    }
    t.appendChild(tb);
    box.appendChild(t);
    if (res.unmapped && res.unmapped.length) { const p = document.createElement('p'); p.className = 'dlg-note'; p.textContent = `No suggestion for: ${res.unmapped.join(', ')}`; box.appendChild(p); }
  } catch (e) { box.textContent = errorText(e); }
}

function wireTechTools() {
  $('suggestBtn').addEventListener('click', () => {
    if (!app.layout || !app.tech) { $('sViewerState').textContent = 'Open a layout with a technology file first.'; return; }
    $('mapDlg').showModal();
    suggestMap();
  });
  $('mapRefresh').addEventListener('click', suggestMap);
  $('mapCancel').addEventListener('click', () => $('mapDlg').close());
  $('mapForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const sug = app.lastMapSuggestion;
    if (!sug) return;
    const keep = new Set([...$('mapBox').querySelectorAll('input[type=checkbox]')].filter((c) => c.checked).map((c) => c.dataset.layer));
    const map = {};
    for (const [k, v] of Object.entries(sug.map || {})) if (keep.has(k) || v.role === 'text') map[k] = v;
    for (const r of mapRows) if (keep.has(r.layout) && !map[r.layout] && r.tech) map[r.layout] = { tech: r.tech, role: r.role };
    try {
      const res = await transport.json('/ui-api/save-map', { map, name: `${base(app.layout).replace(/\.json(\.gz)?$/, '')}-layer-map` });
      $('mapDlg').close();
      $('sLayerMap').value = res.path;
      status({ text: `layer map saved (${res.layers} layers): ${res.path} — Apply the settings to use it` });
    } catch (e) { $('mapBox').prepend(Object.assign(document.createElement('p'), { className: 'dlg-note', textContent: e.message })); }
  });
  let converted = null;
  $('convertBtn').addEventListener('click', () => { $('convOut').textContent = ''; $('convUse').disabled = true; $('convDlg').showModal(); $('convFiles').focus(); });
  $('convCancel').addEventListener('click', () => $('convDlg').close());
  $('convRun').addEventListener('click', async () => {
    const out = $('convOut');
    out.textContent = 'converting…';
    try {
      const res = await transport.json('/ui-api/convert', { files: $('convFiles').value.split('\n'), format: $('convFormat').value,
        name: $('convName').value.trim() || null, layerMap: app.settings['layerMap'] || null });
      converted = res;
      out.textContent = '';
      const head = document.createElement('div');
      head.className = 'ok';
      head.textContent = `${res.path}: ${res.layers} layers, ${res.dielectrics} dielectric slabs, ${res.assumed.length} assumptions`;
      out.appendChild(head);
      for (const n of res.notes) { const d = document.createElement('div'); d.className = 'hint'; d.innerHTML = '<b>Note</b>'; d.appendChild(document.createTextNode(n)); out.appendChild(d); }
      const box = document.createElement('div');
      hintLines(box, res.check);
      out.appendChild(box);
      $('convUse').disabled = false;
    } catch (e) { out.textContent = errorText(e); $('convUse').disabled = true; }
  });
  $('convForm').addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (!converted) return;
    $('convDlg').close();
    $('settingsDlg').close();
    if (app.layout) openLayout(app.layout, converted.path).catch(() => {});
  });
}

async function boot() {
  createDetailPane();
  createQuickPane();
  wire();
  showMode('quick');
  try { app.config = await transport.json('/ui-api/config'); } catch (_) { app.config = { viewer: { available: false, reason: 'RCprobe server not reachable' }, options: {} }; }
  $('appVersion').textContent = app.config.version ? `RCprobe ${app.config.version}` : '';
  const merged = withCli(app.settings, app.config);
  app.settings = merged.settings;
  app.locked = merged.locked;
  if (app.settings.viewerUrl && !(app.config.viewer && app.config.viewer.available)) {
    try { app.config.viewer = (await transport.json('/ui-api/viewer-config', { url: app.settings.viewerUrl })).viewer; } catch (_) { /* keep */ }
  }
  renderSummary();
  renderViewerButton();
  const q = new URLSearchParams(window.location.search);
  const layout = q.get('layout') || app.config.layout;
  const tech = q.get('tech') || (layout === app.config.layout ? app.config.tech : null);
  const net = q.get('net') || (layout === app.config.layout ? app.config.net : null);
  if (layout) await openLayout(layout, tech, { net, view: q.get('view'), run: ['1', 'true'].includes(q.get('run')) }).catch(() => {});
  else { $('welcome').hidden = false; showMode('quick'); status({ text: 'no layout open' }); }
}

boot();
