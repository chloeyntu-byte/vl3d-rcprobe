// RCprobe's modes against fake host data (no browser): registration, sessions, settings, the values of the Technology
// window, and the data -> display rules.
import assert from 'node:assert/strict';
import test from 'node:test';
import { backendError, createClient, viewerTransport } from '../web/table/client.js';

const plugin = await import('../web/plugin.js');
const common = await import('../web/modes/common.js');
const par = await import('../web/modes/parasitics.js');
const cou = await import('../web/modes/coupling.js');
const quick = await import('../web/modes/quick.js');
const quickView = await import('../web/table/quickview.js');
const draw = await import('../web/modes/draw.js');

function fakeApi(extra = {}) {
  const registered = [];
  const store = new Map();
  let data = { shapes: [] };
  const calls = { session: [] };
  const api = {
    modes: { register: (m) => { registered.push(m); return { remove() {} }; } },
    storage: { get: (k, d) => (store.has(k) ? store.get(k) : d), set: (k, v) => store.set(k, v) },
    layout: {
      info: () => ({ key: 'L/C/layout', cell: 'C', shapeCount: 3, bounds: { minX: 0, minY: 0, maxX: 10, maxY: 10 } }),
      nets: () => [{ key: 'n:OUT', name: 'OUT' }, { key: 'n:VSS', name: 'VSS' }],
      shapes: (q) => [{ index: 0, netKey: 'n:OUT', bbox: { min: [0, 0], max: [2, 1] } }, { index: 1, netKey: 'n:OUT', bbox: { min: [5, 5], max: [6, 9] } }]
        .filter((s) => (q.netKey ? s.netKey === q.netKey : true) && (q.indices ? q.indices.includes(s.index) : true)),
      sourcePath: async () => '/data/top.json',
      data: () => data,
    },
    stack: {
      layers: () => [
        { name: 'M1', semantic: 'metal', zBottomUm: 1, zTopUm: 1.2, electrical: { conductivitySPerM: 5.8e7 } },
        { name: 'V1', semantic: 'via', lowerLayer: 'M1', upperLayer: 'M2', zBottomUm: 1.2, zTopUm: 2, electrical: {} },
        { name: 'NW', semantic: 'well', zBottomUm: 0, zTopUm: 0.1, electrical: {} },
      ],
      dielectrics: () => [{ zBottomUm: 0, zTopUm: 10, epsilonR: 3.9 }],
      substrate: () => ({ zTopUm: 0 }), extras: () => null,
      profileSource: async () => ({ id: 'p', path: '/profiles/p.json' }),
    },
    ui: {},
    selection: { get: () => ({ netKeys: ['n:OUT'], tracedShapeIndices: [] }) },
    ...extra,
  };
  const client = { session: async (b) => { calls.session.push(b); return { sessionId: 's' + calls.session.length, nets: 2 }; } };
  return { api, registered, client, calls, reload: () => { data = { shapes: [] }; } };
}

test('three lazy modes, nothing imported at registration, capture and end reach the running mode only', () => {
  const { api, registered } = fakeApi();
  plugin.activate(api);
  assert.deepEqual(registered.map((m) => m.id), ['rc-quick', 'rc-parasitics', 'rc-coupling']);
  for (const m of registered) { assert.equal(m.capture(), undefined); m.deactivate(); }
});

test('settings: stored values and deep-link options (link wins, until the user changes something)', () => {
  const { api } = fakeApi();
  api.storage.set('settings', { deviceMode: 'conductor', accuracy: 'fine' });
  let s = common.modeSettings(api);
  assert.deepEqual([s.deviceMode, s.accuracy, s.mergeSubstrate], ['conductor', 'fine', false]);
  s = common.modeSettings(api, { opts: JSON.stringify({ deviceMode: 'ideal', devicePatterns: ['nch*'], mergeSubstrate: true, classes: { ground: ['G*'] } }), tech: '/t.json' });
  assert.deepEqual([s.deviceMode, s.devicePatterns, s.tech], ['ideal', 'nch*', '/t.json']);
  assert.deepEqual(common.tableOptionsFrom(s), { classes: { ground: ['G*'] }, accuracy: 'fine', mergeSubstrate: true });
  // later activations on the same layout keep the conventions the deep link brought
  assert.equal(common.modeSettings(api).tech, '/t.json');
  s = common.changeSettings(api, { deviceMode: 'exclude', devicePatterns: '', mergeSubstrate: false, accuracy: 'coarse' });
  assert.deepEqual([s.deviceMode, s.devicePatterns, s.tech], ['exclude', '', '/t.json']);
  assert.deepEqual(common.tableOptionsFrom(s), { classes: { ground: ['G*'] }, accuracy: 'coarse' });
  assert.equal(common.modeSettings(api).deviceMode, 'exclude');
  common.forgetLink();
  assert.equal(common.modeSettings(api).tech, '');
  assert.deepEqual(common.splitOptions({ deviceMode: 'ideal', layerMap: '/m.json', rMaxRects: 5, bogus: 1 }), { session: { deviceMode: 'ideal', layerMap: '/m.json' }, table: { rMaxRects: 5 } });
  assert.deepEqual(common.parseOpts('not json'), {});
});

