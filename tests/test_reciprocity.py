"""One capacitance per pair of nets: both directions, the table, the neighbours and the totals agree."""
import os

import numpy as np

from rcprobe import api
from rcprobe.tech import EPS0_F_PER_UM
from tests import synth

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAYOUT = os.path.join(HERE, 'examples', 'demo-layout.json')
TECH = os.path.join(HERE, 'examples', 'generic.tech.json')
EF = EPS0_F_PER_UM * 3.9 * 1e15
# mutual capacitance per um (eps0*epsr units) of a 2 um M2 line over a 20 um M1 plate of the synthetic stack, from
# the 2-D field solver (rcprobe.field2d.Problem, both over the substrate plane, 12 um margins, hmin 0.02 um)
REF_NARROW_OVER_WIDE = 5.169


def _pair(up, lo):
    s = api.open_layout(synth.layout([synth.box('M2', up[0], 0, up[1], 100, net='A'),
                                      synth.box('M1', lo[0], 0, lo[1], 100, net='B')]), tech=synth.tech())
    rows = s.table('couplings', wait=True)['rows']
    assert len(rows) == 1
    return s, rows[0]


def test_a_plate_sees_the_fringe_of_the_line_over_it():
    # the plate has no edge near the line, the line's fringe still ends on it
    s, r = _pair((9, 11), (0, 20))
    assert abs(r['fFAtoB'] - r['fFBtoA']) < 1e-9 * r['fF']
    assert abs(r['fF'] / (REF_NARROW_OVER_WIDE * EF * 100) - 1) < 0.10, r['fF']
    mech = dict((x['net'], x) for x in s.neighbours('B')['neighbours'])['A']['byMechanism']
    assert mech['fringe'] > 0 and abs(mech['area'] - EF * 200 / 0.8) < 1e-9 * mech['area']


def test_aligned_edges_are_not_counted_twice():
    # equal stacked lines: both outlines describe the same fringe; the pair keeps one of them
    s, r = _pair((0, 2), (0, 2))
    a = s.capacitance('A', to='B')
    own_edges = [x for x in a['toByLayerPair'] if x['mechanism'] == 'fringe'][0]['fF']
    area = [x for x in a['toByLayerPair'] if x['mechanism'] == 'area'][0]['fF']
    assert abs(r['fF'] - (own_edges + area)) < 1e-9 * r['fF']
    assert abs(r['fFAtoB'] - r['fFBtoA']) < 1e-9 * r['fF']


def _device_layout():
    """Nets A, B, C; device D1 holds an interior M1 finger pair of B; device D2 is all interior (net X)."""
    sh = [synth.box('M1', 0, 0, 40, 1, net='A'), synth.box('M1', 0, 4, 40, 5, net='B'),
          synth.box('M1', 5, 1.4, 35, 1.9, net='B', path='TOP/D1'), synth.box('M1', 5, 1.9, 5.5, 4, net='B', path='TOP/D1'),
          synth.box('M2', 0, -1, 40, 3, net='C'), synth.box('M1', 5, 1.4, 10, 1.9, net='B'),
          synth.box('M1', 10, -3, 30, -2, net='X', path='TOP/D2')]
    lay = synth.layout(sh)
    lay['instances'] = [{'hierPath': 'TOP/D%d' % k, 'master': {'library': 'L', 'cell': 'dev', 'view': 'layout'}}
                        for k in (1, 2)]
    return lay


OPTS = {'idealCells': ['dev*'], 'gateRegions': 'ideal'}
NETS = dict(OPTS, deviceCoupling='nets')


def test_wiring_couples_to_a_device_as_to_ground():
    # what a sign-off extractor does with an ideal cell: its metal shields, and wires next to it see ground
    s = api.open_layout(_device_layout(), tech=synth.tech(), options=OPTS)
    rows = dict((frozenset((r['netA'], r['netB'])), r) for r in s.table('couplings', wait=True, page_size=100)['rows'])
    nets = dict((r['net'], r) for r in s.table('nets', wait=True, page_size=100)['rows'])
    assert frozenset('AB') not in rows or rows[frozenset('AB')]['fF'] < 0.1 * nets['A']['cTotalFF']
    assert not any('X' in pair for pair in rows)
    sidewall = EF * 25 * 0.2 / 0.4                          # 25 um of B's finger inside D1 facing A at 0.4 um
    alone = _device_layout()
    alone['shapes'] = [x for x in alone['shapes'] if x['hierPath'] == 'TOP']
    alone = dict((r['net'], r) for r in api.open_layout(alone, tech=synth.tech(), options=OPTS).table('nets', wait=True)['rows'])
    assert nets['A']['cSubstrateFF'] > alone['A']['cSubstrateFF'] + 2 * sidewall
    # a net's own devices are not a load on it: B gains nothing from the finger that is its own
    assert nets['B']['cTotalFF'] < 1.02 * alone['B']['cTotalFF']


