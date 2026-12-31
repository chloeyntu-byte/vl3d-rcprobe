"""Fill: thousands of equal pieces of metal that nothing connects are one entry of the table, and what the nets have to them counts."""
import copy

import numpy as np

from probecore import fill, memory
from probecore.errors import ProbeError
from rcprobe import cap, table
from rcprobe.quick import QuickQueries, net_names
from rcprobe.session import Session
from tests import synth


def _layout(extra=(), n=8, skip=()):
    """Two wires on M1 and one on M2 with squares of 2 um around them on both layers, ``n`` rows of 12."""
    shapes = [synth.box('M1', 0, 9.5, 60, 10.5, net='A'), synth.box('M1', 0, 12.5, 60, 13.5, net='B'), synth.box('M2', 20.5, -20, 22, 40, net='C')]
    for layer, wires in (('M1', [(-1, 9, 61, 14)]), ('M2', [(20, -21, 22.5, 41)])):
        for i in range(12):
            for j in range(n):
                x, y = 5.0 * i, 5.0 * j - 10
                if (layer, i, j) not in skip and all(x + 2 < w[0] or x > w[2] or y + 2 < w[1] or y > w[3] for w in wires):
                    shapes.append(synth.box(layer, x, y, x + 2, y + 2))
    return synth.layout(shapes + list(extra))


def _session(lay=None, **options):
    return Session(lay or _layout(), tech=synth.tech(), options=options)


def _table(s):
    table._MEMORY.clear()
    return s.table(page_size=5000, wait=True)


def test_equal_pieces_are_one_entry_below_all_nets():
    s = _session()
    got = _table(s)
    assert [r['net'] for r in got['rows']][-1] == fill.NAME and sorted(r['net'] for r in got['rows'][:-1]) == ['A', 'B', 'C']
    row = got['rows'][-1]
    count = sum(1 for shape in _layout()['shapes'] if not shape['net'])
    assert row['netClass'] == 'floating' and not row['named'] and row['rPinToPinOhm'] is None and row['status'] == 'done'
    assert row['floating']['pieces'] == count == s.info()['stats']['floatingPieces']
    assert sum(k['pieces'] for k in row['floating']['kinds']) == count
    assert sorted((k['layer'], tuple(k['sizeUm'])) for k in row['floating']['kinds']) == [('M1', (2.0, 2.0)), ('M2', (2.0, 2.0))]
    for sort in ({'key': 'net', 'desc': False}, {'key': 'net', 'desc': True}, 'cTotalFF', '-cTotalFF'):
        assert s.table(sort=sort)['rows'][-1]['net'] == fill.NAME
    # each net tells how much of its capacitance goes there, and it is nobody's aggressor
    rows = dict((r['net'], r) for r in got['rows'])
    parts = [rows[n]['cFloatingFF'] for n in 'ABC']
    assert min(parts) > 0 and abs(sum(parts) - row['cTotalFF']) < 1e-9 * row['cTotalFF']
    assert all(rows[n]['cFloatingFF'] < rows[n]['cCouplingFF'] and rows[n]['topAggressor']['net'] in 'ABC' for n in 'ABC')
    assert [n['net'] for n in net_names(s)['nets']] == ['A', 'B', 'C']


def test_the_nets_have_what_they_have_when_every_piece_is_a_net():
    """Fill is looked at from the wires; what comes out for them is what the full treatment of every piece gives."""
    one, each = _session(), _session(floatingMetal='separate')
    assert len(each.net_ix.net_comps) > 100 > 5 > len(one.net_ix.net_comps)
    for net in 'ABC':
        a, b = one.capacitance(net), each.capacitance(net)
        assert abs(a['C_total'] / b['C_total'] - 1) < 0.05, (net, a['C_total'], b['C_total'])
        of = lambda r, names: sum(e['fF'] for e in r['byNet'] if names(e['net']))
        x, y = of(a, lambda n: n == fill.NAME), of(b, lambda n: n.startswith('_s'))
        assert abs(x / y - 1) < 0.15, (net, x, y)
        for other in ('A', 'B', 'C', 'substrate'):
            x, y = of(a, lambda n: n == other), of(b, lambda n: n == other)
            assert abs(x - y) < 0.03 * b['C_total'], (net, other, x, y)