test('one session request per layout, technology and conventions; a reload asks again', async () => {
  const { api, client, calls, reload } = fakeApi();
  const s = common.modeSettings(api);
  const a = await common.ensureSession(api, client, s);
  assert.equal(await common.ensureSession(api, client, s), a);
  // exactly this body: other probe plugins send the same one and get the same session
  assert.deepEqual(calls.session, [{ layoutPath: '/data/top.json', techPath: '/profiles/p.json', options: { deviceMode: 'ideal' } }]);
  assert.equal(a.techSource, 'layer profile');
  await common.ensureSession(api, client, { ...s, deviceMode: 'exclude' });
  assert.deepEqual(calls.session[1].options, { deviceMode: 'exclude' });
  reload();
  await common.ensureSession(api, client, s);
  assert.equal(calls.session.length, 3);
});

test('a session the service lost is opened again and the request repeated once', async () => {
  const asked = [];
  let alive = 'new';
  const transport = { json: async (path, body) => {
    asked.push([path, body.sessionId]);
    if (body.sessionId !== alive) throw Object.assign(new Error(`unknown session ${body.sessionId} (POST /session first)`), { code: 'RCP-E4004' });
    return { ok: path };
  } };
  const client = createClient(transport, { reopen: async (lost) => { assert.equal(lost, 'old'); return 'new'; } });
  assert.deepEqual(await client.table({ sessionId: 'old', kind: 'nets' }), { ok: '/table' });
  assert.deepEqual(asked, [['/table', 'old'], ['/table', 'new']]);
  alive = 'gone';
  await assert.rejects(client.table({ sessionId: 'old' }), /unknown session new/);
  assert.equal(asked.length, 4);
});

test('through the viewer: its prefix is taken off the backend\'s codes, so that a lost session is found', async () => {
  const lost = (code) => Object.assign(new Error('unknown session old (POST /session first)'), { code });
  const api = { backend: { json: async (path, body) => { if (body.sessionId === 'old') throw lost('VL3D-RCP-E4004'); return { ok: body.sessionId }; } } };
  assert.deepEqual(await createClient(viewerTransport(api), { reopen: async () => 'new' }).table({ sessionId: 'old' }), { ok: 'new' });
  await assert.rejects(createClient(viewerTransport(api)).table({ sessionId: 'old' }), { code: 'RCP-E4004' });
  assert.equal(backendError(lost('VL3D-E7006')).code, 'VL3D-E7006', 'the codes of the viewer stay');
});

test('focus: in front of other metal, switched without new shapes, gone without shapes', () => {
  const calls = [];
  const api = { layout: { info: () => ({ shapeCount: 10 }) }, storage: { get: (key, fallback) => fallback },
    overlay: { focus: (name, options) => { calls.push(options); return { update: (patch) => calls.push(patch), remove: () => calls.push(null) }; } } };
  const focus = common.createFocus(api, 'x', common.seesThrough(api));
  focus([1, 2]); focus.seeThrough(false); focus([3]); focus([]);
  assert.deepEqual(calls, [{ indices: [1, 2], xray: true }, { xray: false }, { indices: [3], xray: false }, null]);
  assert.deepEqual([common.seesThrough(api, { seeThrough: 'false' }), common.seesThrough(api, { seeThrough: true })], [false, true]);
});

test('Technology window: edited and assumed values travel with the requests, values of the profile do not', () => {
  const layer = (name, values, sources) => ({ name, material: null, conductivitySPerM: null, sheetResistanceOhmSq: null, resistancePerCutOhm: null, cutSizeUm: null, limits: { jAvgMaPerUm2: 10 }, ...values, sources });
  const table = { schema: 'vl3d.tech.v1', dielectrics: [{}], layers: [
    layer('M1', { conductivitySPerM: 4e7, sheetResistanceOhmSq: 0.1, material: 'Cu' }, { conductivitySPerM: 'profile', sheetResistanceOhmSq: 'derived', material: 'assumed', jAvgMaPerUm2: 'user' }),
    layer('M2', { conductivitySPerM: 3e7, sheetResistanceOhmSq: 0.2, material: 'Al' }, { conductivitySPerM: 'user', sheetResistanceOhmSq: 'derived', material: 'assumed' }),
    layer('V1', { resistancePerCutOhm: 2 }, { resistancePerCutOhm: 'default' }), layer('NW', {}, {})] };
  const got = common.electricalValues({ tech: { export: () => table } });
  assert.deepEqual(got, { schema: 'vl3d.tech.v1', layers: [
    { name: 'M2', conductivitySPerM: 3e7, sheetResistanceOhmSq: 0.2, material: 'Al', sources: { conductivitySPerM: 'user', sheetResistanceOhmSq: 'derived', material: 'assumed' } },
    { name: 'V1', resistancePerCutOhm: 2, sources: { resistancePerCutOhm: 'default' } }] });
  assert.deepEqual(common.editedLayers(got), ['M2']);
  assert.equal(common.electricalValues({ tech: { export: () => ({ layers: [table.layers[0]] }) } }), null);
  assert.equal(common.electricalValues({}), null);
});

