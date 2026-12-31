// The parasitics tables on the kit: columns, formatting, requests and answers of /table; the window's settings.
import assert from 'node:assert/strict';
import test from 'node:test';
import { capText, fmtCap, fmtOhm, fmtUm, ohmText, pctText, umText } from '../web/table/format.js';
import { GROUPINGS, columnsFor, pageOf, draftOf, progressText, rFarNote, rNote, rPinNote, rowKey, rowState, shortName, tableRequest } from '../web/table/columns.js';
import { cellText, defaultHidden, normalizeColumn } from '../web/kit/table-model.js';
import { dominantMechanism, shortPaths, splitParts, terminalOptions } from '../web/table/detail.js';

test('capacitance switches pF / fF / aF with four significant digits', () => {
  assert.deepEqual(fmtCap(12.727138), { num: '12.73', unit: 'fF' });
  assert.deepEqual(fmtCap(0.0123), { num: '12.30', unit: 'aF' });
  assert.deepEqual(fmtCap(2345.6), { num: '2.346', unit: 'pF' });
  assert.deepEqual(fmtCap(1), { num: '1.000', unit: 'fF' });
  assert.equal(capText(null), '—');
  assert.equal(capText(Number.NaN), '—');
  assert.deepEqual(fmtCap(0), { num: '0', unit: 'fF' });
  assert.match(fmtCap(1e-7).num, /e/);                    // far below aF: exponent, never "0.000"
});

test('resistance switches MΩ / kΩ / Ω / mΩ; lengths mm / µm / nm', () => {
  assert.equal(ohmText(0.0523), '52.30 mΩ');
  assert.equal(ohmText(3.2), '3.200 Ω');
  assert.equal(ohmText(4567), '4.567 kΩ');
  assert.equal(ohmText(2.5e6), '2.500 MΩ');
  assert.deepEqual(fmtOhm(999.96), { num: '1000', unit: 'Ω' });
  assert.equal(umText(0.4), '400.0 nm');
  assert.equal(umText(12.5), '12.50 µm');
  assert.deepEqual(fmtUm(1500), { num: '1.500', unit: 'mm' });
  assert.equal(pctText(0.227), '22.7%');
  assert.equal(pctText(0.0123), '1.23%');
});

test('columns: cells read as before in the kit, optional columns start hidden', () => {
  const nets = columnsFor('nets').map(normalizeColumn);
  assert.deepEqual([...defaultHidden(nets)], ['cFloatingFF', 'rMedianOhm', 'rPinToPinOhm', 'rToFarthestTerminalOhm', 'pins']);
  assert.deepEqual([...defaultHidden(columnsFor('couplings').map(normalizeColumn))], []);
  const cell = (key, row) => cellText(row, nets.find((column) => column.key === key));
  const row = { net: 'OUT', netClass: 'power', cTotalFF: 12.727138, topAggressor: { net: 'IN', fF: 2.9 }, rMaxOhm: 0.0523, pins: ['OUT', 'G'], shapeCount: 1234 };
  assert.deepEqual(['net', 'netClass', 'cTotalFF', 'topAggressor', 'rMaxOhm', 'pins', 'shapeCount', 'cGroundFF'].map((key) => cell(key, row)),
    ['OUT', 'power', '12.73 fF', 'IN · 2.900 fF', '52.30 mΩ', 'OUT, G', '1,234', '']);
  const pairs = columnsFor('couplings').map(normalizeColumn).find((column) => column.key === 'layerPairs');
  assert.equal(cellText({ layerPairs: [{ a: 'M1', b: 'M2', fF: 1 }, { a: 'M2', b: 'M2', fF: 0.5 }] }, pairs), 'M1–M2 1.000 fF · M2–M2 500.0 aF');
  assert.equal(nets.find((column) => column.key === 'topAggressor').numeric, true);      // first click: strongest first
  assert.deepEqual([rowKey(row, 'nets'), rowKey({ netA: 'A', netB: 'B' }, 'couplings')], ['OUT', 'A\u0000B']);
  // narrow columns keep the end of a hierarchical name, the tooltip has all of it
  assert.deepEqual(['VDD', 'TOP/BANK/B3/SW/MINUS', 'TOP/BANK/B3/CN/SOURCE', 'A_RATHER_LONG_FLAT_NAME'].map((name) => shortName(name)), ['VDD', 'TOP/BANK/B3/SW/MINUS', '…/BANK/B3/CN/SOURCE', '…THER_LONG_FLAT_NAME']);
  assert.ok(['X/YYYYYYYYYYYYYYYYYYYYYYYYYYYYYYY', 'A/B/C/D/E/F/G/H/I/J/K/L/M/N'].every((name) => shortName(name).length <= 20));
  const dock = columnsFor('nets', { compact: true });
  assert.equal(dock.find((column) => column.key === 'net').note({ net: 'TOP/BANK/B3/CN/SOURCE' }), 'TOP/BANK/B3/CN/SOURCE');
  assert.deepEqual(dock.map((column) => column.key).sort(), columnsFor('nets').map((column) => column.key).sort());
  assert.deepEqual(GROUPINGS.nets.map(([key]) => key), ['module', 'netClass', 'layerSet']);
});

