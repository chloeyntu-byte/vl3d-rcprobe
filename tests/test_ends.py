"""The resistance every net has in the table: from where, to where, and why there is none."""
import csv
import io

import numpy as np

from probecore import solver
from probecore.memory import MB
from rcprobe import ends, table
from rcprobe.quick import QuickQueries
from rcprobe.session import Session
from tests import synth

M1 = 1.0 / (synth.SIGMA_CU * 0.2e-6)              # ohm per square


def _chain(labels=()):
    """Two inverters 20 um apart: the output of the first goes to the gate of the second."""
    shapes = synth.transistor(0.0, 'TOP/IA') + synth.transistor(20.0, 'TOP/IB')
    shapes += [synth.box('M1', 0.4, 0.3, 19.0, 0.6), synth.box('M1', 18.7, -1.4, 19.0, 0.3), synth.box('M1', 19.0, -1.4, 19.9, -1.0), synth.box('M1', -5, -1.3, -0.1, -1.1)]
    return synth.layout(shapes, labels=list(labels))


def _label(text, layer, x, y, path='TOP'):
    return {'text': text, 'layer': layer, 'x': x, 'y': y, 'hierPath': path}


def _rows(lay, **options):
    table._MEMORY.clear()
    s = Session(lay, tech=synth.device_tech())
    return s, dict((r['net'], r) for r in s.table(wait=True, page_size=500, options=options)['rows'])


def test_from_the_driver_to_the_gate_and_from_the_label_to_the_devices():
    s, rows = _rows(_chain([_label('IN', 'M1', -4.9, -1.2)]))
    for r in rows.values():
        assert r['rStatus'] == 'done' and r['rMaxOhm'] > 0 and r['rFrom'] and r['rTo'] and r['rEnds'] or r['rStatus'] == 'n/a' and r['rNote'] and r['rects'] == 3, r
    inside, = [r for r in rows.values() if 'IA' in str(r['rFrom']) and 'IB' in str(r['rTo'])]
    assert 'source/drain' in inside['rFrom'] and 'gate' in inside['rTo']
    # 18.6 um of 0.3 um wire, two contacts, ten squares of poly, a little diffusion
    known = 18.6 / 0.3 * M1 + 40.0 + 100.0
    assert known < inside['rMaxOhm'] < known + 40.0, (known, inside['rMaxOhm'])
    port = rows['IN']
    assert port['rFrom'] == 'IN' and 'IA gate' in port['rTo'] and port['rMaxOhm'] > 4.8 / 0.2 * M1 + 20
    assert port['rPinToPinOhm'] is None and 'rNote' not in port


def test_the_table_the_single_net_and_a_net_alone_say_the_same():
    s, rows = _rows(_chain([_label('IN', 'M1', -4.9, -1.2)]))
    ix = s.net_ix
    e = ends.Ends(ix)
    quick = s.feature('rcprobe.quick', QuickQueries)
    for net, row in rows.items():
        if row['rMaxOhm'] is None:
            assert quick.quick(net, parts=('r',))['r']['note'] == row['rNote']
            continue
        alone = ends.measure_many(ix, [(net, ix.net_comps[net])], e)[net]
        one = quick.quick(net, parts=('r',), tier='full')['r']
        for value in (alone['ohm'], one['ohm']):
            assert abs(value / row['rMaxOhm'] - 1) < 1e-9, (net, value, row['rMaxOhm'])
        assert abs(one['median'] / row['rMedianOhm'] - 1) < 1e-9 and one['paths'][0]['to']['label'] == row['rTo']
        # the ends it names can be asked for by themselves
        path = one['paths'][0]
        again = s.resistance(net, terminals=[path['from']['spec'], path['to']['spec']])['R'] if path['from']['kind'] == 'pin' else None
        assert again is None or abs(again / row['rMaxOhm'] - 1) < 0.1, (net, again, row['rMaxOhm'])


def test_without_scipy_it_is_the_same():
    want = _rows(_chain([_label('IN', 'M1', -4.9, -1.2)]))[1]
    was = solver._sp
    solver._sp = None
    try:
        got = _rows(_chain([_label('IN', 'M1', -4.9, -1.2)]))[1]
    finally:
        solver._sp = was
    assert all(abs(got[n]['rMaxOhm'] / want[n]['rMaxOhm'] - 1) < 1e-8 and abs(got[n]['rMedianOhm'] / want[n]['rMedianOhm'] - 1) < 1e-8 for n in want if want[n]['rMaxOhm'])