test('Technology window: heights, dielectrics and the substrate go together; edits of what is connected make another technology', () => {
  const { api } = fakeApi();
  const layer = (name, role, sources = {}, more = {}) => ({ name, role, zBottomUm: 1, zTopUm: 2, thicknessUm: 1, limits: {}, ...more, sources });
  const table = { layers: [layer('M1', 'metal'), layer('M2', 'metal', { zBottomUm: 'derived' })], dielectrics: [{ epsilonR: 3 }], defaultEpsilonR: 4, backgroundEpsilonR: null, substrate: { grounded: true } };
  api.tech = { export: () => table };
  const got = common.electricalValues(api);
  assert.deepEqual(got.layers.map((row) => [row.name, row.zBottomUm]), [['M1', 1], ['M2', 1]]);
  assert.deepEqual([got.dielectrics, got.defaultEpsilonR, got.substrate, 'backgroundEpsilonR' in got], [table.dielectrics, 4, table.substrate, false]);
  assert.equal(common.editedStructure(api), null);
  Object.assign(table, { aliases: { L61: 'M1' }, layers: [layer('M1', 'metal'), layer('L61', 'metal', { sameAs: 'user' }, { sameAs: 'M1' }), layer('V1', 'via', { upperLayer: 'user' }, { lowerLayer: 'M1', upperLayer: 'M3' }), layer('OD', 'active'), layer('X', 'ignore', { role: 'user' })] });
  const tech = common.editedStructure(api);
  assert.deepEqual(tech.layers.map((row) => [row.name, row.kind]), [['M1', 'metal'], ['V1', 'via'], ['OD', 'diffusion']]);
  assert.deepEqual([tech.schema, tech.aliases.L61, tech.layers[1].upperLayer, tech.layers[0].conductivitySPerM, tech.defaultEpsilonR], ['rcprobe.tech.v1', 'M1', 'M3', 5.8e7, 4]);
});

test('where C and R rest on no real value: the most important gap is named, nothing without one', () => {
  const opened = [];
  const checks = (c, r) => ({ tech: { openPanel: (o) => opened.push(o), completeness: () => [{ plugin: 'EMprobe', results: [] }, { plugin: 'RCprobe', results: [{ result: 'R', checks: r }, { result: 'C', checks: c }] }] } });
  const lack = (what, ...layers) => ({ what, layers });
  assert.deepEqual(common.basis({}), { c: null, r: null });
  assert.deepEqual(common.basis(checks([lack('Thickness and height'), lack('Dielectric constants')], [lack('Sheet resistance'), lack('Resistance per cut')])), { c: null, r: null });
  const got = common.basis(checks([lack('Thickness and height', 'M1', 'M2'), lack('Dielectric constants', '')], [lack('Sheet resistance'), lack('Resistance per cut', 'V1')]));
  assert.deepEqual([got.c.text, got.c.kind, got.r.text, got.r.role], ['placeholder heights: M1, M2', 'warn', 'assumed via R: V1', 'via'], 'one or two layers are named in the hint itself');
  assert.equal(common.basis(checks([lack('Thickness and height', 'M1', 'M2', 'M3')], [])).c.text, 'placeholder heights');
  assert.match(got.c.title, /height is known for M1, M2: this value can be far off/);
  assert.equal(common.basis(checks([lack('Thickness and height'), lack('Dielectric constants', '')], [])).c.text, 'assumed dielectric');
});

test('nets are found by a second label on their metal, after those that are called so', () => {
  const rows = [{ net: 'INN', pins: ['INN', 'INP'] }, { net: 'INP_B', pins: [] }];
  assert.deepEqual(common.findNets(rows, 'inp').map((row) => row.net), ['INN', 'INP_B']);
  assert.deepEqual(common.findNets([...rows, { net: 'INP' }], 'INP').map((row) => row.net), ['INP', 'INN', 'INP_B']);
  assert.deepEqual(common.findNets(rows, 'IN').map((row) => row.net), ['INN', 'INP_B']);
});

test('several names of one net are said once, a few of them', () => {
  const { api } = fakeApi();
  const names = ['VDD', 'VDD', 'CTAP', 'S', 'B'];
  api.layout.nets = () => names.map((name, i) => ({ key: `k${i}`, name }));
  api.layout.shapes = () => [{ index: 1 }];
  const at = (count) => common.selectionTarget(api, { netKeys: names.slice(0, count).map((_, i) => `k${i}`) });
  assert.deepEqual([at(2).label, at(2).name, at(3).label, at(5).label], ['VDD', 'VDD', 'VDD, CTAP', 'VDD, CTAP and 2 more names']);
});

