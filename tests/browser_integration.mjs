// Browser integration test: RCprobe's own window (rcprobe ui) and its two modes inside a real Layout 3D Viewer, with
// the other plugins of this repository mounted beside it, in headless Chromium.
//
// 1. `rcprobe ui <layout> --vl3d-home $VL3D_ROOT` (the viewer is started by rcprobe as a child with
//    --plugins for every probe plugin of the installation, data and state in a scratch directory).
// 2. Window: table fills, search, grouping, detail (C split, neighbours, R between two end points),
//    couplings (sort by spacing), CSV export, settings dialog, "Open in Layout 3D Viewer" link.
// 3. Viewer (the link's tab): rc-parasitics active from the deep link at the net; row -> 3D colouring and
//    selection; 3D selection -> row; couplings row -> link overlay; an edited conductivity changes R and nothing else;
//    the layout file changes: tab, order, grouping and row come back; Off leaves nothing behind.
//    rc-coupling: neighbour table, links, labels, hiding; deep link ?mode=rc-coupling. Every mode on/off is
//    checked for leftover docks, panels, colour layers, overlay objects and canvas listeners.
// 4. One backend process and one index for all plugins of the page.
//
// Environment:
//   VL3D_ROOT        Layout 3D Viewer checkout (required; read-only)
//   PLAYWRIGHT_CORE  playwright-core package directory (required)
//   CHROMIUM_BIN     Chromium (default /usr/bin/chromium-browser)
//   VL3D_PYTHON      Python with numpy for rcprobe and the viewer's importer (default python3)
//   NODE             node for the viewer child (default: this node)
//   RCP_WORK         scratch directory (default: a temporary directory, removed)
//   RCP_SHOTS        screenshot directory (default: none)
//   RCP_REPORT       JSON report with step timings
//   RCP_LAYOUT, RCP_TECH, RCP_PROFILE, RCP_OPTIONS, RCP_NET, RCP_NET2
//                    optional: walk through another layout (timing run) instead of the demo
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { pluginDir } from './repos.mjs';

const here = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const vl3d = process.env.VL3D_ROOT;
assert(vl3d && existsSync(join(vl3d, 'tools/server.mjs')), 'set VL3D_ROOT to a Layout 3D Viewer checkout');
assert(process.env.PLAYWRIGHT_CORE, 'set PLAYWRIGHT_CORE to a playwright-core directory');
const { chromium } = await import(pathToFileURL(join(process.env.PLAYWRIGHT_CORE, 'index.mjs')).href);

const work = process.env.RCP_WORK || mkdtempSync(join(tmpdir(), 'rcprobe-browser-'));
const ownWork = !process.env.RCP_WORK;
const shots = process.env.RCP_SHOTS || '';
if (shots) mkdirSync(shots, { recursive: true });
const custom = Boolean(process.env.RCP_LAYOUT);
const layout = custom ? resolve(process.env.RCP_LAYOUT) : join(work, 'demo-layout.json');      // a copy: the test rewrites it
if (!custom) {
  // the example plus a net the backend has no wiring for: one shape on a layer the technology does not describe
  const demo = JSON.parse(readFileSync(join(here, 'examples/demo-layout.json'), 'utf8'));
  const box = { min: [30, 30], max: [34, 31] };
  demo.shapes.unshift({ layer: 'GUIDE', type: 'box', purpose: 'drawing', net: 'GHOST', hierPath: 'DEMO', ownerCell: 'DEMO', points: [[30, 30], [34, 30], [34, 31], [30, 31]], bbox: box });
  demo.shapeCount = demo.shapes.length;
  writeFileSync(layout, JSON.stringify(demo));
}
const tech = process.env.RCP_TECH ? resolve(process.env.RCP_TECH) : (custom ? '' : join(here, 'examples/generic.tech.json'));
const net = process.env.RCP_NET || 'OUT';
const net2 = process.env.RCP_NET2 || 'VSS';
const python = process.env.VL3D_PYTHON || 'python3';
const bigTimeout = custom ? 900000 : 120000;
for (const d of ['data', 'state', 'ui']) mkdirSync(join(work, d), { recursive: true });

const args = ['-m', 'rcprobe', 'ui', layout, '--port', '0', '--vl3d-home', vl3d, '--node', process.env.NODE || process.execPath,
  `--vl3d-arg=--data-dir`, `--vl3d-arg=${join(work, 'data')}`, `--vl3d-arg=--state-dir`, `--vl3d-arg=${join(work, 'state')}`,
  '--state-dir', join(work, 'ui'), '--net', net];
if (tech) args.push('--tech', tech);
if (process.env.RCP_PROFILE) args.push('--profile', resolve(process.env.RCP_PROFILE));
if (process.env.RCP_OPTIONS) args.push('--options', process.env.RCP_OPTIONS);
// a configuration of its own: technology edits are kept there, and those of the user (or of another run) must neither count nor be lost
const env = Object.assign({}, process.env, { VL3D_PYTHON: python, PYTHONDONTWRITEBYTECODE: '1', RCPROBE_CACHE_DIR: join(work, 'cache'),
  VL3D_CONFIG_DIR: join(work, 'config'), VL3D_CONFIG: join(work, 'config/none.json'), VL3D_PLUGINS: '', VL3D_EXTENSIONS: '' });
const child = spawn(python, args, { cwd: here, env, stdio: ['ignore', 'pipe', 'pipe'], detached: true });
let output = '';
child.stdout.on('data', (v) => { output += v; });
child.stderr.on('data', (v) => { output += v; });
const pause = (ms) => new Promise((done) => setTimeout(done, ms));
const report = { layout: custom ? 'custom' : 'demo', steps: [] };
let last = Date.now();
const step = (name, extra) => {
  const now = Date.now();
  report.steps.push(Object.assign({ name, seconds: (now - last) / 1000 }, extra || {}));
  console.log('ok  ', name, `${((now - last) / 1000).toFixed(2)}s`, extra ? JSON.stringify(extra) : '');
  last = now;
};
let browser;

async function shot(page, name, { viewer = false } = {}) {
  if (!shots) return;
  for (let i = 0; viewer && i < 2; i += 1) {                  // also past the end of a camera flight
    if (i) await page.waitForTimeout(1200);
    await page.waitForFunction(() => window.__VL3D_STATE?.idleRender, null, { timeout: bigTimeout });
  }
  await page.screenshot({ path: join(shots, name) });
}

async function viewerLeftovers(page) {
  return page.evaluate(() => ({
    docks: document.querySelectorAll('.vl3d-dock').length,
    panels: document.querySelectorAll('details[data-mode], .vl3d-dock[data-mode]').length,
    layer: window.VL3D.overlay.shapeLayer(),
    labels: document.querySelectorAll('.vl3d-ext-label').length,
    legend: document.querySelectorAll('.vl3d-ext-legend').length,
    viewportH: document.querySelector('#viewport').getBoundingClientRect().height,
    css: document.querySelectorAll('link[data-plugin="rcprobe"]').length,
  }));
}
async function canvasListeners(page, cdp) {
  const { result } = await cdp.send('Runtime.evaluate', { expression: 'document.querySelector("#scene")' });
  const { listeners } = await cdp.send('DOMDebugger.getEventListeners', { objectId: result.objectId });
  return listeners.map((l) => `${l.type}:${l.scriptId}:${l.lineNumber}`).sort();
}
async function overlayObjects(page) {
  return page.evaluate(() => {
    let root = window.VL3D.overlay.group('__count');
    const probe = root;
    while (root.parent && !root.parent.isScene) root = root.parent;
    let n = 0;
    root.traverse((o) => { if (o.isMesh || o.isInstancedMesh || o.isLine) n += 1; });
    window.VL3D.overlay.remove('__count');
    return n;
  });
}

/**
 * The rows of the task area for jobs that take their time. The example is worked out at once, so the resistance of one net is made a slow job
 * here: what it says goes through three steps and it ends with the real result, with an error, or when it is cancelled.
 */