def test_coupling_to_a_device_interior_can_belong_to_its_nets():
    s = api.open_layout(_device_layout(), tech=synth.tech(), options=NETS)
    rows = dict((frozenset((r['netA'], r['netB'])), r) for r in s.table('couplings', wait=True, page_size=100)['rows'])
    ab = rows[frozenset('AB')]
    sidewall = EF * 25 * 0.2 / 0.4
    assert ab['fF'] > 2 * sidewall and abs(ab['fFAtoB'] - ab['fFBtoA']) < 1e-9 * ab['fF']
    # X is device interior only: there is one direction, and it is the value (not half of it)
    ax = rows[frozenset('AX')]
    assert ax['status'] == 'done' and sorted([ax['fFAtoB'] is None, ax['fFBtoA'] is None]) == [False, True]
    assert ax['fF'] == (ax['fFAtoB'] if ax['fFBtoA'] is None else ax['fFBtoA'])


def test_a_wire_drawn_over_a_device_terminal_is_the_terminal():
    # M1 of the device is a plate over nothing; the wire that covers it adds only what sticks out
    def total(cover):
        sh = [synth.box('M1', 0, 0, 10, 10, net='A', path='TOP/D1'), synth.box('M1', 0 if cover else 10, 4, 30, 6, net='A')]
        lay = synth.layout(sh)
        lay['instances'] = [{'hierPath': 'TOP/D1', 'master': {'library': 'L', 'cell': 'dev', 'view': 'layout'}}]
        return api.open_layout(lay, tech=synth.tech(), options=OPTS).capacitance('A')['C_total']
    assert abs(total(True) - total(False)) < 1e-9 * total(True)


def _cases():
    yield api.open_layout(LAYOUT, tech=TECH), ['OUT', 'VSS', 'IN']
    yield api.open_layout(_device_layout(), tech=synth.tech(), options=OPTS), ['A', 'B', 'C']
    yield api.open_layout(_device_layout(), tech=synth.tech(), options=NETS), ['A', 'B', 'C']


def test_every_place_shows_the_same_pair_value_and_the_sums_close():
    from rcprobe import table as tablemod
    for s, nets in _cases():
        tablemod._MEMORY.clear()
        near = dict((n, s.neighbours(n, top=100)) for n in nets)          # before the table: neighbours alone
        caps = dict((n, s.capacitance(n, to=[m for m in nets if m != n])) for n in nets)
        pairs = dict((frozenset((r['netA'], r['netB'])), r) for r in s.table(
            'couplings', wait=True, page_size=1000, filt={'minFF': 0.0, 'minShare': 0.0})['rows'])
        table = dict((r['net'], r) for r in s.table('nets', wait=True, page_size=1000)['rows'])
        seen = 0
        for n in nets:
            res, c, row = near[n], caps[n], table[n]
            tol = 1e-9 * max(1.0, c['C_total'])
            # totals: table = per-net query = sum of every split of it
            assert abs(row['cTotalFF'] - c['C_total']) < tol
            assert abs(row['cGroundFF'] + row['cSubstrateFF'] + row['cCouplingFF'] - row['cTotalFF']) < tol
            assert abs(sum(x['fF'] for x in c['byNet']) - c['C_total']) < tol
            assert abs(sum(c['byMechanism'].values()) - c['C_total']) < tol
            assert abs(sum(row['byMechanism'].values()) - row['cTotalFF']) < tol
            assert abs(sum(x['aToB'] for x in res['neighbours']) - c['C_total']) < tol and abs(res['C_total'] - c['C_total']) < tol
            by = dict((x['net'], x) for x in res['neighbours'])
            sub = by.get('substrate', {'fF': 0.0, 'aToB': 0.0, 'bToA': None})
            assert abs(sub['fF'] - row['cSubstrateFF']) < tol and sub['bToA'] is None
            coup = sum(x['aToB'] for k, x in by.items() if k != 'substrate' and table.get(k, {}).get('netClass') != 'ground')
            assert abs(coup - row['cCouplingFF']) < tol
            # shares and mechanism totals
            assert abs(sum(x['share'] for x in res['neighbours']) - 1) < 1e-9
            for m in ('area', 'fringe', 'lateral'):
                assert abs(sum(x['byMechanism'][m] for x in res['neighbours']) - res['totals'][m]) < tol
            for x in res['neighbours']:
                assert abs(sum(x['byMechanism'].values()) - x['fF']) < tol
                if x['net'] == 'substrate':
                    continue
                p = pairs[frozenset((n, x['net']))]
                assert abs(p['fF'] - x['fF']) < tol, (n, x['net'], p['fF'], x['fF'])
                fwd, rev = (p['fFAtoB'], p['fFBtoA']) if p['netA'] == n else (p['fFBtoA'], p['fFAtoB'])
                assert abs(fwd - x['aToB']) < tol
                assert (rev is None and x['bToA'] is None) or abs(rev - x['bToA']) < tol
                assert abs(sum(l['fF'] for l in p['layerPairs']) - p['fF']) < tol
                seen += 1
            for q in c['toPairs']:
                if q['net'] in by:
                    assert abs(q['fF'] - by[q['net']]['fF']) < tol
            top = row['topAggressor']
            if top:
                assert abs(top['fF'] - by[top['net']]['fF']) < tol
        assert seen >= 4