test('request assembly: search goes to the server filter, optional columns only when shown', () => {
  const request = { page: 3, pageSize: 200, sort: null, search: 'OUT*', groupBy: 'module', columns: ['net', 'cTotalFF'] };
  assert.deepEqual(tableRequest({ sessionId: 's1', kind: 'nets', request }), { sessionId: 's1', kind: 'nets', page: 3, pageSize: 200,
    sort: { key: 'cTotalFF', desc: true }, filter: { search: 'OUT*' }, groupBy: 'module' });
  const tech = { schema: 'vl3d.tech.v1', layers: [] };
  assert.deepEqual(tableRequest({ sessionId: 's1', kind: 'nets', options: { accuracy: 'fine' }, tech, resume: true,
    request: { page: 0, pageSize: 200, sort: { key: 'net', desc: false }, search: null, groupBy: null, columns: ['net', 'rToFarthestTerminalOhm'], locate: { net: 'VDD' } } }),
  { sessionId: 's1', kind: 'nets', page: 0, pageSize: 200, sort: { key: 'net', desc: false }, columns: ['rToFarthestTerminalOhm'], options: { accuracy: 'fine' }, tech,
    locate: { page: true, net: 'VDD' }, resume: true });
});

test('answers: groups, what is still computed, a stopped job is not polled', () => {
  const answer = { kind: 'nets', total: 3, rows: [{}], page: 0, groupList: [{ key: 'signal', count: 3, offset: 0 }], pendingNets: 0, pendingR: 2, jobState: 'running', located: 1 };
  assert.deepEqual(pageOf(answer), { total: 3, rows: [{}], groups: answer.groupList, pending: 2, located: 1, page: 0 });
  assert.equal(pageOf({ ...answer, jobState: 'cancelled' }).pending, 0);
  assert.equal(pageOf({ ...answer, pendingR: 0, columnJobs: { rToFarthestTerminalOhm: 'j' } }).pending, 1);
  assert.equal(pageOf({ ...answer, kind: 'couplings', spacingPending: 7 }).pending, 7);   // R is no column there
});

test('row state, reasons of empty cells, progress text', () => {
  assert.equal(rowState({ status: 'pending' }, 'nets'), 'pending');
  assert.equal(rowState({ status: 'done', rStatus: 'pending' }, 'nets'), 'pending');
  assert.equal(rowState({ status: 'partial' }, 'couplings'), 'pending');
  assert.equal(rowState({ status: 'done', rStatus: 'n/a' }, 'nets'), 'done');
  assert.equal(rNote({ rMaxOhm: null, rStatus: 'n/a', rNote: 'no metal outside devices' }), 'no metal outside devices');
  assert.equal(rNote({ rMaxOhm: 3, rFrom: 'A', rTo: 'X/M1 gate' }), 'A → X/M1 gate');
  assert.equal(rNote({ rMaxOhm: 3, rFrom: 'A', rTo: 'M1', rNote: '24 of 60 device ends' }), 'A → M1\n24 of 60 device ends');
  assert.equal(rPinNote({ rPinToPinOhm: 3, rPins: ['A', 'B'] }), 'A ↔ B');
  assert.equal(rPinNote({ rPinToPinOhm: null }), 'fewer than two labels');
  assert.equal(rFarNote({ rToFarthestTerminalOhm: 2, rFarthest: { from: 'OUT', to: 'TOP/M1' } }), 'OUT → TOP/M1');
  assert.equal(progressText({ pending: 4, nets: 10, missing: 4, etaS: 2.2 }), 'extracting 6 of 10 nets');
  assert.equal(progressText({ pending: 4, nets: 10, missing: 4, etaS: 2.2, stage: 'tables' }), 'preparing tables of the technology');
  assert.equal(progressText({ pending: 0, cancelled: true, missing: 4, nets: 10 }), 'stopped: 4 of 10 nets without values');
  assert.equal(progressText({ pending: 0 }), 'all values computed');
});

