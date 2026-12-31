// Table at scale in headless Chromium: a synthetic many-net layout (tools/make_many_nets.py) in the
// window, timing first rows, scrolling through 10^4 rows, search, grouping and the DOM size.
//
//   PLAYWRIGHT_CORE=… VL3D_PYTHON=… RCP_SCALE_NETS=10000 node tests/browser_table_scale.mjs
// Environment: PLAYWRIGHT_CORE (required), CHROMIUM_BIN, VL3D_PYTHON (python with numpy), RCP_WORK, RCP_REPORT, RCP_SHOTS.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const { chromium } = await import(pathToFileURL(join(process.env.PLAYWRIGHT_CORE, 'index.mjs')).href);
const work = process.env.RCP_WORK || mkdtempSync(join(tmpdir(), 'rcprobe-scale-'));
const own = !process.env.RCP_WORK;
mkdirSync(work, { recursive: true });
const nets = Number(process.env.RCP_SCALE_NETS || 10000);
const python = process.env.VL3D_PYTHON || 'python3';
const layout = join(work, `bus-${nets}.json`);
execFileSync(python, [join(here, 'tools/make_many_nets.py'), layout, '--nets', String(nets)], { cwd: here });
const child = spawn(python, ['-m', 'rcprobe', 'ui', layout, '--tech', join(here, 'examples/generic.tech.json'), '--port', '0', '--state-dir', join(work, 'ui')],
  { cwd: here, env: Object.assign({}, process.env, { PYTHONDONTWRITEBYTECODE: '1' }), stdio: ['ignore', 'pipe', 'pipe'], detached: true });
let out = '';
child.stdout.on('data', (v) => { out += v; });
child.stderr.on('data', (v) => { out += v; });
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const report = { nets, steps: {} };
let browser;
try {
  let ready;
  for (let i = 0; i < 2400 && !ready; i += 1) {
    const line = out.split('\n').find((v) => v.startsWith('RCPROBE_UI_READY '));
    if (line) ready = JSON.parse(line.slice(17)); else if (child.exitCode !== null) throw new Error(out); else await pause(25);
  }
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_BIN || '/usr/bin/chromium-browser', headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] });
  const page = await browser.newPage({ viewport: { width: 1600, height: 960 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  let t0 = Date.now();
  await page.goto(`${ready.url}?layout=${encodeURIComponent(layout)}`);
  await page.waitForFunction(() => document.querySelectorAll('#paneNets .vl3d-kit-tr[data-key]').length > 0, null, { timeout: 300000 });
  report.steps.firstRowsS = (Date.now() - t0) / 1000;
  const total = await page.evaluate(() => Number(document.querySelector('#nNets').textContent.replace(/\D/g, '')));
  assert.equal(total, nets);
  // scroll through the whole table while the job runs: time per scroll step (render + page fetches)
  const scroll = await page.evaluate(async () => {
    const body = document.querySelector('#paneNets .vl3d-kit-body');
    const times = [];
    const steps = 40;
    for (let i = 1; i <= steps; i += 1) {
      const t = performance.now();
      body.scrollTop = (body.scrollHeight - body.clientHeight) * (i / steps);
      body.dispatchEvent(new Event('scroll'));
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      times.push(performance.now() - t);
    }
    times.sort((a, b) => a - b);
    return { medianMs: times[times.length >> 1], maxMs: times[times.length - 1], domRows: document.querySelectorAll('#paneNets .vl3d-kit-tr').length };
  });
  report.steps.scroll = scroll;
  assert.ok(scroll.domRows < 120, `virtual rows only (${scroll.domRows})`);
  await page.waitForFunction(() => document.querySelector('#paneNets .vl3d-kit-tr[data-key]'), null, { timeout: 60000 });
  t0 = Date.now();
  await page.locator('#paneNets .vl3d-kit-find input').fill('N99*');
  await page.waitForFunction(() => [...document.querySelectorAll('#paneNets .vl3d-kit-tr[data-key]')].length > 0
    && [...document.querySelectorAll('#paneNets .vl3d-kit-tr[data-key]')].every((r) => r.dataset.key.startsWith('N99')), null, { timeout: 60000 });
  report.steps.searchS = (Date.now() - t0) / 1000;
  await page.locator('#paneNets .vl3d-kit-find input').fill('');
  t0 = Date.now();
  await page.locator('#paneNets .vl3d-kit-inline select').selectOption('module');
  await page.waitForFunction(() => document.querySelectorAll('#paneNets .vl3d-kit-tr.is-group').length > 0, null, { timeout: 60000 });
  report.steps.groupS = (Date.now() - t0) / 1000;
  t0 = Date.now();
  await page.waitForFunction(() => /^all values computed/.test(document.querySelector('#statusText').textContent), null, { timeout: 900000 });
  report.steps.tableJobS = (Date.now() - t0) / 1000 + report.steps.groupS + report.steps.searchS;
  if (process.env.RCP_SHOTS) await page.screenshot({ path: join(process.env.RCP_SHOTS, `ui-scale-${nets}-grouped.png`) });
  assert.deepEqual(errors, []);
  report.ok = true;
  console.log(JSON.stringify(report));
} catch (error) {
  report.ok = false;
  report.error = String(error && error.stack || error);
  console.error(error);
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (_) { child.kill('SIGTERM'); }
  await pause(500);
  if (process.env.RCP_REPORT) writeFileSync(process.env.RCP_REPORT, JSON.stringify(report, null, 1));
  if (own) rmSync(work, { recursive: true, force: true });
}