test('tech from the viewer stack keeps conductors and cuts with their electrical data', () => {
  const { api } = fakeApi();
  const t = common.techFromStack(api);
  assert.deepEqual(t.layers.map((l) => [l.name, l.kind]), [['M1', 'metal'], ['V1', 'via']]);
  assert.equal(t.layers[0].conductivitySPerM, 5.8e7);
  assert.equal(t.layers[1].upperLayer, 'M2');
  assert.equal(t.dielectrics.length, 1);
});

test('parasitics: C map, pair colours, strongest link, R map, sort parameter', () => {
  const s = par.scalarsFromC({ maps: { shapeIndices: [4, 5, 6], capFF: [1.5, 0, null] } }, 'OUT');
  assert.deepEqual([s.indices, s.values, s.options.legend.unit], [[4], [1.5], 'fF']);
  assert.equal(par.scalarsFromC({}, 'X'), null);
  const pc = par.pairColors([1, 2], [2, 3], ['#a', '#b']);
  assert.deepEqual(new Map(pc.indices.map((shape, i) => [shape, pc.colors[i]])), new Map([[2, '#a'], [3, '#b'], [1, '#a']]));
  const nb = { neighbours: [{ net: 'IN', fF: 2.9, minSpacingUm: 1, strongest: { a: { at: { x: 20, y: 4, zUm: 4.2 }, layer: 'M4' }, b: { at: { x: 20, y: 5, zUm: 2.35 }, layer: 'M3' } } },
    { net: 'substrate', fF: 1, strongest: { a: { at: { x: 0, y: 0, zUm: 1 } } } }] };
  assert.deepEqual(par.strongestLink(nb, 'IN'), { a: { x: 20, y: 4, zUm: 4.2 }, b: { x: 20, y: 5, zUm: 2.35 }, fF: 2.9, minSpacingUm: 1, layers: ['M4', 'M3'] });
  assert.equal(par.strongestLink(nb, 'substrate'), null);
  const r = par.scalarsFromR({ maps: { shapeIndices: [1, 2], potentialOhm: [0, 3.5] } }, 'pin G');
  assert.deepEqual([r.indices, r.values, r.options.legend.unit], [[2], [3.5], 'Ω']);
  assert.deepEqual([par.sortParam('-fF'), par.sortParam({ key: 'net', desc: false }), par.sortParam(undefined)], [{ key: 'fF', desc: true }, { key: 'net', desc: false }, null]);
});

test('selection target, net keys, bbox, pick terminal and the link back to the window', () => {
  const { api } = fakeApi();
  const t = common.selectionTarget(api);
  assert.equal(t.name, 'OUT');
  assert.deepEqual(t.indices, [0, 1]);
  assert.deepEqual(common.selectionTarget(api, { netKeys: ['n:OUT'], tracedShapeIndices: [7, 8] }).indices, [7, 8]);
  assert.equal(common.viewerNetKey(api, 'vss'), 'n:VSS');
  // names drawn inside cells: the backend writes them with their path below the top cell
  const inner = { layout: { info: () => ({ cell: 'TOP' }), nets: () => [{ key: 'a', name: 'D', scope: 'TOP/A/M1' }, { key: 'b', name: 'D', scope: 'TOP/B/M1' }, { key: 'c', name: 'D', scope: 'TOP' }] } };
  assert.deepEqual(['a', 'b', 'c', 'x'].map((key) => common.backendName(inner, key)), ['A/M1/D', 'B/M1/D', 'D', null]);
  assert.deepEqual(['B/M1/D', 'D', 'C/M1/D'].map((name) => common.viewerNetKey(inner, name)), ['b', 'c', null]);
  assert.deepEqual(common.bboxOf(api, [0, 1]), { min: [0, 0], max: [6, 9] });
  const p = common.pickTerminal({ shapeIndex: 3, layer: 'M1', point: { x: 1.23456, y: 2, zUm: 1.1 } });
  assert.deepEqual(p.spec, { point: [1.23456, 2], layer: 'M1', tolerance: 0.5 });
  assert.equal(common.pickTerminal({ shapeIndex: null }), null);
  const href = common.uiLink('http://127.0.0.1:5000/ui/', { layoutPath: '/d/top.json', tech: '/t.json', net: 'OUT', view: 'nets' });
  assert.equal(href, 'http://127.0.0.1:5000/ui/?layout=%2Fd%2Ftop.json&tech=%2Ft.json&net=OUT&view=nets');
  assert.equal(common.uiLink('', { layoutPath: '/x' }), null);
});