test('detail helpers: C split, dominant mechanism, terminal options', () => {
  const s = splitParts({ cTotalFF: 10, cGroundFF: 5, cSubstrateFF: 1, cCouplingFF: 4 });
  assert.deepEqual(s.parts.map((p) => [p.key, p.share]), [['ground', 0.5], ['substrate', 0.1], ['coupling', 0.4]]);
  assert.equal(dominantMechanism({ area: 0.1, fringe: 2, lateral: 0.3 }), 'fringe');
  const opts = terminalOptions({ pins: [{ name: 'OUT', source: 'pin', at: { x: 0, y: 0 } }, { name: 'n1', source: 'label' }],
    devices: [{ path: 'TOP/I3/M1', cell: 'nch', at: { x: 1, y: 2 } }] });
  assert.deepEqual(opts.map((o) => o.label), ['pin OUT', 'label n1', 'device M1 (nch)']);
  assert.deepEqual(opts[2].spec, { device: 'TOP/I3/M1' });
  // devices of the same name are told apart by as much of their path as it takes
  assert.deepEqual(shortPaths(['TOP/B0/SW/M1', 'TOP/B1/SW/M1', 'TOP/B1/M2', 'TOP/M3']), ['B0/SW/M1', 'B1/SW/M1', 'M2', 'M3']);
  assert.deepEqual(shortPaths(['A/M1', 'M1', 'A/M1']), ['A/M1', 'M1', 'A/M1']);
  assert.deepEqual(shortPaths([]), []);
});

test('window settings: sanitise, command line wins, options split, export/import round trip', async () => {
  const st = await import('../web/ui/settings.js');
  const s = st.sanitize({ deviceMode: 'bogus', rMaxRects: -3, devicePatterns: ['nch*', 'pch*'], accuracy: 'fine', extra: 1 });
  assert.equal(s.deviceMode, 'ideal');
  assert.equal(s.rMaxRects, 0);
  assert.equal(s.devicePatterns, 'nch*, pch*');
  assert.equal(s.accuracy, 'fine');
  assert.equal('extra' in s, false);
  const w = st.withCli(s, { options: { deviceMode: 'exclude', virtualConnect: false }, cacheDir: '/c', viewer: { mode: 'url', url: 'http://127.0.0.1:9' } });
  assert.equal(w.settings.deviceMode, 'exclude');
  assert.equal(w.settings.virtualConnect, 'none');
  assert.deepEqual(w.locked.sort(), ['cacheDir', 'deviceMode', 'viewerUrl', 'virtualConnect']);
  assert.deepEqual(st.sessionOptions(w.settings, { labels: 1 }), { labels: 1, deviceMode: 'exclude', devicePatterns: ['nch*', 'pch*'], virtualConnect: false });
  const t = st.tableOptions(Object.assign({}, w.settings, { groundPatterns: 'G1, G2', mergeSubstrate: true }));
  assert.deepEqual(t, { accuracy: 'fine', autoR: true, classes: { ground: ['G1', 'G2'] }, mergeSubstrate: true, cacheDir: '/c' });
  const back = st.importSettings(st.exportSettings(w.settings));
  assert.deepEqual(back, w.settings);
  assert.throws(() => st.importSettings('{"schema":"other.v1"}'), /not an RCprobe settings file/);
  assert.equal(st.describe(w.settings).length, 5);
  assert.deepEqual(st.sessionOptions(Object.assign({}, w.settings, { layerMap: '/m.json' }))['layerMap'], '/m.json');
  assert.deepEqual([st.sanitize({ convention: 'x' }).convention, st.sessionOptions(st.sanitize({ convention: 'signoff' })).convention, st.withCli(s, { options: { convention: 'signoff' } }).locked], ['physical', 'signoff', ['convention']]);
  assert.ok(st.withCli(s, { options: { layerMap: '/x.json' } }).locked.includes('layerMap'));
});

test('a draft: the job of the table is done, the values are not final, so the table goes on asking', () => {
  const answer = { kind: 'nets', nets: 22, total: 22, rows: [], pendingNets: 0, pendingR: 0, jobState: 'done', draft: { jobId: 'r', state: 'running', done: 3, total: 10, stage: 'tables' } };
  assert.deepEqual(draftOf(answer), { running: true, done: 3, total: 10 });
  assert.equal(pageOf(answer).pending, 22);
  assert.equal(pageOf({ ...answer, kind: 'couplings' }).pending, 22);
  assert.equal(pageOf({ ...answer, draft: undefined }).pending, 0, 'final');
  assert.equal(pageOf({ ...answer, draft: { state: 'cancelled' } }).pending, 0, 'nothing more will come');
  assert.equal(pageOf({ ...answer, jobState: 'cancelled', draft: { state: 'running' } }).pending, 0, 'stopped before there was a job for the final values');
  assert.equal(progressText({ pending: 22, missing: 0, nets: 22, draft: draftOf(answer) }), 'draft — refining…');
  assert.match(progressText({ pending: 5, missing: 5, nets: 22, draft: draftOf(answer) }), /^extracting 17 of 22 nets/);
});

test('fill metal is one row of its own class', () => {
  assert.deepEqual(columnsFor('nets').find((column) => column.key === 'netClass').value({ netClass: 'floating' }), { text: 'floating', kind: 'neutral' });
  assert.ok(columnsFor('nets').find((column) => column.key === 'cFloatingFF').hidden);
});