def test_a_resistor_ends_at_its_body():
    """Poly that a marker cuts in two nets: the way goes through the contact and the poly up to the body. A hole in a wire is no end."""
    tech = synth.device_tech()
    tech['layers'][-2]['cutBy'] = ['BODY']
    tech['layers'].append({'name': 'BODY', 'kind': 'marker'})
    lay = synth.layout([synth.box('M1', 0, 0, 20, 0.2), synth.box('CO', 19.85, 0.05, 19.95, 0.15), synth.box('PO', 19.8, 0, 26.8, 1.0, path='TOP/R1'), synth.box('BODY', 21.8, -1, 24.8, 2),
                        synth.box('CO', 26.6, 0.4, 26.7, 0.5), synth.box('M1', 26.5, 0.3, 40, 0.6), synth.box('BODY', 20.3, 0.4, 20.4, 0.5)],
                       labels=[_label('A', 'M1', 0.05, 0.1), _label('B', 'M1', 39.9, 0.45)])
    s = Session(lay, tech=tech)
    rows = dict((r['net'], r) for r in s.table(wait=True)['rows'])
    assert set(rows) == {'A', 'B'} and all(r['rFrom'] == n and r['rTo'].startswith('R1 resistor') and r['rEnds'] == 1 for n, r in rows.items()), rows
    known = 13.4 / 0.3 * M1 + 20.0 + 1.8 * 10.0                                      # wire, contact, the poly up to the body
    assert known < rows['B']['rMaxOhm'] < known + 12.0, (known, rows['B']['rMaxOhm'])


def test_what_a_machine_cannot_do_is_said():
    """Without scipy a net with a very large mesh, and any net that does not fit into the memory: no number and the reason, in the table and for one net."""
    lay, was, cells, size, room = _chain([_label('IN', 'M1', -4.9, -1.2)]), solver._sp, ends.WITHOUT_SCIPY, ends.CELL_BYTES, ends.ROOM

    def check(word):
        s, rows = _rows(lay)
        assert all(r['rMaxOhm'] is None and word in r['rNote'] and r['rStatus'] == 'n/a' and r['cTotalFF'] is not None for r in rows.values()), rows
        r = s.feature('rcprobe.quick', QuickQueries).quick('IN', parts=('r',))['r']
        assert r['ohm'] is None and word in r['note'] and r['paths'] == []
    solver._sp, ends.WITHOUT_SCIPY = None, 3
    try:
        check('without scipy')
        solver._sp, ends.WITHOUT_SCIPY, ends.CELL_BYTES, ends.ROOM = was, cells, 1e12, 0
        check('RCPROBE_MEMORY_MB')
    finally:
        solver._sp, ends.WITHOUT_SCIPY, ends.CELL_BYTES, ends.ROOM = was, cells, size, room


def test_two_labels():
    lay = _chain([_label('IN', 'M1', -4.9, -1.2), _label('X', 'M1', 1.0, 0.45), _label('Y', 'M1', 18.0, 0.45)])
    s, rows = _rows(lay)
    row, = [r for r in rows.values() if r.get('rPins')]
    assert sorted(row['rPins']) == ['X', 'Y'] and abs(row['rPinToPinOhm'] - 17.0 / 0.3 * M1) < 0.02 * row['rPinToPinOhm']
    assert abs(row['rPinToPinOhm'] - s.resistance(row['net'], terminals=[{'pin': 'X'}, {'pin': 'Y'}])['R']) < 1e-9
    assert row['rMaxOhm'] > row['rPinToPinOhm']


def test_every_gap_has_a_reason():
    lay = synth.layout([synth.box('M1', 0, 0, 40, 1, net='WIRE'),                                     # no device end: end to end
                        synth.box('M1', 0, 10, 10, 11, net='TWO'), synth.box('M1', 30, 10, 45, 11, net='TWO')],   # two pieces with one name
                       labels=[_label('TWO', 'M1', 1, 10.5), _label('WIRE', 'M1', 0.1, 0.5)])
    s, rows = _rows(lay)
    assert 'far end' in rows['WIRE']['rTo'] and 'no device end' in rows['WIRE']['rNote'] and abs(rows['WIRE']['rMaxOhm'] - 40 * M1) < 1.0 * M1
    assert rows['TWO']['rMaxOhm'] is not None or rows['TWO']['rNote']
    for options, word in (({'rMaxRects': 1}, 'too large'), ({'autoR': False}, 'switched off')):
        rows = _rows(_chain(), **options)[1]
        assert all(r['rMaxOhm'] is None and word in r['rNote'] and r['rStatus'] != 'done' for r in rows.values()), rows
    used, table.memory.used = table.memory.used, lambda: 1e6 * MB
    batch, table.R_BATCH = table.R_BATCH, 0
    try:
        rows = _rows(_chain(), rMaxRects=1000)[1]
        assert all('memory' in r['rNote'] for r in rows.values())
    finally:
        table.memory.used, table.R_BATCH = used, batch