test('coupling: Share is taken within the mechanism; a neighbour keeps its colour through filter and top-N', () => {
  const nb = (net, area, fringe, lateral) => ({ net, fF: area + fringe + lateral, minSpacingUm: 1, share: 0, aToB: 1, bToA: 1, byMechanism: { area, fringe, lateral }, shapeIndices: [], strongest: null });
  const all = [nb('A', 5, 1, 0), nb('substrate', 3, 1, 0), nb('B', 0, 1, 2), nb('C', 1, 0, 0.5), nb('D', 0, 0, 0.25)];
  const totals = { area: 9, fringe: 3, lateral: 2.75, all: 14.75 };
  const pal = ['#1', '#2', '#3', '#4', '#5'];
  const book = new Map();
  const colours = {};
  const check = (v) => { for (const r of v.rows) { if (colours[r.net] === undefined) colours[r.net] = r.color; assert.equal(r.color, colours[r.net], r.net); } };
  // top 3 first, then all: the nets that were listed keep their colours
  let v = cou.neighbourView({ neighbours: all.slice(0, 3), totals }, { book, colors: pal });
  check(v);
  assert.ok(v.rows.reduce((s, r) => s + r.share, 0) < 1, 'shares refer to all neighbours, not to the listed ones');
  for (const mechanism of ['all', 'area', 'fringe', 'lateral']) {
    v = cou.neighbourView({ neighbours: all, totals }, { mechanism, book, colors: pal });
    check(v);
    assert.ok(Math.abs(v.rows.reduce((s, r) => s + r.share, 0) - 1) < 1e-12, mechanism);
    assert.equal(v.total, totals[mechanism]);
    for (const r of v.rows) assert.equal(r.share, r.value / totals[mechanism]);
    assert.deepEqual(v.rows.map((r) => r.value), v.rows.map((r) => r.value).sort((a, b) => b - a));
  }
  assert.equal(new Set(Object.values(colours).filter(Boolean)).size, 4);
  assert.equal(colours.substrate, null);
  assert.equal(cou.shareTotal({ neighbours: all }, 'lateral'), 2.75);                 // backend without totals
});

test('coupling: neighbours -> rows, colours, links; mechanism filter, hidden nets', () => {
  const res = { neighbours: [
    { net: 'VSS', fF: 4, minSpacingUm: 0.4, share: 0.4, byMechanism: { area: 3, fringe: 1, lateral: 0 }, shapeIndices: [10, 11], strongest: { a: { at: { x: 0, y: 0, zUm: 1 } }, b: { at: { x: 0, y: 1, zUm: 0.5 } } } },
    { net: 'IN', fF: 2, minSpacingUm: 1.0, share: 0.2, byMechanism: { area: 0, fringe: 0.5, lateral: 1.5 }, shapeIndices: [20], strongest: { a: { at: { x: 1, y: 0, zUm: 1 } }, b: { at: { x: 1, y: 2, zUm: 1 } } } },
    { net: 'substrate', fF: 1, minSpacingUm: 1.0, share: 0.1, byMechanism: { area: 1, fringe: 0, lateral: 0 }, shapeIndices: [], strongest: { a: { at: { x: 0, y: 0, zUm: 1 } } } }] };
  let v = cou.neighbourView(res, { targetIndices: [1, 2], colors: ['#a', '#b', '#c'] });
  assert.deepEqual(v.rows.map((r) => r.net), ['VSS', 'IN', 'substrate']);
  assert.deepEqual(v.rows.map((r) => r.color), ['#a', '#b', null]);
  assert.deepEqual(v.colors.indices, [1, 2, 10, 11, 20]);
  assert.equal(v.links.length, 2);
  assert.equal(v.links[0].weight, 1);
  assert.equal(v.links[1].weight, 0.5);
  v = cou.neighbourView(res, { mechanism: 'lateral', colors: ['#a', '#b'] });
  assert.deepEqual(v.rows.map((r) => [r.net, r.value]), [['IN', 1.5]]);
  assert.equal(v.rows[0].color, '#b');                   // the colour IN has without the filter
  v = cou.neighbourView(res, { hidden: new Set(['VSS']), colors: ['#a', '#b'] });
  assert.deepEqual(v.links.map((l) => l.net), ['IN']);
  assert.equal(v.links[0].weight, 1);                    // widths renormalised to the visible ones
  assert.match(cou.shareText({ ...res, neighbourCount: 9 }, 'lateral', 1), /^Share: lateral C ÷ 1\.500 fF, the lateral C of all 9 neighbours \(also those not listed\)\.$/);
});

test('quick: names from both sides, short end points, what changed since, colours with the coil', () => {
  const rows = [{ net: 'OUTP' }, { net: 'A/M1/D', names: ['A/TAIL'] }, { net: 'VSS' }, { net: 'MAIN<1>' }];
  const found = (text) => common.findNets(rows, text).map((row) => row.net);
  assert.deepEqual([found('tail'), found('a/tail'), found('out*'), found('main<1>'), found('zz')], [['A/M1/D'], ['A/M1/D'], ['OUTP'], ['MAIN<1>'], []]);
  assert.equal(found('').length, 4);
  const end = (label, also = []) => ({ label, also, kind: label.includes('/') ? 'device' : 'pin' });
  const r = { paths: [{ from: end('OUT'), to: end('T/A/M1', ['T/A/M2']) }, { from: end('OUT'), to: end('T/B/M1') }] };
  assert.deepEqual(r.paths.map((path) => quickView.endLabels(r)(path.to)), ['A/M1 +1', 'B/M1']);
  assert.equal(quickView.deltaText(10, 12, String), '−2');
  assert.deepEqual([quickView.deltaText(10, 10.001, String), quickView.deltaText(10, undefined, String)], ['', '']);
  const scale = common.netColors({ shapeIndices: [1, 2, 3], capFF: [0, 2, 4] }, [3, 9], { sample: (t) => t });
  assert.deepEqual([scale.indices, [scale.colors[0], ...scale.colors.slice(2)], scale.min, scale.max], [[3, 9, 1, 2], [1, 0, 0], 2, 4], 'measured metal keeps its value');
});