def test_what_is_no_fill():
    few = _session(_layout(n=2))                                       # a handful of pieces without a name are nets of their own
    assert fill.NAME not in few.net_ix.net_comps and few.net_ix is few.ix
    # a name, a via, or being the only one of its size
    lone = [synth.box('M1', 80, 0, 82, 2, net='N'), synth.box('M1', 90, 0, 92, 2), synth.box('V1', 90.5, 0.5, 91.5, 1.5),
            synth.box('M1', 100, 0, 102, 7)]
    s = _session(_layout(lone))
    names = sorted(s.net_ix.net_comps)
    assert names[:4] == ['A', 'B', 'C', 'N'] and len([n for n in names if n.startswith('_s')]) == 2 and fill.NAME in names
    # nothing else there: it is what the layout is about
    s = _session(synth.layout([synth.box('M1', 5 * k, 0, 5 * k + 2, 2) for k in range(60)]))
    assert len(s.net_ix.net_comps) == 60


def test_diffusion_between_gates_is_no_fill():
    """Two gates in series share a diffusion that no contact lands on; a dummy transistor has no contact at all."""
    tech = synth.tech()
    tech['layers'] += [{'name': 'OD', 'kind': 'diffusion', 'zBottomUm': 0.0, 'zTopUm': 0.05, 'cutBy': ['PO']}, {'name': 'PO', 'kind': 'poly', 'zBottomUm': 0.06, 'zTopUm': 0.2},
                       {'name': 'CO', 'kind': 'contact', 'lowerLayers': ['OD', 'PO'], 'upperLayer': 'M1', 'zBottomUm': 0.2, 'zTopUm': 1.0}]
    shapes = [synth.box('M1', -10, -10, -5, 200, net='A'), synth.box('M2', -10, -10, -5, 200, net='B')]
    for k in range(60):
        y = 3.0 * k
        shapes += [synth.box('OD', 0, y, 5, y + 1), synth.box('PO', 1, y - 0.3, 1.5, y + 1.3), synth.box('PO', 3, y - 0.3, 3.5, y + 1.3),
                   synth.box('CO', 0.3, y + 0.3, 0.6, y + 0.6), synth.box('CO', 4.3, y + 0.3, 4.6, y + 0.6),
                   synth.box('OD', 20, y, 25, y + 1), synth.box('PO', 21, y - 0.3, 21.5, y + 1.3)]
    s = Session(synth.layout(shapes), tech=tech)
    ix, out = s.ix, s.net_ix
    x = out.R[out.r_fill][:, 0]
    assert out.r_fill.any() and x.min() >= 20, ix.stats
    gates = ix.r_layer == ix.layer_id['PO']
    assert out.r_fill[gates & (ix.R[:, 0] >= 20)].all() and not out.r_fill[gates & (ix.R[:, 0] < 20)].any()


def test_a_question_about_fill():
    s = _session()
    quick = s.feature('rcprobe.quick', QuickQueries)
    got = quick.quick('A')
    entry, = [c for c in got['c']['couplings'] if c['netClass'] == 'floating']
    assert entry['net'] == fill.NAME and 'pieces' in entry['title'] and abs(entry['fF'] - got['c']['cFloatingFF']) < 1e-9
    assert len([c for c in quick.quick('A', top=1)['c']['couplings'] if c['netClass'] != 'floating']) == 1       # it takes nobody's place
    piece = int(s.net_ix.r_shape[np.nonzero(s.net_ix.r_fill)[0][0]])
    try:
        quick.quick(indices=[piece])
        assert False
    except ProbeError as error:
        assert error.code == 'RCP-E2001' and 'fill' in error.message
    whole = quick.quick(fill.NAME)
    assert whole['r']['ohm'] is None and whole['r']['note'] and whole['c']['cTotalFF'] > 0
    assert [w['code'] for w in s.capacitance(indices=[piece])['warnings']] == ['floating-metal']
    try:
        _session(floatingMetal='maybe').net_ix
        assert False
    except ProbeError as error:
        assert error.code == 'RCP-E4001'