def test_the_ground_net_carries_the_value_of_an_extracted_netlist():
    s = api.open_layout(LAYOUT, tech=TECH)
    assert all('cGroundNodeFF' not in r for r in s.table('nets', page_size=1000)['rows'] if r['status'] == 'pending')
    rows = s.table('nets', wait=True, page_size=1000)['rows']
    ground = [r for r in rows if r['netClass'] == 'ground']
    want = sum(r['cGroundFF'] + r['cSubstrateFF'] for r in rows if r['netClass'] != 'ground')
    assert ground and all(abs(r['cGroundNodeFF'] - want) < 1e-9 * want for r in ground)
    assert not any('cGroundNodeFF' in r for r in rows if r['netClass'] != 'ground')


def test_csv_export_uses_the_same_values():
    s = api.open_layout(LAYOUT, tech=TECH)
    lines = [l.split(',') for l in s.export('couplings', 'csv').splitlines()]
    assert lines[0][:5] == ['netA', 'netB', 'fF', 'fFAtoB', 'fFBtoA']
    for l in lines[1:]:
        v = [float(x) for x in l[2:5]]
        assert abs(v[0] - 0.5 * (v[1] + v[2])) < 1e-9 * v[0]
        x = [n for n in s.neighbours(l[0], top=100)['neighbours'] if n['net'] == l[1]][0]
        assert abs(x['fF'] - v[0]) < 1e-9 * v[0]


def test_restricted_and_batch_evaluation_agree():
    # a per-net query evaluates only the edges and faces near it; the table evaluates everything
    from rcprobe import cap
    lay = _device_layout()
    lay['shapes'].append(synth.box('M1', 500, 0, 540, 1, net='FAR'))
    for options in (OPTS, NETS):
        s = api.open_layout(lay, tech=synth.tech(), options=options)
        one = s.capacitance('B')
        m = cap.model(s.net_ix)
        assert sum(int(h.sum()) for h in m.have.values()) < sum(len(h) for h in m.have.values())
        # heat map: contributions on the net's own wiring; what lands on device interiors is given next to it
        assert (one['maps']['deviceInteriorFF'] > 0) == (options is NETS)
        assert abs(np.sum(one['maps']['capFF']) + one['maps']['deviceInteriorFF'] - one['C_total']) < 1e-9 * one['C_total']
        every = cap.aggregate(s.net_ix)
        assert all(h.all() for h in m.have.values())
        assert abs(sum(every[c]['total'] for c in s.net_ix.net_comps['B']) - one['C_total']) < 1e-9 * one['C_total']
        again = api.open_layout(lay, tech=synth.tech(), options=options)
        cap.aggregate(again.net_ix)
        assert abs(again.capacitance('B')['C_total'] - one['C_total']) < 1e-9 * one['C_total']