test('labels at the same place are stacked, others stay', () => {
  const box = (x, y) => ({ x, y, w: 100, h: 20 });
  assert.deepEqual(draw.spreadUp([box(0, 100), box(300, 100), box(10, 95), box(20, 100)], 4), [0, 0, 19, 48]);
  assert.deepEqual(draw.spreadUp([box(0, 100), box(300, 100)], 4, [box(10, 105)]), [19, 0], 'what is there already is kept clear of');
  assert.deepEqual(draw.spreadUp([box(0, 100)], 4, [box(10, 105), box(10, 82), box(10, 60)]), [0], 'but not by going far away');
  // positions as they come from a camera: ends, and nothing overlaps
  let seed = 7;
  const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  for (let round = 0; round < 300; round += 1) {
    const boxes = Array.from({ length: 8 }, () => ({ x: 300 * random(), y: 1e3 / 3 * random(), w: 60 + 90 * random(), h: 27.3 }));
    const at = draw.spreadUp(boxes).map((up, i) => ({ ...boxes[i], bottom: boxes[i].y - up }));
    at.forEach((a, i) => at.slice(0, i).forEach((b) => assert.ok(Math.abs(a.x - b.x) >= (a.w + b.w) / 2 || a.bottom <= b.bottom - b.h + 1e-6 || a.bottom - a.h >= b.bottom - 1e-6)));
  }
});

test('an extraction is outdated when the layout, the conventions or the technology are others', () => {
  const layout = {};
  const run = { layout, conventions: 'a', tech: null };
  assert.equal(par.staleReason(run, { layout, conventions: 'a', tech: null }), '');
  assert.match(par.staleReason(run, { layout: {}, conventions: 'a', tech: null }), /layout/);
  assert.match(par.staleReason(run, { layout, conventions: 'b', tech: null }), /conventions/);
  assert.match(par.staleReason(run, { layout, conventions: 'a', tech: { layers: [] } }), /technology/);
  assert.equal(par.staleReason(null, {}), '');
});

test('an edited thickness goes to the backend with every height, since all layers above move', () => {
  const layer = (name, sources) => ({ name, thicknessUm: 1, zBottomUm: 1, zTopUm: 2, conductivitySPerM: 5e7, sources: { conductivitySPerM: 'profile', ...sources } });
  const values = (layers) => common.electricalValues({ tech: { export: () => ({ layers, dielectrics: [{ zBottomUm: 0 }] }) } });
  assert.equal(values([layer('M1', {}), layer('M2', {})]), null);
  const doc = values([layer('M1', { thicknessUm: 'user' }), layer('M2', {})]);
  assert.deepEqual([doc.layers.map((l) => [l.name, l.thicknessUm, l.zTopUm, l.conductivitySPerM]), doc.dielectrics.length], [[['M1', 1, 2, undefined], ['M2', 1, 2, undefined]], 1]);
});

test('a job of a mode that ended is cancelled at once and not asked for again', async () => {
  const asked = [];
  const transport = { json: async (path) => { asked.push(path); return path === '/c' ? { jobId: 'j1' } : { state: 'running' }; }, fetch: async (path, init) => { asked.push(`${init.method} ${path}`); return {}; } };
  const end = new AbortController();
  const running = createClient(transport).runJob('/c', { net: 'A' }, { signal: end.signal, interval: 60000 });
  await new Promise((resolve) => { setTimeout(resolve, 5); });
  end.abort();
  await assert.rejects(running, { code: 'RCP-E0499' });
  assert.deepEqual(asked, ['/c', 'DELETE /jobs/j1']);
});