async function taskRows(page, panel, start) {
  const said = { step: 0, end: 'done', cancelled: 0 };
  const states = [{ stage: 'mesh', done: 0, total: 0 }, { stage: 'solve', done: 0.2, total: 1, share: 0.5, etaS: 40 }];
  let real = null;
  const slow = /\/jobs\/slow$/;
  await page.route('**/quick', async (route) => {
    const body = route.request().postDataJSON();
    if (!body.parts?.includes('r')) { await route.continue(); return; }
    real = await (await route.fetch({ postData: JSON.stringify({ ...body, patience: 1 }) })).json();
    await route.fulfill({ status: 202, json: { jobId: 'slow', state: 'running', ...states[0] } });
  });
  await page.route(slow, async (route) => {
    if (route.request().method() === 'DELETE') { said.cancelled += 1; await route.fulfill({ json: { jobId: 'slow', state: 'cancelling' } }); return; }
    const now = said.step < 2 ? { state: 'running', ...states[said.step] } : said.end === 'done' ? { state: 'done', result: real } : { state: 'error', error: { code: 'RCP-E5000', message: 'the solver broke' } };
    await route.fulfill({ json: { jobId: 'slow', ...now } });
  });
  const row = page.locator('.vl3d-task[data-task="quick"][data-source="rcprobe"]');
  const text = (part) => row.locator(`.vl3d-task-${part}`).textContent();
  const begin = async (end) => { Object.assign(said, { step: 0, end }); await start(); await row.and(page.locator('[data-state="running"]')).waitFor(); };
  await begin('done');
  assert.match(await row.locator('.vl3d-task-title').textContent(), /^R and C of OUT/);
  await page.waitForFunction(() => /Resistance: mesh/.test(document.querySelector('.vl3d-task[data-task="quick"] .vl3d-task-step')?.textContent || ''));
  assert.deepEqual([await text('amount'), /left/.test(await text('time'))], ['', false], 'nothing is known yet, and nothing is claimed');
  said.step = 1;
  await page.waitForFunction(() => /Resistance: solving/.test(document.querySelector('.vl3d-task[data-task="quick"] .vl3d-task-step').textContent));
  assert.equal(await text('amount'), '50%');
  assert.ok(!/left/.test(await text('time')), 'the time left of a single net is not told');
  said.step = 2;
  await page.waitForFunction((k) => /^Done in/.test(document.querySelector(`${k} .rcp-status`).textContent) && document.querySelector('.vl3d-task[data-task="quick"]')?.dataset.state === 'done', panel);
  await row.waitFor({ state: 'detached' });
  await begin('done');
  await row.locator('.vl3d-task-close').click();
  await page.waitForFunction((k) => document.querySelector(`${k} .rcp-status`).textContent === 'Stopped', panel);
  await row.waitFor({ state: 'detached' });
  assert.equal(said.cancelled, 1, 'the backend was told');
  await begin('error');
  said.step = 2;
  await page.locator('.vl3d-task[data-task="quick"][data-state="failed"]').waitFor();
  await page.waitForTimeout(3500);
  assert.match(await text('step'), /the solver broke/);
  await row.locator('.vl3d-task-close').click();
  await row.waitFor({ state: 'detached' });
  await page.unroute('**/quick');
  await page.unroute(slow);
  await start();
}