def test_ends_on_another_piece_and_the_file():
    """A net that only its name joins is measured on the piece with the label, and says that there is another one."""
    lay = _chain([_label('N', 'M1', 10.0, 0.45), _label('N', 'M1', -4.9, -1.2)])
    s = Session(lay, tech=synth.device_tech())
    assert len(s.net_ix.net_comps['N']) == 2
    s, rows = _rows(lay)
    assert rows['N']['rMaxOhm'] > 0
    got = list(csv.DictReader(io.StringIO(s.export('nets', 'csv'))))
    line, = [r for r in got if r['net'] == 'N']
    assert float(line['rMaxOhm']) == rows['N']['rMaxOhm'] and line['rFrom'] == 'N' and line['rStatus'] == 'done' and float(line['rMedianOhm']) > 0


def test_ends_far_apart_stand_for_many():
    b = [synth.box('M1', 0, 2.0, 100, 2.4)]
    for k in range(60):
        b += [synth.box(layer, x0 + 1.5 * k, y0, x1 + 1.5 * k, y1, path='TOP/U%d' % k) for layer, x0, y0, x1, y1 in
              (('OD', 0, 0, 1.1, 1), ('PO', 0.5, -0.2, 0.6, 1.5), ('PO', 0.4, 1.5, 0.7, 2.2), ('CO', 0.5, 2.05, 0.6, 2.15))]
    lay = synth.layout(b, labels=[_label('BUS', 'M1', 0.05, 2.2)])
    s, rows = _rows(lay)
    row = rows['BUS']
    assert row['rEnds'] == ends.MOST and '%d of 60' % ends.MOST in row['rNote'] and 'U59 gate' in row['rTo'], row
    e = ends.Ends(s.net_ix)
    assert len(e.gate_box) == 60 and len(e.of(s.net_ix.net_comps['BUS'])) == 60
    every = ends.measure_many(s.net_ix, [('BUS', s.net_ix.net_comps['BUS'])], e, most=100)['BUS']
    assert every['ends'] == 60 and abs(every['ohm'] / row['rMaxOhm'] - 1) < 0.01 and abs(every['median'] / row['rMedianOhm'] - 1) < 0.1
    assert sorted(ends.spread([(0, 0), (1, 0), (9, 0), (10, 0)], 2)) == [0, 3]


def test_impedances_of_many_networks_at_once():
    rng = np.random.RandomState(3)
    ei, ej, g, port, group, last, want, n = [], [], [], [], [], [], {}, 0
    for k in range(9):
        size, count = int(rng.randint(5, 60)), int(rng.randint(2, 5))
        i, j = [np.concatenate([np.arange(size - 1), rng.randint(0, size, 9)]), np.concatenate([np.arange(1, size), rng.randint(0, size, 9)])]
        c = 10 ** rng.uniform(-2, 2, len(i))
        ports = np.array_split(rng.permutation(size)[:2 * count], count)
        want[k] = solver.solve_ports(size, i, j, c, ports, backend='numpy-dense')['Z']
        mine = np.full(size, -1)
        for p in ports:
            mine[p] = len(group)
            group.append(k)
        last.append(len(group) - 1)
        ei.append(i + n); ej.append(j + n); g.append(c); port.append(mine)
        n += size
    was = solver._sp
    try:
        for sp in (was, None):
            solver._sp = sp
            got = solver.solve_parts(n, np.concatenate(ei), np.concatenate(ej), np.concatenate(g), np.concatenate(port), group, last)
            assert sorted(got) == sorted(want) and all(np.abs(got[k] - want[k]).max() < 1e-9 * np.abs(want[k]).max() for k in want)
    finally:
        solver._sp = was