test('quick: after a reload an answer holds when nothing within reach changed, under the new shape numbers', () => {
  const box = { min: [0, 0], max: [1, 1] };
  const kept = { net: 'A', shapes: [1, 2], joint: [3], alongside: [4], through: [{}], revision: 1, boxes: [box], beyond: [box], conventions: 'x', c: { reachUm: 7, maps: { shapeIndices: [1, 2], capFF: [1, 2] } }, r: {} };
  const asked = [];
  const since = (touched) => ({ revision: 5, touches: (what) => { asked.push(what); return touched(what); }, map: (list) => Int32Array.from(list, (i) => i + 10) });
  const never = since(() => false);
  const got = quick.stillRight(kept, never, 'x');
  assert.deepEqual([got.shapes, got.joint, got.alongside, got.c.maps.shapeIndices, got.c.maps.capFF, got.revision], [[11, 12], [13], [14], [11, 12], [1, 2], 5]);
  assert.deepEqual([asked[0].shapes, asked[1].margin, asked[2].margin], [[1, 2, 3, 4], 7, 0]);
  assert.equal(quick.stillRight(kept, since((what) => what.margin === 7), 'x'), null, 'something near the net');
  assert.equal(quick.stillRight(kept, since((what) => what.margin === 0), 'x'), null, 'something on the coil or behind it');
  assert.equal(quick.stillRight(kept, never, 'y'), null, 'other conventions');
  assert.equal(quick.stillRight(kept, null, 'x'), null, 'another layout');
});

test('close boxes: a long wire stays a thin box, small shapes in one square share one', () => {
  const shape = (...b) => ({ bbox: { min: b.slice(0, 2), max: b.slice(2) } });
  assert.deepEqual(common.closeBoxes([shape(0, 0, 100, 1), shape(2, 2, 3, 3), shape(5, 5, 6, 6), shape(40, 40, 41, 41)]),
    [{ min: [0, 0], max: [100, 1] }, { min: [2, 2], max: [6, 6] }, { min: [40, 40], max: [41, 41] }]);
});

test('metal without a name is called after where it is', () => {
  const names = common.createNames({ version: 1, nets: [{ net: '_s7', names: ['X/BIAS'] }] });
  names.learn([{ net: '_s1', title: 'unnamed M9 in A/B' }, { net: '_s7', title: 'unnamed M1 in A' }, { net: 'OUT', title: null }]);
  assert.deepEqual(['_s1', '_s7', 'OUT'].map(names.shown), ['unnamed M9 in A/B', 'X/BIAS', 'OUT']);
});

test('conventions of a full extraction: the defaults are not sent, so that the plugins share a session', () => {
  assert.deepEqual(common.deviceOptions('ideal', '', { deviceCoupling: 'ground', contactCoupling: 'count' }), { deviceMode: 'ideal' });
  assert.deepEqual(common.deviceOptions('ideal', '', { deviceCoupling: 'nets', contactCoupling: 'none' }), { deviceMode: 'ideal', deviceCoupling: 'nets', contactCoupling: 'none' });
  assert.deepEqual([common.deviceOptions('ideal', '', { convention: 'physical' }), common.deviceOptions('ideal', '', { convention: 'signoff' })], [{ deviceMode: 'ideal' }, { deviceMode: 'ideal', convention: 'signoff' }]);
  const { api } = fakeApi();
  assert.equal(common.modeSettings(api, { opts: '{"deviceCoupling":"nets"}' }).deviceCoupling, 'nets');
});

test('names of the schematic from a file: remembered per layout; without the file the search still works', async () => {
  const { api } = fakeApi();
  assert.equal(common.nameFile(api), undefined);
  common.nameFile(api, '/a/top.cdl');
  assert.equal(common.nameFile(api), '/a/top.cdl');
  const asked = [];
  const client = { netNames: async (body) => { asked.push(body); if (body.namesFrom === '/gone') throw new Error('not found'); return { version: asked.length, nets: [{ net: '_s1', names: body.namesFrom ? ['X1/MID'] : [] }] }; } };
  const names = common.createNames();
  await names.load(client, 's1');
  await names.load(client, 's1', { from: '/a/top.cdl' });
  assert.equal(names.shown('_s1'), 'X1/MID');
  await names.load(client, 's1', { from: '' });
  assert.deepEqual(asked, [{ sessionId: 's1' }, { sessionId: 's1', namesFrom: '/a/top.cdl' }, { sessionId: 's1', namesFrom: null }]);
  await names.load(client, 's1', { from: '/gone' });
  assert.deepEqual([names.shown('_s1'), names.table.problem.message], ['_s1', 'not found']);
});

test('two pieces of metal of one schematic net are told apart', async () => {
  const names = common.createNames({ version: 1, nets: [{ net: 'B/M0/d', names: ['B/a'] }, { net: 'B/M1/d', names: ['B/a'] }, { net: 'M/d', names: ['tail'] }, { net: 'vss' }] });
  assert.deepEqual(['B/M0/d', 'B/M1/d', 'M/d', 'vss'].map(names.shown), ['B/a (B/M0/d)', 'B/a (B/M1/d)', 'tail', 'vss']);
  assert.deepEqual([names.find('tail')[0].net, names.find('M/d')[0].net, names.find('B/a').length], ['M/d', 'M/d', 2]);
});