def test_an_edit_among_fill():
    """A piece less, a wire where one was, and so few that they are nets again: like a layout opened for the first time."""
    s = _session()
    _table(s)
    wire = synth.box('M1', 0, -10, 7, -8, net='D')
    for lay in (_layout(skip=[('M1', 3, 0)]), _layout([wire], skip=[('M1', 0, 0), ('M1', 1, 0)]), _layout(n=2)):
        table._MEMORY.clear()
        new, fresh = s.reindex(copy.deepcopy(lay)), _session(copy.deepcopy(lay))
        assert new.net_ix.net_comps == fresh.net_ix.net_comps and np.array_equal(new.net_ix.r_fill, fresh.net_ix.r_fill)
        a, b = _table(new)['rows'], _table(fresh)['rows']
        assert [r['net'] for r in a] == [r['net'] for r in b]
        for x, y in zip(a, b):
            assert abs(x['cTotalFF'] - y['cTotalFF']) < 1e-9 * max(y['cTotalFF'], 1e-6), (x['net'], x['cTotalFF'], y['cTotalFF'])
        s = new


# ---------------------------------------------------------------------------- memory
class _Memory(object):
    """For the time of a test: how much may be used, how much is, and how many records are always kept."""

    def __init__(self, limit, used=0.0, room=0.0):
        self.now = limit, used, room

    def __enter__(self):
        self.was = memory.limit, memory.used, cap.ROOM
        limit, used, room = self.now
        memory.limit, memory.used, cap.ROOM = (lambda: limit), (lambda: used), room

    def __exit__(self, *error):
        memory.limit, memory.used, cap.ROOM = self.was


def test_records_that_do_not_fit_are_added_up_instead():
    s = _session(floatingMetal='separate')
    want = _table(s)
    kept = cap.model(s.net_ix)._kept
    assert kept and 'memory' not in want
    with _Memory(limit=1.5 * kept):
        s = _session(floatingMetal='separate')
        got = _table(s)
        assert cap.model(s.net_ix).sums is not None and got['memory']['reduced'] and got['memory']['message'] in got['notes']
        assert len(got['rows']) == len(want['rows'])
        rows = dict((r['net'], r) for r in got['rows'])
        for a, b in ((rows[b['net']], b) for b in want['rows']):
            for key in ('cTotalFF', 'cGroundFF', 'cSubstrateFF', 'cCouplingFF'):
                assert abs(a[key] - b[key]) < 1e-9 * max(b['cTotalFF'], 1e-9)
            assert abs(a['topAggressor']['fF'] - b['topAggressor']['fF']) < 1e-9 * b['cTotalFF']
        # places are still there for who asks for one net
        one = s.neighbours('A')
        assert abs(one['C_total'] - [r for r in want['rows'] if r['net'] == 'A'][0]['cTotalFF']) < 1e-9 and one['neighbours'][0]['strongest']['a']


def test_a_layout_that_does_not_fit_at_all_says_so():
    with _Memory(limit=1000.0, used=2000.0):
        s = _session()
        try:
            _table(s)
            assert False
        except ProbeError as error:
            assert error.code == 'RCP-E3001' and 'RCPROBE_MEMORY_MB' in error.message
        first = s.table()
        assert first['jobState'] == 'error' and first['error']['code'] == 'RCP-E3001' and first['pendingNets']
        assert s.table()['jobId'] == first['jobId']                       # asking for the rows does not start it over and over
    assert _table(s)['pendingNets'] == 0                                  # ``resume`` does


def test_the_limit():
    import os
    was = os.environ.pop('RCPROBE_MEMORY_MB', None)
    try:
        assert 0 < memory.limit() <= memory.LIMIT and memory.used() >= 0
        os.environ['RCPROBE_MEMORY_MB'] = '1234'
        assert memory.limit() == 1234 * memory.MB
        os.environ['RCPROBE_MEMORY_MB'] = 'much'
        assert memory.limit() <= memory.LIMIT
    finally:
        os.environ.pop('RCPROBE_MEMORY_MB', None)
        if was is not None:
            os.environ['RCPROBE_MEMORY_MB'] = was