try {
  let ready;
  for (let i = 0; i < 2400 && !ready; i += 1) {
    const line = output.split('\n').find((v) => v.startsWith('RCPROBE_UI_READY '));
    if (line) ready = JSON.parse(line.slice('RCPROBE_UI_READY '.length));
    else if (child.exitCode !== null) throw new Error(output);
    else await pause(25);
  }
  assert(ready, output);
  step('rcprobe ui started', { port: ready.port });
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_BIN || '/usr/bin/chromium-browser', headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: { width: 1600, height: 960 }, acceptDownloads: true, colorScheme: 'dark' });
  const errors = [];
  const watch = (p, tag) => {
    p.on('pageerror', (e) => errors.push(`${tag}: ${e.message}`));
    p.on('console', (m) => { if (m.type() === 'error' && !/favicon/.test(m.text() + (m.location()?.url || ''))) errors.push(`${tag}: ${m.text()} ${m.location()?.url || ""}`.trim()); });
  };

  // ================================================================ standalone window
  context.setDefaultTimeout(custom ? bigTimeout : 30000);      // real layouts render slowly in software
  const ui = await context.newPage();
  watch(ui, 'ui');
  await ui.goto(`${ready.url}?layout=${encodeURIComponent(layout)}`);
  await ui.waitForFunction(() => window.__RCPROBE_UI?.session?.sessionId || document.querySelector('.status-dot.error'), null, { timeout: bigTimeout });
  assert.ok(await ui.evaluate(() => window.__RCPROBE_UI.session), await ui.locator('#statusText').textContent());
  step('window: layout indexed', { nets: await ui.evaluate(() => window.__RCPROBE_UI.session.nets) });
  // Quick is what opens: the --net from the command line and nothing else
  const posted = [];
  ui.on('request', (r) => { if (r.method() === 'POST') posted.push(new URL(r.url()).pathname); });
  await ui.waitForFunction(() => /^Done in/.test(document.querySelector('.quick-note')?.textContent || '') && !/preparing tables|more is being computed/.test(document.querySelector('#quick').textContent), null, { timeout: bigTimeout });
  const one = await ui.evaluate(() => ({ net: document.querySelector('#quick .rcp-q-head strong').textContent, couplings: document.querySelectorAll('#quick .rcp-q-row[data-net]').length, full: document.querySelector('#full').hidden }));
  assert.ok(one.net === net && one.couplings >= 1 && one.full, JSON.stringify(one));
  assert.ok(!posted.includes('/table'), `no full extraction by itself: ${posted}`);
  const overlap = await ui.evaluate(() => { const [a, b] = ['#mode', '.top-actions'].map((q) => document.querySelector(q).getBoundingClientRect()); return a.right - b.left; });
  assert.ok(overlap <= 0, `the mode switch has room of its own: ${overlap}`);
  await shot(ui, 'ui-quick-dark.png');
  step('window: Quick, one net', one);
  await ui.locator('#mode button', { hasText: 'Full extraction' }).click();
  await ui.waitForSelector('#prompt:not([hidden])');
  await ui.waitForTimeout(300);
  assert.ok(!posted.includes('/table'), 'nor by looking at the tab');
  // a technology used for the first time: a complete table that is a draft, the final values a little later. The small example is solved at
  // once, so the complete answers of the first seconds are made what a new technology gives: job done, `draft` there, values a little off.
  let since = 0;
  let drafts = 0;
  await ui.route('**/table', async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    if (json.kind === 'nets' && json.jobState === 'done' && Date.now() - (since ||= Date.now()) < 4000) {
      drafts += 1;
      json.draft = { state: 'running', done: 1, total: 4, stage: 'tables' };
      for (const row of json.rows) if (row.cTotalFF != null) row.cTotalFF *= 1.5;
    }
    await route.fulfill({ response, json });
  });
  await ui.locator('#prompt button', { hasText: 'Run full extraction' }).click();
  await ui.waitForFunction(() => document.querySelector('#paneNets .rcp-draft') && document.querySelector('#statusText').textContent.startsWith('draft — refining…'), null, { timeout: bigTimeout });
  const total = (n) => ui.evaluate((q) => document.querySelector(`#paneNets .vl3d-kit-tr[data-key="${q}"]`)?.textContent, n);
  const rough = await total(net);
  await ui.waitForFunction(() => !document.querySelector('.rcp-draft') && /^all values computed/.test(document.querySelector('#statusText').textContent), null, { timeout: bigTimeout });
  assert.ok(drafts > 0 && rough && rough !== await total(net), 'the final values took the place of the draft');
  await ui.unroute('**/table');
  step('window: a draft goes on to the final values', { drafts });
  await ui.waitForFunction(() => document.querySelectorAll('#paneNets .vl3d-kit-tr[data-key]').length > 0, null, { timeout: bigTimeout });
  await ui.waitForFunction(() => !document.querySelector('#paneNets .vl3d-kit-dot.is-pending') && /^all values computed/.test(document.querySelector('#statusText').textContent), null, { timeout: bigTimeout });
  const nRows = await ui.locator('#paneNets .vl3d-kit-tr[data-key]').count();
  step('window: table filled', { rows: nRows, status: await ui.locator('#statusText').textContent() });
  assert.ok(nRows >= (custom ? 2 : 3));
  // the --net from the command line is selected
  await ui.waitForFunction((n) => document.querySelector('#paneNets .vl3d-kit-tr[aria-selected="true"]')?.dataset.key === n, net, { timeout: 30000 });
  await ui.waitForFunction(() => /C total/.test(document.querySelector('#detail')?.textContent || ''));
  await ui.waitForFunction(() => document.querySelectorAll('#detail .rcp-click tbody tr').length > 0, null, { timeout: bigTimeout });
  await ui.waitForFunction(() => !/by layer pair…/.test(document.querySelector('#detail').textContent), null, { timeout: bigTimeout });
  step('window: detail with neighbours', { neighbours: await ui.locator('#detail .rcp-click tbody tr').count() });
  await shot(ui, 'ui-nets-detail-dark.png');
  assert.ok(await ui.locator('.top').evaluate((bar) => bar.getBoundingClientRect().height < 70), 'the top bar is one line');
  assert.ok(await ui.locator('#hints').evaluate((box) => box.hidden || box.getBoundingClientRect().height < 40), 'technology notes take one line');
  // R between two end points on demand
  const nOpts = await ui.locator('#detail .rcp-d-rpick select').first().locator('option').count();
  if (nOpts >= 2) {
    await ui.locator('#detail .rcp-d-rpick button', { hasText: 'Compute R' }).click();
    await ui.waitForFunction(() => /Ω/.test(document.querySelector('#detail .rcp-d-rout')?.textContent || '') || /RCP-E/.test(document.querySelector('#detail .rcp-d-rout')?.textContent || ''), null, { timeout: bigTimeout });
    step('window: R between end points', { text: (await ui.locator('#detail .rcp-d-rout').textContent()).slice(0, 80) });
  }
  // search (server-side) and grouping
  await ui.locator('#paneNets .vl3d-kit-find input').fill(net.slice(0, 2));
  await ui.waitForFunction((p) => [...document.querySelectorAll('#paneNets .vl3d-kit-tr[data-key]')].every((r) => r.dataset.key.toUpperCase().includes(p.toUpperCase())), net.slice(0, 2));
  step('window: search', { rows: await ui.locator('#paneNets .vl3d-kit-tr[data-key]').count() });
  await ui.locator('#paneNets .vl3d-kit-find input').fill('');
  await ui.waitForFunction((n) => document.querySelectorAll('#paneNets .vl3d-kit-tr[data-key]').length >= n, Math.min(nRows, 3));
  await ui.locator('#paneNets .vl3d-kit-inline select').selectOption('netClass');
  await ui.waitForFunction(() => document.querySelectorAll('#paneNets .vl3d-kit-tr.is-group').length > 0);
  const groups = await ui.locator('#paneNets .vl3d-kit-tr.is-group .vl3d-kit-group-name').allTextContents();
  step('window: grouped by net class', { groups });
  assert.ok(groups.length >= 1);
  assert.ok(await ui.locator('#paneNets .vl3d-kit-tr.is-group .vl3d-kit-num').count() >= 1, 'group rows carry sums');
  await shot(ui, 'ui-nets-grouped-dark.png');
  // collapse with the keyboard
  await ui.locator('#paneNets .vl3d-kit-tr.is-group').first().click();
  await ui.waitForFunction(() => document.querySelector('#paneNets .vl3d-kit-tr.is-group')?.getAttribute('aria-expanded') === 'false');
  await ui.locator('#paneNets .vl3d-kit-body').focus();
  await ui.keyboard.press('ArrowRight');
  await ui.waitForFunction(() => document.querySelector('#paneNets .vl3d-kit-tr.is-group')?.getAttribute('aria-expanded') === 'true');
  await ui.keyboard.press('ArrowDown');
  await ui.waitForFunction(() => document.querySelector('#paneNets .vl3d-kit-tr.is-cursor[data-key]'));
  step('window: keyboard collapse / expand / move');
  await ui.locator('#paneNets .vl3d-kit-inline select').selectOption('');
  // export CSV through /export
  const [download] = await Promise.all([ui.waitForEvent('download', { timeout: bigTimeout }), (async () => {
    await ui.locator('#paneNets .vl3d-kit-btn[aria-label="Export"]').click();
    await ui.locator('.vl3d-kit-popover .vl3d-kit-btn', { hasText: 'CSV' }).click();
  })()]);
  const csvPath = join(work, 'nets.csv');
  await download.saveAs(csvPath);
  const csv = readFileSync(csvPath, 'utf8');
  assert.match(csv.split('\n')[0], /^net,netClass,group,shapeCount,layerSet,cTotalFF/);
  step('window: CSV export', { lines: csv.trim().split('\n').length });
  // couplings tab, sort by spacing
  await ui.locator('#tabCouplings').click();
  await ui.waitForFunction(() => document.querySelectorAll('#paneCouplings .vl3d-kit-tr[data-key]').length > 0, null, { timeout: bigTimeout });
  await Promise.all([ui.waitForResponse((r) => /\/table$/.test(new URL(r.url()).pathname) && r.request().postDataJSON()?.sort?.key === 'minSpacingUm'),
    ui.locator('#paneCouplings .vl3d-kit-th button[data-key="minSpacingUm"]').click()]);
  await ui.waitForFunction(() => document.querySelector('#paneCouplings .vl3d-kit-th button[data-key="minSpacingUm"]')?.parentElement.getAttribute('aria-sort') === 'descending');
  await ui.locator('#paneCouplings .vl3d-kit-tr[data-key]').first().click();
  await ui.waitForFunction(() => /between the two nets/.test(document.querySelector('#detail')?.textContent || ''));
  // the main value of every pair, as the table shows it (compared with the other places below)
  const flat = (t) => String(t || '').replace(/\s+/g, '');
  const pairText = {};
  for (const [key, t] of await ui.evaluate(() => [...document.querySelectorAll('#paneCouplings .vl3d-kit-tr[data-key]')]
    .map((r) => [r.dataset.key, r.children[2].textContent]))) pairText[key.split('\u0000').sort().join(' ')] = flat(t);
  const pairKey = (a, b) => [a, b].sort().join(' ');
  step('window: couplings + pair detail', { rows: await ui.locator('#paneCouplings .vl3d-kit-tr[data-key]').count() });
  await shot(ui, 'ui-couplings-dark.png');
  // settings dialog, light theme
  await ui.locator('#themeBtn').click();
  await ui.locator('#settingsBtn').click();
  await ui.waitForSelector('#settingsDlg[open]');
  await shot(ui, 'ui-settings-light.png');
  await ui.locator('#setCancel').click();
  await ui.locator('#tabNets').click();
  // Coupling neighbours of the detail area: same numbers as the Couplings table, and they say what they are
  await ui.locator(`#paneNets .vl3d-kit-tr[data-key="${net}"]`).click();
  await ui.waitForFunction(() => document.querySelectorAll('#detail .rcp-click tbody tr').length > 0, null, { timeout: bigTimeout });
  const detailRows = await ui.evaluate(() => [...document.querySelectorAll('#detail .rcp-click tbody tr')].map((r) => [...r.children].slice(0, 2).map((c) => c.textContent)));
  let compared = 0;
  for (const [n, c] of detailRows) if (n !== 'substrate' && pairText[pairKey(net, n)]) { assert.equal(flat(c), pairText[pairKey(net, n)], `detail: ${net} / ${n}`); compared += 1; }
  assert.ok(compared >= 1, 'at least one pair compared');
  assert.match(await ui.locator('#appVersion').textContent(), /^RCprobe \d+\.\d+\.\d+$/);
  const bar = await ui.evaluate(() => { const r = document.querySelector('.status').getBoundingClientRect(); return [r.top, r.bottom, innerHeight]; });
  assert.ok(bar[0] > bar[2] / 2 && bar[1] <= bar[2] + 0.5, `status bar inside the window: ${bar}`);
  step('window: detail neighbours = Couplings table', { compared });
  await ui.locator('#paneNets .vl3d-kit-inline select').selectOption('module');
  await ui.waitForFunction(() => document.querySelectorAll('#paneNets .vl3d-kit-tr.is-group').length > 0);
  await ui.waitForFunction(() => !/by layer pair…/.test(document.querySelector('#detail').textContent), null, { timeout: bigTimeout });
  await shot(ui, 'ui-nets-module-light.png');
  await ui.locator('#paneNets .vl3d-kit-inline select').selectOption('');
  await ui.locator('#themeBtn').click();

  // ================================================================ link to the viewer
  await ui.waitForFunction((n) => document.querySelector(`#paneNets .vl3d-kit-tr[data-key="${n}"] .vl3d-kit-actions button`), net);
  await ui.locator(`#paneNets .vl3d-kit-tr[data-key="${net}"]`).hover();          // the row's button shows up
  const [vpage] = await Promise.all([context.waitForEvent('page', { timeout: bigTimeout }),
    ui.locator(`#paneNets .vl3d-kit-tr[data-key="${net}"] .vl3d-kit-actions button`).click()]);
  watch(vpage, 'viewer');
  await ui.waitForFunction(() => window.__RCPROBE_UI.lastViewerLink, null, { timeout: bigTimeout });
  const link = new URL(await ui.evaluate(() => window.__RCPROBE_UI.lastViewerLink));
  assert.equal(link.searchParams.get('mode'), 'rc-parasitics');
  assert.equal(link.searchParams.get('rc-parasitics.net'), net);
  assert.ok(link.searchParams.get('library') && link.searchParams.get('cell'));
  assert.equal(link.searchParams.get('rc-parasitics.ui'), ready.url);
  step('window: viewer link', { url: link.pathname + link.search.slice(0, 120) + '…' });
  await vpage.waitForURL((u) => u.href === link.href, { timeout: bigTimeout });
  const tView = Date.now();
  await vpage.waitForFunction(() => window.__VL3D_STATE?.idleRender && window.VL3D?.modes?.active?.() === 'rc-parasitics', null, { timeout: bigTimeout });
  step('viewer: loaded with rc-parasitics active', { seconds: (Date.now() - tView) / 1000 });
  await vpage.waitForFunction((n) => document.querySelector('.vl3d-dock .vl3d-kit-tr[aria-selected="true"]')?.dataset.key === n, net, { timeout: bigTimeout });
  await vpage.waitForFunction(() => window.VL3D.overlay.shapeLayer()?.owner === 'rcprobe', null, { timeout: bigTimeout });
  const legend = await vpage.locator('.vl3d-ext-legend').textContent();
  assert.match(legend, /C contribution/);
  step('viewer: deep-linked net selected and coloured', { legend: legend.slice(0, 60) });
  const uiHref = await vpage.locator('.rcp-uilink').getAttribute('href');
  assert.ok(uiHref.startsWith(ready.url) && uiHref.includes(`net=${encodeURIComponent(net)}`), uiHref);
  step('viewer: link back to the window', { href: uiHref.slice(0, 90) });
  await shot(vpage, 'vl3d-parasitics-nets-dark.png', { viewer: true });

  const cdp = await vpage.context().newCDPSession(vpage);
  // Off, so the baseline has no mode listener
  await vpage.evaluate(() => window.VL3D.modes.deactivate());
  await vpage.waitForFunction(() => !document.querySelector('.vl3d-dock'));
  const base = await viewerLeftovers(vpage);
  const baseListeners = await canvasListeners(vpage, cdp);
  const baseObjects = await overlayObjects(vpage);
  assert.equal(base.docks, 0);
  assert.equal(base.layer, null);
  step('viewer: Off baseline', { viewportH: base.viewportH, listeners: baseListeners.length, overlayObjects: baseObjects });
  const checkClean = async (name) => {
    await vpage.evaluate(() => window.VL3D.modes.deactivate());
    await vpage.waitForFunction(() => !document.querySelector('.vl3d-dock') && !window.VL3D.modes.active());
    const now = await viewerLeftovers(vpage);
    assert.deepEqual({ docks: now.docks, panels: now.panels, layer: now.layer, labels: now.labels, legend: now.legend, css: now.css },
      { docks: 0, panels: 0, layer: null, labels: 0, legend: 0, css: 0 }, `${name} leaves nothing behind`);
    assert.equal(Math.round(now.viewportH), Math.round(base.viewportH), `${name}: viewport size restored`);
    assert.deepEqual(await canvasListeners(vpage, cdp), baseListeners, `${name}: canvas listeners unchanged`);
    assert.equal(await overlayObjects(vpage), baseObjects, `${name}: overlay objects released`);
    step(`viewer: ${name} off, nothing left`);
  };

  // ---- rc-parasitics: rows <-> 3D selection, couplings link
  let t0 = Date.now();
  await vpage.evaluate(() => window.VL3D.modes.activate('rc-parasitics'));
  await vpage.waitForFunction(() => document.querySelectorAll('.vl3d-dock .vl3d-kit-tr[data-key]').length > 0, null, { timeout: bigTimeout });
  step('viewer: rc-parasitics on (table shown)', { seconds: (Date.now() - t0) / 1000 });
  const dockH = await vpage.evaluate(() => document.querySelector('#viewport').getBoundingClientRect().height);
  assert.ok(dockH < base.viewportH, 'viewport shrinks for the dock');
  t0 = Date.now();
  await vpage.locator('.vl3d-dock .vl3d-kit-body').focus();
  await vpage.locator(`.vl3d-dock .vl3d-kit-tr[data-key="${net2}"]`).click();
  await vpage.waitForFunction((n) => {
    const sel = window.VL3D.selection.get();
    const nets = window.VL3D.layout.nets();
    const key = (nets.find((x) => x.name === n) || {}).key;
    return window.VL3D.overlay.shapeLayer()?.owner === 'rcprobe' && (!key || (sel.netKeys || []).includes(key));
  }, net2, { timeout: bigTimeout });
  step('viewer: table row -> 3D selection and colouring', { net: net2, seconds: (Date.now() - t0) / 1000 });
  t0 = Date.now();
  const key1 = await vpage.evaluate((n) => (window.VL3D.layout.nets().find((x) => x.name === n) || {}).key, net);
  if (key1) {
    await vpage.evaluate((k) => window.VL3D.selection.selectNet(k), key1);
    await vpage.waitForFunction((n) => document.querySelector('.vl3d-dock .vl3d-kit-tr[aria-selected="true"]')?.dataset.key === n, net, { timeout: bigTimeout });
    step('viewer: 3D selection -> table row', { net, seconds: (Date.now() - t0) / 1000 });
  }
  const pane = '.vl3d-dock .vl3d-kit-tabpanel:not([hidden])';
  if (!custom) {
    // another net picked in 3D: nothing of the former one stays, also when the backend does not know the new one
    const keyOf = (name) => vpage.evaluate((n) => window.VL3D.layout.nets().find((x) => x.name === n).key, name);
    const shown = () => vpage.evaluate(() => ({ layer: window.VL3D.overlay.shapeLayer(), row: document.querySelector('.vl3d-dock .vl3d-kit-tr[aria-selected="true"]')?.dataset.key ?? null,
      legend: document.querySelectorAll('.vl3d-ext-legend').length, detail: Boolean(document.querySelector('.rcp-d-net')) }));
    await vpage.evaluate((k) => window.VL3D.selection.selectNet(k), await keyOf('GHOST'));
    await vpage.waitForFunction(() => /^GHOST has no metal on a layer the technology describes/.test(document.querySelector('.rcp-status').textContent), null, { timeout: bigTimeout });
    assert.deepEqual(await shown(), { layer: null, row: null, legend: 0, detail: false });
    // a net the search box hides is shown all the same
    await vpage.locator(`${pane} .vl3d-kit-find input`).fill('VS');
    await vpage.waitForFunction((q) => document.querySelectorAll(`${q} .vl3d-kit-tr[data-key]`).length === 1, pane);
    await vpage.evaluate((k) => window.VL3D.selection.selectNet(k), await keyOf('OUT'));
    await vpage.waitForFunction(() => /^OUT: C total/.test(document.querySelector('.rcp-status').textContent), null, { timeout: bigTimeout });
    assert.equal((await shown()).row, 'OUT');
    assert.equal(await vpage.locator(`${pane} .vl3d-kit-find input`).inputValue(), '');
    step('viewer: another net picked, nothing of the former one left');
  }
  // R between two end points: colours and labels, then an edited conductivity in the Technology window
  await vpage.waitForFunction(() => document.querySelectorAll('.rcp-d-rpick select')[0]?.options.length >= 2, null, { timeout: bigTimeout });
  const computeR = async () => {
    await vpage.locator('.rcp-d-rpick button', { hasText: 'Compute R' }).click();
    await vpage.waitForFunction(() => /Ω/.test(document.querySelector('.rcp-d-rout .rcp-n')?.textContent || ''), null, { timeout: bigTimeout });
    return vpage.locator('.rcp-d-rout .rcp-n').textContent();
  };
  if (!custom) {
    const before = { r: await computeR(), c: await vpage.locator('.rcp-d-big').first().textContent() };
    assert.match(await vpage.locator('.vl3d-ext-legend').textContent(), /^R to pin/);
    await shot(vpage, 'vl3d-parasitics-resistance-dark.png', { viewer: true });
    const health = () => vpage.evaluate(async () => (await fetch('/api/services/probe-core/health')).json());
    const builds = (await health()).indexBuilds;
    await vpage.evaluate(() => window.VL3D.tech.set({ layers: Object.fromEntries(window.VL3D.tech.get().layers.filter((l) => l.role === 'metal').map((l) => [l.name, { conductivitySPerM: l.conductivitySPerM / 4 }])) }));
    await vpage.waitForFunction(() => /edited/.test(document.querySelector('.rcp-facts')?.textContent || ''), null, { timeout: bigTimeout });
    // the resistance on show follows by itself
    await vpage.waitForFunction((r) => { const n = document.querySelector('.rcp-d-rout .rcp-n')?.textContent; return n && n !== r; }, before.r, { timeout: bigTimeout });
    const after = { r: await computeR(), c: await vpage.locator('.rcp-d-big').first().textContent() };
    assert.notEqual(after.r, before.r, 'the edited conductivity changes R');
    assert.equal(after.c, before.c, 'and no capacitance');
    assert.equal((await health()).indexBuilds, builds, 'nothing is indexed again');
    await shot(vpage, 'vl3d-parasitics-technology-edited-dark.png', { viewer: true });
    await vpage.evaluate(() => window.VL3D.tech.reset());
    await vpage.waitForFunction(() => !/edited/.test(document.querySelector('.rcp-facts')?.textContent || ''));
    assert.equal(await computeR(), before.r);
    // asked just before the panel is drawn anew: the answer comes all the same, with the values of now
    for (const factor of [2, 1]) {
      await vpage.evaluate((k) => {
        const { tech } = window.VL3D;
        document.querySelector('.rcp-d-rpick button.is-primary').click();
        if (k === 1) tech.reset(); else tech.set({ layers: Object.fromEntries(tech.get().layers.filter((l) => l.role === 'metal').map((l) => [l.name, { conductivitySPerM: l.conductivitySPerM / k }])) });
      }, factor);
      await vpage.waitForFunction(([r, equal]) => { const n = document.querySelector('.rcp-d-rout .rcp-n')?.textContent; return n && (n === r) === equal; }, [before.r, factor === 1], { timeout: 30000 });
    }
    step('viewer: edited conductivity', { before: before.r, after: after.r });
  }
  await vpage.locator('.vl3d-dock .vl3d-kit-tab', { hasText: 'Couplings' }).click();
  await vpage.waitForFunction((q) => document.querySelectorAll(`${q} .vl3d-kit-tr[data-key]`).length > 0, pane, { timeout: bigTimeout });
  t0 = Date.now();
  await vpage.locator(`${pane} .vl3d-kit-tr[data-key]`).first().click();
  await vpage.waitForFunction(() => [...document.querySelectorAll('.vl3d-ext-label')].some((l) => /↔/.test(l.textContent)), null, { timeout: bigTimeout });
  step('viewer: coupling row -> two colours + strongest link', { seconds: (Date.now() - t0) / 1000, overlayObjects: await overlayObjects(vpage) });
  await shot(vpage, 'vl3d-parasitics-couplings-dark.png', { viewer: true });
  if (!custom) {
    // the layout file is written again, first unchanged, then with one shape moved: tab, order, grouping and row come back
    await vpage.locator(`${pane} .vl3d-kit-th button[data-key="netA"]`).click();
    await vpage.locator(`${pane} .vl3d-kit-inline select`).selectOption('netClass');
    await vpage.waitForFunction((q) => document.querySelectorAll(`${q} .vl3d-kit-tr.is-group`).length > 0, pane);
    const state = () => vpage.evaluate((q) => ({ tab: document.querySelector('.vl3d-dock .vl3d-kit-tab[aria-selected="true"]')?.firstChild.textContent,
      row: document.querySelector(`${q} .vl3d-kit-tr[aria-selected="true"]`)?.dataset.key, group: document.querySelector(`${q} .vl3d-kit-inline select`)?.value,
      sort: document.querySelector(`${q} .vl3d-kit-th button[data-key="netA"]`)?.parentElement.getAttribute('aria-sort'), layer: window.VL3D.overlay.shapeLayer()?.owner,
      link: [...document.querySelectorAll('.vl3d-ext-label')].some((l) => /↔/.test(l.textContent)), camera: window.VL3D.camera.get().position.map((v) => v.toFixed(2)).join() }), pane);
    await vpage.waitForFunction((q) => document.querySelector(`${q} .vl3d-kit-tr[aria-selected="true"]`) || document.querySelector(`${q} .vl3d-kit-tr[data-key]`), pane);
    await vpage.locator(`${pane} .vl3d-kit-tr[data-key]`).first().click();
    await vpage.waitForFunction(() => /^[^…]+ ↔ [^…]+:/.test(document.querySelector('.rcp-status')?.textContent || ''), null, { timeout: bigTimeout });
    await vpage.waitForTimeout(1200);                          // end of the flight
    const before = await state();
    const move = (shape) => ({ ...shape, points: shape.points.map(([x, y]) => [x, y + 0.5]), bbox: { min: [shape.bbox.min[0], shape.bbox.min[1] + 0.5], max: [shape.bbox.max[0], shape.bbox.max[1] + 0.5] } });
    const document0 = JSON.parse(readFileSync(layout, 'utf8'));
    const health = () => vpage.evaluate(async () => (await fetch('/api/services/probe-core/health')).json());
    for (const [what, change, more] of [['rewritten', (d) => d, 0], ['with one shape moved', (d) => ({ ...d, shapes: [...d.shapes.slice(0, -1), move(d.shapes.at(-1))] }), 1]]) {
      const builds = (await health()).indexBuilds;
      await vpage.evaluate(() => { window.__reloaded = 0; window.VL3D.on('layout:reloaded', () => { window.__reloaded += 1; }); });
      writeFileSync(layout, JSON.stringify(change(document0), null, more + 1));
      await vpage.waitForFunction(() => window.__reloaded > 0 && window.VL3D.modes.active() === 'rc-parasitics', null, { timeout: bigTimeout });
      await vpage.waitForFunction((want) => /^[^…]+ ↔ [^…]+:/.test(document.querySelector('.rcp-status')?.textContent || '')
        && document.querySelector('.vl3d-dock .vl3d-kit-tabpanel:not([hidden]) .vl3d-kit-tr[aria-selected="true"]')?.dataset.key === want, before.row, { timeout: bigTimeout });
      assert.deepEqual(await state(), before, what);
      assert.equal((await health()).indexBuilds, builds + more, what);
      step(`viewer: layout file ${what}, the view is back`, before);
    }
    const count = await vpage.evaluate(() => window.__reloaded);
    writeFileSync(layout, JSON.stringify(document0));
    await vpage.waitForFunction(([n, q]) => window.__reloaded > n && window.VL3D.modes.active() === 'rc-parasitics' && document.querySelector(`${q} .vl3d-kit-tr[data-key]`), [count, pane], { timeout: bigTimeout });
    await vpage.locator(`${pane} .vl3d-kit-inline select`).selectOption('');
  }
  await checkClean('rc-parasitics');

  // ---- rc-quick: one net by name and by a click, its way through the switch, a change of the layout
  if (!custom) {
    const q = 'details[data-mode="rc-quick"]';
    const calls = [];
    vpage.on('request', (r) => { const path = new URL(r.url()).pathname; if (/\/api\/ext\/rcprobe\//.test(path)) calls.push(`${r.method() === 'DELETE' ? 'DELETE ' : ''}${path.split('/').pop()}`); });
    // a name typed before the layout is indexed is looked up when it is
    await vpage.route('**/net-names', async (route) => { await pause(1500); await route.continue(); });
    await vpage.evaluate(() => { window.VL3D.selection.clear(); window.VL3D.modes.activate('rc-quick'); });
    await vpage.locator(`${q} input[role="combobox"]`).fill('OUT');
    await vpage.locator(`${q} input[role="combobox"]`).press('Enter');
    await vpage.waitForFunction((k) => /^Indexing… then OUT/.test(document.querySelector(`${k} .rcp-status`)?.textContent || ''), q);
    await vpage.waitForFunction((k) => /^Done in/.test(document.querySelector(`${k} .rcp-status`)?.textContent || '') && document.querySelector(`${k} .rcp-q-head strong`)?.textContent === 'OUT', q, { timeout: bigTimeout });
    await vpage.unroute('**/net-names');
    step('viewer: rc-quick, a name typed too early is not lost');
    await vpage.evaluate(() => window.VL3D.modes.deactivate());
    calls.length = 0;
    // the names are asked for on entering, before anybody searches: the backend gets ready meanwhile
    await Promise.all([vpage.waitForResponse((r) => /\/net-names$/.test(new URL(r.url()).pathname) && r.ok(), { timeout: bigTimeout }),
      vpage.evaluate(() => { window.VL3D.selection.clear(); return window.VL3D.modes.activate('rc-quick'); })]);
    await vpage.locator(`${q} input[role="combobox"]`).click();
    await vpage.locator(`${q} input[role="combobox"]`).fill('ou');
    await vpage.waitForFunction((k) => /OUT/.test(document.querySelector(`${k} .rcp-q-hit`)?.textContent || ''), q, { timeout: bigTimeout });
    t0 = Date.now();
    await vpage.keyboard.press('Enter');
    const done = () => vpage.waitForFunction((k) => /(Done|Updated) in/.test(document.querySelector(`${k} .rcp-status`)?.textContent || '') && !/preparing tables|more is being computed/.test(document.querySelector(k).textContent), q, { timeout: bigTimeout });
    await done();
    const read = () => vpage.evaluate((k) => ({ net: document.querySelector(`${k} .rcp-q-head strong`).textContent, big: [...document.querySelectorAll(`${k} .rcp-q-num`)].map((n) => n.textContent),
      couplings: [...document.querySelectorAll(`${k} .rcp-q-row[data-net]`)].map((n) => [n.dataset.net, n.querySelector('b').textContent.replace(/\s+/g, '')]), paths: document.querySelectorAll(`${k} .rcp-q-row.is-r`).length,
      labels: document.querySelectorAll('.vl3d-ext-label').length, layer: window.VL3D.overlay.shapeLayer()?.name, delta: document.querySelectorAll(`${k} .rcp-q-delta`).length }), q);
    const first = await read();
    assert.equal(first.net, 'OUT');
    assert.ok(first.couplings.length >= 1 && first.couplings.length <= 5 && first.paths >= 1, JSON.stringify(first));
    assert.ok(first.labels >= first.couplings.length && first.layer === 'rc-quick');
    for (const [other, c] of first.couplings) if (pairText[pairKey('OUT', other)]) assert.equal(c, pairText[pairKey('OUT', other)], `quick: OUT / ${other}`);
    assert.ok(!calls.includes('table'), `only this net is computed: ${calls}`);
    step('viewer: rc-quick, one net by name', { seconds: (Date.now() - t0) / 1000, ...first });
    await shot(vpage, 'vl3d-quick-dark.png', { viewer: true });
    await vpage.locator(`${q} .rcp-q-row.is-r`).first().click();
    await vpage.waitForFunction(() => /^R to/.test(document.querySelector('.vl3d-ext-legend')?.textContent || ''), null, { timeout: bigTimeout });
    await vpage.locator(`${q} .rcp-q-row.is-r`).first().click();
    await vpage.waitForFunction(() => /C per shape/.test(document.querySelector('.vl3d-ext-legend')?.textContent || ''));
    // the same net as the full extraction has it
    const [asked] = await Promise.all([vpage.waitForRequest((r) => /\/quick$/.test(new URL(r.url()).pathname) && r.postDataJSON()?.tier === 'full'),
      vpage.locator(`${q} .rcp-q-foot button`, { hasText: 'Recompute exactly' }).click()]);
    await vpage.waitForFunction((k) => /as in a full extraction/.test(document.querySelector(`${k} .rcp-q-foot`)?.textContent || ''), q, { timeout: bigTimeout });
    assert.equal(asked.postDataJSON().net, 'OUT');
    assert.deepEqual((await read()).big, first.big, 'for a small net both are the same numbers');
    step('viewer: rc-quick, recomputed exactly');
    await taskRows(vpage, q, async () => { await vpage.locator(`${q} input[role="combobox"]`).fill('OUT'); await vpage.locator(`${q} input[role="combobox"]`).press('Enter'); });
    await done();
    step('viewer: waits in the task area: stages, time left, end, Cancel, a failure that stays');
    // an edited thickness: R and C of the net follow, nothing is indexed again
    const indexed = (await (async () => vpage.evaluate(async () => (await fetch('/api/services/probe-core/health')).json()))()).indexBuilds;
    await vpage.evaluate(() => { document.querySelector('details[data-mode="rc-quick"] .rcp-status').textContent = ''; window.VL3D.tech.set({ layers: Object.fromEntries(window.VL3D.tech.get().layers.filter((l) => l.role === 'metal').map((l) => [l.name, { thicknessUm: 2 * l.thicknessUm }])) }); });
    await done();
    const thick = await read();
    assert.ok(thick.big[0] !== first.big[0] && thick.big[1] !== first.big[1], `thickness: ${JSON.stringify([first.big, thick.big])}`);
    assert.equal(await vpage.evaluate(async () => (await (await fetch('/api/services/probe-core/health')).json()).indexBuilds), indexed);
    await vpage.evaluate(() => { document.querySelector('details[data-mode="rc-quick"] .rcp-status').textContent = ''; window.VL3D.tech.reset(); });
    await done();
    assert.deepEqual((await read()).big, first.big);
    step('viewer: rc-quick with an edited thickness', { before: first.big, after: thick.big });
    // the layout changes: the same net again, and only that
    const original = readFileSync(layout, 'utf8');
    const edited = JSON.parse(original);
    const wire = edited.shapes.filter((s) => s.net === 'OUT' && s.bbox).at(-1);
    const [x, grown] = [wire.bbox.max[0], wire.bbox.max[0] + 3];
    wire.points = wire.points.map(([a, b]) => [a === x ? grown : a, b]);
    wire.bbox.max[0] = grown;
    calls.length = 0;
    t0 = Date.now();
    writeFileSync(layout, JSON.stringify(edited));
    await vpage.waitForFunction((k) => /^Updated in/.test(document.querySelector(`${k} .rcp-status`)?.textContent || '') && !/preparing tables|more is being computed/.test(document.querySelector(k).textContent), q, { timeout: bigTimeout });
    const second = await read();
    assert.equal(second.net, 'OUT');
    assert.ok(second.delta >= 1 && second.big[0] !== first.big[0], JSON.stringify(second));
    assert.ok(!calls.includes('table') && calls.filter((c) => c === 'quick').length >= 3,       // its metal, C, R
       `after the change: ${calls}`);
    assert.equal(calls.filter((c) => c === 'net-names').length, 1, 'and once for the session of the changed layout');
    step('viewer: rc-quick after a change of the layout', { seconds: (Date.now() - t0) / 1000, before: first.big, after: second.big });
    if (await vpage.evaluate(() => typeof window.VL3D.layout.changedSince === 'function')) {        // a change far away: the answer holds, nobody is asked
      const far = structuredClone(edited.shapes.find((s) => s.layer === wire.layer && s.bbox));
      const by = 200;
      Object.assign(far, { net: '', points: far.points.map(([a, b]) => [a + by, b]), bbox: { min: [far.bbox.min[0] + by, far.bbox.min[1]], max: [far.bbox.max[0] + by, far.bbox.max[1]] } });
      edited.shapes.unshift(far);
      if (edited.shapeCount != null) edited.shapeCount += 1;
      calls.length = 0;
      writeFileSync(layout, JSON.stringify(edited));
      await vpage.waitForFunction((k) => /^No change near this net/.test(document.querySelector(`${k} .rcp-status`)?.textContent || ''), q, { timeout: bigTimeout });
      assert.deepEqual([(await read()).big, calls.filter((c) => !/\.(js|css)$/.test(c))], [second.big, []]);
      step('viewer: rc-quick after a change far away, nothing asked');
      // that metal has no net name; a click on it shows it all the same
      await vpage.evaluate((bbox) => window.VL3D.camera.flyTo({ bbox }, { padding: 2, animate: false }), far.bbox);
      await vpage.waitForTimeout(300);
      await vpage.waitForFunction(() => window.__VL3D_STATE?.idleRender, null, { timeout: bigTimeout });
      const spot = await vpage.evaluate(({ layer, bbox: { min, max } }) => {
        const { zTopUm } = window.VL3D.stack.layers().find((l) => l.name === layer);
        const p = window.VL3D.stack.toWorld((min[0] + max[0]) / 2, (min[1] + max[1]) / 2, zTopUm).project(window.VL3D.camera.object());
        const r = document.getElementById('scene').getBoundingClientRect();
        return [r.left + (p.x + 1) / 2 * r.width, r.top + (1 - p.y) / 2 * r.height];
      }, far);
      await vpage.mouse.click(...spot);
      await vpage.waitForFunction((k) => /^unnamed \w+ in DEMO/.test(document.querySelector(`${k} .rcp-q-head strong`)?.textContent || '') && /^Done in/.test(document.querySelector(`${k} .rcp-status`).textContent), q, { timeout: bigTimeout });
      const nameless = await read();
      assert.ok(nameless.paths === 1 && /Ω/.test(nameless.big[1]), JSON.stringify(nameless));
      step('viewer: rc-quick, metal without a name', nameless);
    }
    // Full: the table of before, marked; nothing is extracted until the user says so
    calls.length = 0;
    await vpage.locator(`${q} .rcp-switch button`, { hasText: 'Full extraction' }).click();
    await vpage.waitForFunction(() => window.VL3D.modes.active() === 'rc-parasitics' && document.querySelector('.rcp-stale:not([hidden])') && document.querySelector('.vl3d-dock .vl3d-kit-tr[data-key]'), null, { timeout: bigTimeout });
    await shot(vpage, 'vl3d-full-outdated-dark.png', { viewer: true });
    await vpage.locator('.rcp-stale button', { hasText: 'Update' }).click();
    await vpage.waitForFunction(() => document.querySelector('.rcp-stale').hidden && /nets extracted in/.test(document.querySelector('details[data-mode="rc-parasitics"]').textContent), null, { timeout: bigTimeout });
    step('viewer: Full extraction, outdated table updated on request');
    // Options: names of the schematic out of a file; counted as sign-off extractors do
    const options = vpage.locator('details[data-mode="rc-parasitics"] .rcp-q-more');
    if (!(await options.evaluate((node) => node.open))) await options.locator('summary').first().click();
    const listed = join(dirname(layout), 'names.txt');
    writeFileSync(listed, 'OUT X1/OUTPUT\n');
    const called = options.getByLabel('Schematic names');
    await called.fill(listed);
    await called.press('Tab');
    await vpage.waitForFunction(() => /Schematic names\s*1 from names\.txt/.test(document.querySelector('details[data-mode="rc-parasitics"] .rcp-facts').textContent)
      && /X1\/OUTPUT/.test(document.querySelector('.vl3d-dock').textContent), null, { timeout: bigTimeout });
    await options.getByLabel('What counts').selectOption('signoff');
    await vpage.waitForFunction(() => /conventions/.test(document.querySelector('.rcp-stale:not([hidden])')?.textContent || ''), null, { timeout: bigTimeout });
    await shot(vpage, 'vl3d-full-options-dark.png', { viewer: true });
    await vpage.locator('.rcp-stale button', { hasText: 'Update' }).click();
    await vpage.waitForFunction(() => document.querySelector('.rcp-stale').hidden && /nets extracted in/.test(document.querySelector('details[data-mode="rc-parasitics"]').textContent)
      && /X1\/OUTPUT/.test(document.querySelector('.vl3d-dock').textContent), null, { timeout: bigTimeout });
    await options.getByLabel('What counts').selectOption('physical');
    await called.fill('');
    await called.press('Tab');
    await vpage.waitForFunction(() => !/X1\/OUTPUT/.test(document.querySelector('.vl3d-dock').textContent), null, { timeout: bigTimeout });
    step('viewer: Full extraction, names of the schematic and the sign-off convention');
    // no mode: a change of the file asks the backend nothing
    await vpage.evaluate(() => window.VL3D.modes.deactivate());
    await vpage.waitForFunction(() => window.__VL3D_STATE?.idleRender, null, { timeout: bigTimeout });
    // jobs of the mode are cancelled; what was extracted is followed to its end
    do { calls.length = 0; await pause(1200); } while (calls.length);
    await vpage.evaluate(() => { window.__reloaded = 0; window.VL3D.on('layout:reloaded', () => { window.__reloaded += 1; }); });
    writeFileSync(layout, original);
    await vpage.waitForFunction(() => window.__reloaded > 0, null, { timeout: bigTimeout });
    await vpage.waitForTimeout(500);
    assert.deepEqual(calls, [], 'no request while no mode is on');
    step('viewer: reload without a mode, no request');
    await vpage.evaluate(() => window.VL3D.modes.activate('rc-quick', { net: 'OUT' }));
    await done();
    await checkClean('rc-quick');
  }

  // ---- rc-coupling
  if (key1) await vpage.evaluate((k) => window.VL3D.selection.selectNet(k), key1);
  t0 = Date.now();
  // layouts named only by text labels have no viewer net of that name: hand the backend name to the mode
  await vpage.evaluate(({ m, k, n }) => window.VL3D.modes.activate(m, k ? {} : { net: n }), { m: 'rc-coupling', k: key1 || null, n: net });
  const nb = 'details[data-mode="rc-coupling"]';
  await vpage.waitForFunction((q) => document.querySelectorAll(`${q} .vl3d-kit-tr[data-key]`).length > 0 || /RCP-E/.test(document.querySelector(`${q} .rcp-status`)?.textContent || ''), nb, { timeout: bigTimeout });
  const nbRows = await vpage.locator(`${nb} .vl3d-kit-tr[data-key]`).count();
  step('viewer: rc-coupling neighbours', { rows: nbRows, seconds: (Date.now() - t0) / 1000 });
  assert.ok(nbRows >= 1);
  assert.ok(await vpage.locator('.vl3d-ext-label').count() >= 1, 'neighbour labels');
  await shot(vpage, 'vl3d-coupling-dark.png', { viewer: true });
  // rows as shown: name, C, share, colour
  const readNb = () => vpage.evaluate((q) => [...document.querySelectorAll(`${q} .vl3d-kit-tr[data-key]`)].map((r) => ({
    net: r.dataset.key, c: r.children[1].textContent, share: parseFloat(r.children[2].textContent), color: r.querySelector('input')?.dataset.color || null })), nb);
  const mechanism = (name) => vpage.locator(`${nb} select`).selectOption(name);
  const allRows = await readNb();
  const colorOf = new Map(allRows.map((r) => [r.net, r.color]));
  let same = 0;
  for (const r of allRows) {
    const want = pairText[pairKey(net, r.net)];
    if (r.net !== 'substrate' && want) { assert.equal(flat(r.c), want, `mode table: ${net} / ${r.net}`); same += 1; }
  }
  assert.ok(same >= 1, 'pairs compared with the Couplings table');
  for (const t of await vpage.locator('.vl3d-ext-label').allTextContents()) {
    const [n, c] = t.split(' · ');
    if (pairText[pairKey(net, n)]) assert.equal(flat(c), pairText[pairKey(net, n)], `3D label: ${t}`);
  }
  const listed = allRows.length;
  const shareSums = {};
  for (const m of ['all', 'area', 'fringe', 'lateral']) {
    await mechanism(m);
    const rows = await readNb();
    for (const r of rows) assert.equal(r.color, colorOf.get(r.net), `${m}: colour of ${r.net}`);
    shareSums[m] = Number(rows.reduce((s, r) => s + r.share, 0).toFixed(2));
    if (!custom && rows.length) assert.ok(Math.abs(shareSums[m] - 100) < 0.05 * rows.length + 0.01, `${m}: shares add up to ${shareSums[m]} %`);
    assert.match(await vpage.locator(`${nb} .rcp-share`).textContent(), m === 'all' ? /^Share: C ÷/ : new RegExp(`Share: ${m} C ÷`));
  }
  // sorting and top-N keep the colours, too
  await mechanism('all');
  await vpage.locator(`${nb} .vl3d-kit-th button[data-key="net"]`).click();
  for (const r of await readNb()) assert.equal(r.color, colorOf.get(r.net), `sorted: colour of ${r.net}`);
  const topInput = vpage.locator(`${nb} .vl3d-kit-number input`);
  for (const top of [Math.max(1, listed - 1), 32]) {
    await topInput.fill(String(top));
    await topInput.press('Enter');
    await vpage.waitForFunction(([q, n]) => { const k = document.querySelectorAll(`${q} .vl3d-kit-tr[data-key]`).length; return !document.querySelector(`${q} .rcp-status`).textContent && (n === 32 ? k > 0 : k === n); }, [nb, top], { timeout: bigTimeout });
    for (const r of await readNb()) if (colorOf.has(r.net)) assert.equal(r.color, colorOf.get(r.net), `top ${top}: colour of ${r.net}`);
  }
  // hiding a neighbour takes its link and label away and leaves the list as it is
  const labelsBefore = await vpage.locator('.vl3d-ext-label').count();
  await vpage.locator(`${nb} .vl3d-kit-tr[data-key] input`).first().uncheck();
  assert.equal(await vpage.locator('.vl3d-ext-label').count(), labelsBefore - 1);
  await vpage.locator(`${nb} .vl3d-kit-tr[data-key] input`).first().check();
  assert.equal(await vpage.locator('.vl3d-ext-label').count(), labelsBefore);
  step('viewer: rc-coupling values = Couplings table, shares, colours', { pairs: same, shareSums });
  await mechanism('lateral');
  await vpage.locator(`${nb} .vl3d-kit-tr[data-key]`).first().click();
  await shot(vpage, 'vl3d-coupling-lateral-dark.png', { viewer: true });
  await checkClean('rc-coupling');

  // ---- deep link straight into a mode
  const deep = new URL(link.href);
  deep.searchParams.delete('rc-parasitics.net');
  deep.searchParams.set('mode', 'rc-coupling');
  deep.searchParams.set('rc-coupling.net', net);
  deep.searchParams.set('theme', 'light');
  await vpage.goto(deep.href);
  await vpage.waitForFunction(() => window.VL3D?.modes?.active?.() === 'rc-coupling'
    && document.querySelector('details[data-mode="rc-coupling"] .vl3d-kit-tr[data-key]'), null, { timeout: bigTimeout });
  step('viewer: deep link ?mode=rc-coupling&rc-coupling.net=…');
  await shot(vpage, 'vl3d-coupling-light.png', { viewer: true });

  // ---- the other plugin on the same service: its mode opens the layout without a second process or index
  const iprobe = pluginDir('iprobe');
  const together = Boolean(iprobe) && await vpage.evaluate(async () => (await (await fetch('/api/extensions')).json()).extensions.some((entry) => entry.id === 'iprobe'));
  if (!together) step('viewer: Iprobe is not here, the steps with both plugins are left out');
  if (together) {
  const service = () => vpage.evaluate(async () => (await fetch('/api/services/probe-core/health')).json());
  const before = await service();
  assert.equal(before.packs.rcprobe.state, 'ready');
  const asked = vpage.waitForResponse((r) => /\/api\/ext\/iprobe\/(session|open)$/.test(new URL(r.url()).pathname), { timeout: 60000 }).catch(() => null);
  await vpage.evaluate((n) => window.VL3D.modes.activate('iprobe', { net: n }), net);
  const session = await asked;
  const now = await service();
  assert.equal(now.pid, before.pid);
  if (session) assert.equal(now.indexBuilds, before.indexBuilds, 'the layout is indexed once for all plugins');
  step('viewer: one backend process and one index for all plugins', { pid: now.pid === before.pid, sessions: now.sessions, indexBuilds: now.indexBuilds, iprobeAsked: Boolean(session) });
  }

  // ---- Iprobe loads a simulation: the nets it has matched have the schematic's names in RCprobe, and both names are found
  if (!custom && together) {
    const made = JSON.parse(execFileSync(python, [join(iprobe, 'tests/make_fixtures.py'), mkdtempSync(join(work, 'sim-'))], { encoding: 'utf8', env }));
    const pinned = join(dirname(made.map), 'data', 'PINNED.json');        // names its nets by pin figures only
    const cell = await vpage.evaluate(async (path) => {
      let op = await (await fetch('/api/streams/import', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }) })).json();
      while (op.operationId && !op.result && !op.error) { await new Promise((d) => { setTimeout(d, 200); }); op = await (await fetch(`/api/operations/${op.operationId}`)).json(); }
      const { entry } = op.result || op;
      if (!entry) throw new Error(JSON.stringify(op).slice(0, 400));
      return { library: entry.library, cell: entry.cell };
    }, pinned);
    await vpage.goto(`${new URL(link.href).origin}/public/?${new URLSearchParams({ ...cell, view: 'layout', mode: 'iprobe', 'iprobe.waveforms': made.waves })}`);
    await vpage.waitForFunction(() => { const s = window.VL3D?.extensions?.get('iprobe')?.session; return s?.origin.status === 'ready'; }, null, { timeout: bigTimeout });
    const q = 'details[data-mode="rc-quick"]';
    await vpage.evaluate(() => window.VL3D.modes.activate('rc-quick'));
    const search = vpage.locator(`${q} input[role="combobox"]`);
    const seen = {};
    for (const text of ['tail', 'MOUT_0/d']) {
      await search.click();
      await search.fill(text);
      await vpage.waitForFunction(([k, t]) => document.querySelector(`${k} input[role="combobox"]`).value === t && document.querySelector(`${k} .rcp-q-hit`), [q, text], { timeout: bigTimeout });
      seen[text] = await vpage.locator(`${q} .rcp-q-hit .rcp-q-name`).first().textContent();
    }
    assert.deepEqual(seen, { tail: 'tail', 'MOUT_0/d': 'tail' });
    await vpage.keyboard.press('Enter');
    await vpage.waitForFunction((k) => /^(Done|Updated) in/.test(document.querySelector(`${k} .rcp-status`)?.textContent || ''), q, { timeout: bigTimeout });
    const head = await vpage.locator(`${q} .rcp-q-head`).textContent();
    assert.match(head, /^tail.*in the layout: .*MOUT_0\/d$/);
    await shot(vpage, 'vl3d-quick-schematic-names.png', { viewer: true });
    step('viewer: names of the schematic after Iprobe loaded a simulation', { ...seen, head });
    // a net the viewer knows by its pin figure only, selected before the mode is entered
    await vpage.evaluate(() => window.VL3D.modes.deactivate());
    await vpage.evaluate(() => { const { VL3D } = window; VL3D.selection.selectNet(VL3D.layout.nets().find((n) => n.name === 'outn').key, { fly: false }); return VL3D.modes.activate('rc-quick'); });
    await vpage.waitForFunction((k) => /Done in|RCP-E/.test(document.querySelector(`${k} .rcp-status`)?.textContent || ''), q, { timeout: bigTimeout });
    assert.equal(await vpage.locator(`${q} .rcp-q-head strong`).textContent(), 'outn', await vpage.locator(`${q} .rcp-status`).textContent());
    step('viewer: rc-quick takes over the selection of the viewer');
  }

  // the simulated example names a layer profile no server has: the viewer answers 404 to that question, as documented
  assert.deepEqual(errors.filter((text) => !/404.*\/api\/profiles\/source\?id=fictional-/.test(text)), [], 'no console errors');
  if (!custom) {
    // without a technology file the heights are the drawing's: said beside the numbers, one click from where they are entered
    const plain = new URL(link.href);
    const rough = JSON.parse(readFileSync(layout, 'utf8'));
    for (const layer of rough.layers) layer.approximate = true;
    writeFileSync(layout, JSON.stringify(rough));
    for (const key of [...plain.searchParams.keys()]) if (key.startsWith('rc-') || key === 'mode') plain.searchParams.delete(key);
    plain.searchParams.set('mode', 'rc-quick');
    plain.searchParams.set('rc-quick.net', 'OUT');
    await vpage.goto(plain.href);
    const q = 'details[data-mode="rc-quick"]';
    await vpage.waitForFunction((k) => /^(Done|Updated) in/.test(document.querySelector(`${k} .rcp-status`)?.textContent || ''), q, { timeout: bigTimeout });
    const hint = vpage.locator(`${q} .rcp-q-big`).first().locator('.rcp-basis');
    await hint.getByText('placeholder heights').waitFor({ timeout: bigTimeout });       // read again meanwhile
    await shot(vpage, 'vl3d-quick-placeholder-dark.png', { viewer: true });
    await hint.click();
    await vpage.getByText('All metal thicknesses are placeholders').waitFor({ timeout: 15000 });
    await vpage.keyboard.press('Escape');                       // the Technology window is over the dock
    await vpage.getByText('All metal thicknesses are placeholders').waitFor({ state: 'hidden', timeout: 15000 });
    step('viewer: placeholder heights are named beside the numbers');
  }
  if (!custom) {
    // the backend ends in between: an extraction finds its way back without a word, one that is over says that it is gone
    const health = () => vpage.evaluate(async () => (await fetch('/api/services/probe-core/health')).json());
    const activate = (id) => vpage.evaluate((mode) => window.VL3D.modes.activate(mode), id);
    const running = () => vpage.locator('.vl3d-task[data-source="rcprobe"][data-state="running"]').count();
    const extracted = () => vpage.waitForFunction(() => document.querySelectorAll('.vl3d-dock .vl3d-kit-tr[data-key]').length >= 3 && !document.querySelector('.vl3d-dock .vl3d-kit-dot.is-pending')
      && /nets extracted in/.test(document.querySelector('details[data-mode="rc-parasitics"]')?.textContent || ''), null, { timeout: 60000 });
    const { pid } = await health();
    process.kill(pid, 'SIGKILL');
    await vpage.evaluate(() => window.VL3D.modes.deactivate());
    await activate('rc-parasitics');
    await vpage.locator('.rcp-prompt button', { hasText: 'Run full extraction' }).click();
    await extracted();
    assert.notEqual((await health()).pid, pid);
    await vpage.waitForTimeout(1500);
    assert.equal(await running(), 0, 'nothing goes on in the task area');
    process.kill((await health()).pid, 'SIGKILL');
    await vpage.locator('.vl3d-dock .vl3d-kit-tab', { hasText: 'Couplings' }).click();
    await vpage.waitForFunction(() => document.querySelector('.rcp-prompt') && /was started again/.test(document.querySelector('.rcp-status').textContent), null, { timeout: 60000 });
    await vpage.locator('.rcp-prompt button', { hasText: 'Run full extraction' }).click();
    await extracted();
    step('viewer: the backend was killed, extractions go on');
  }
  step('no console errors');
  report.ok = true;
} catch (error) {
  report.ok = false;
  report.error = String((error && error.stack) || error);
  console.error(error);
  for (const [i, page] of (browser ? browser.contexts().flatMap((context) => context.pages()) : []).entries()) {
    console.error(`page ${i}:`, await page.evaluate(() => ({ url: location.href.slice(0, 160), mode: window.VL3D?.modes?.active?.(), reloaded: window.__reloaded, status: document.querySelector('.rcp-status, #statusText')?.textContent,
      viewer: [document.querySelector('#reloadStatus')?.textContent, document.querySelector('#reloadStatus')?.title], dock: document.querySelector('.vl3d-dock')?.innerText.slice(0, 400), toast: [...document.querySelectorAll('.vl3d-toast, .toast')].map((t) => t.textContent) })).catch(String));
    if (shots) await page.screenshot({ path: join(shots, `failed-${i}.png`) }).catch(() => {});
  }
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (_) { child.kill('SIGTERM'); }
  await pause(800);
  if (process.env.RCP_REPORT) writeFileSync(process.env.RCP_REPORT, JSON.stringify(report, null, 1));
  if (ownWork) rmSync(work, { recursive: true, force: true });
}