test('quick: what the numbers are, small differences of estimates, a draft is asked for again', async () => {
  const shown = (c, r = {}, tier = 'quick') => ({ tier, c, r });
  assert.deepEqual([shown({ estimate: true, sampling: { drafts: 2 } }), shown({ estimate: true, sampling: { drafts: 0 } }), shown({ sampling: null }, { estimate: true }), shown({}, {}, 'full'), shown({}), null].map(quickView.quality),
    ['draft', 'estimate', 'estimate', 'full', 'same', 'same']);
  const text = (v) => v.toFixed(1);
  assert.deepEqual([quickView.deltaText(102, 100, text), quickView.deltaText(102, 100, text, true), quickView.deltaText(105, 100, text, true)], ['+2.0', '', '+5.0']);
  let drafts = 3;
  await quickView.whileDraft(() => shown({ sampling: { drafts } }), async () => { drafts -= 1; }, () => true, { ms: 1 });
  assert.equal(drafts, 0);
  drafts = 3;
  await quickView.whileDraft(() => shown({ sampling: { drafts } }), async () => { drafts -= 1; }, () => drafts > 1, { ms: 1 });
  assert.equal(drafts, 1, 'ends with the net');
  const kept = { net: 'A', shapes: [1], joint: [], conventions: 'x', c: { sampling: { drafts: 1 }, maps: {} }, r: {} };
  assert.ok(quick.stillRight({ ...kept, alongside: [], boxes: [], beyond: [], c: { ...kept.c, maps: { shapeIndices: [1] } } }, { touches: () => false, map: (list) => list }, 'x'), 'a draft stays on show; it is settled afterwards');
});

test('labels that had to give way keep a line to their point', () => {
  const boxes = [{ x: 10, y: 50, w: 40, h: 20, color: 'red' }, { x: 12, y: 50, w: 40, h: 20 }];
  assert.deepEqual(draw.leaders(boxes, draw.spreadUp(boxes)), [{ x: 12, y: 50, up: 24, color: undefined }]);
});

test('progress in the panel: a count of things, or per cent', () => {
  assert.deepEqual([par.amountOf({ done: 3, total: 9 }), par.amountOf({ done: 0.25, total: 1 }), par.amountOf({ done: 0, total: 0 }), par.amountOf(null)],
    [{ value: 3, max: 9 }, { value: 0.25, max: undefined }, { value: undefined, max: undefined }, { value: undefined, max: undefined }]);
});

test('the backend was started again: an extraction under way goes on with a new session, once; one that is over is not repeated unasked', async () => {
  const calls = [];
  const link = { open: async () => { calls.push('open'); }, reopen: async (lost) => { calls.push(lost); return 'new'; } };
  const run = () => ({ sessionId: 'old', seconds: 0, jobId: 'j', pages: new Map([['a', 1]]) });
  const at = { settings: {}, stale: '' };
  const going = run();
  assert.equal(await par.sessionInstead(going, 'old', link, at), 'new');
  assert.deepEqual([going.sessionId, going.jobId, going.pages.size, calls], ['new', null, 0, ['open', 'old']]);
  assert.equal(await par.sessionInstead(going, 'old', link, at), 'new', 'the second table asks with the old id, too');
  assert.equal(await par.sessionInstead(going, 'new', link, at), null, 'not again and again');
  assert.equal(await par.sessionInstead({ ...run(), seconds: 9 }, 'old', link, at), null);
  assert.equal(await par.sessionInstead(run(), 'old', link, { ...at, stale: 'The layout has changed since' }), null);
  assert.equal(calls.length, 2);
});

test('a lost session is opened once for all requests that find it gone', async () => {
  const { api } = fakeApi();
  let opened = 0;
  const alive = () => `s${opened}`;
  api.backend = { json: async (path, body) => {
    if (path === '/session') { opened += 1; await new Promise((resolve) => { setTimeout(resolve, 5); }); return { sessionId: alive() }; }
    if (body.sessionId !== alive()) throw Object.assign(new Error(`unknown session ${body.sessionId}`), { code: 'RCP-E4004' });
    return { ok: body.sessionId };
  } };
  const link = common.createLink(api);
  await link.open(common.modeSettings(api));
  const lost = link.id();
  opened += 1;                                      // the service has forgotten it
  assert.deepEqual(await Promise.all([link.client.table({ sessionId: lost }), link.client.netOf({ sessionId: lost })]), [{ ok: 's3' }, { ok: 's3' }]);
  assert.equal(await link.reopen(lost), 's3');
});

test('the panel shows the share the task area shows', () => {
  const row = (more) => ({ id: 'full', source: 'rcprobe', state: 'running', known: true, fraction: 0.18999, ...more });
  assert.deepEqual(par.shareInTasks([{ id: 'full', source: 'iprobe', state: 'running', known: true, fraction: 0.5 }, row({ detail: '3 of 9 nets ready' })]), { label: 'extracting: 3 of 9 nets ready', value: 0.18, max: undefined });
  assert.deepEqual(par.shareInTasks([row({ id: 'final', fraction: 1 })]).value, 0.99);
  assert.deepEqual(par.shareInTasks([row({ known: false })]), { value: undefined, max: undefined });
  assert.equal(par.shareInTasks([row({ state: 'done' })]), null);
});
