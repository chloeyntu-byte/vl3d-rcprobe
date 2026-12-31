"""One net at once (rcprobe/quick.py), the names of the schematic (probecore/aliases.py), one table row without the table."""
import copy

from probecore.aliases import aliases
from probecore.errors import ProbeError
from probecore.packs import load_pack
from rcprobe import api
from rcprobe.queries import RcQueries
from rcprobe.quick import QuickQueries, net_names, net_row, table_state
from tests import synth


def raises(code, fn, *args):
    try:
        fn(*args)
    except ProbeError as error:
        assert error.code == code, error.code
        return
    raise AssertionError('no %s' % code)


def _layout():
    """A wire A with neighbours B (close) and C (far), and D, far from everything."""
    shapes = [synth.box('M1', 0, 0, 100, 1, net='A'), synth.box('M1', 0, 1.3, 100, 2.3, net='B'),
              synth.box('M1', 0, -3, 100, -2, net='C'), synth.box('M1', 0, 200, 100, 201, net='D'),
              synth.box('M1', 0, 202, 100, 203, net='E')]
    pins = [synth.pin('A', 'M1', 0, 0, 1, 1), synth.pin('A_FAR', 'M1', 99, 0, 100, 1), synth.pin('A_MID', 'M1', 50, 0, 51, 1),
            synth.pin('D', 'M1', 0, 200, 1, 201), synth.pin('D2', 'M1', 99, 200, 100, 201)]
    for p in pins:
        p['net'] = p['name'].split('_')[0][0]
    return synth.layout(shapes, pins=pins)


def _quick(session):
    return session.feature('rcprobe.quick', QuickQueries)


def test_quick_is_what_the_other_queries_say():
    s = api.open_layout(_layout(), tech=synth.tech())
    got = _quick(s).quick('A', top=2)
    whole = s.capacitance('A')
    assert abs(got['c']['cTotalFF'] - whole['C_total']) < 1e-9 * whole['C_total']
    near = [n for n in s.neighbours('A', top=9)['neighbours'] if n['net'] != 'substrate']
    assert [(r['net'], r['fF']) for r in got['c']['couplings']] == [(n['net'], n['fF']) for n in near[:2]]
    assert got['c']['couplings'][0]['net'] == 'B' and got['c']['couplings'][0]['mechanism'] == 'lateral'
    assert len(got['c']['couplings']) == 2 and got['c']['neighbourCount'] == len(near)
    paths = got['r']['paths']
    assert [p['to']['label'] for p in paths] == ['A_FAR', 'A_MID'] and paths[0]['from']['label'] == 'A'
    want = s.resistance('A', terminals=[{'pin': 'A'}, {'pin': 'A_FAR'}], maps=False)['R']
    assert abs(paths[0]['ohm'] - want) < 1e-6 * want and paths[0]['layers'][0]['layer'] == 'M1'
    assert got['through'] == [] and got['joint'] == []


def test_quick_starts_no_table_and_a_part_alone_is_possible():
    s = api.open_layout(_layout(), tech=synth.tech())
    got = _quick(s).quick(indices=[0], parts=('c',))
    assert got['net'] == 'A' and 'r' not in got
    rc = s.feature('rcprobe', RcQueries)
    assert rc._tables == {} and table_state(rc) == {'state': 'none'}
    row = net_row(rc, 'A')['row']
    assert abs(row['cTotalFF'] - got['c']['cTotalFF']) < 1e-9 * row['cTotalFF'] and row['rPinToPinOhm'] > 0
    assert table_state(rc) == {'state': 'none'}, 'one row is no extraction'
    raises('RCP-E2001', net_row, rc, 'NOPE')
    s.table('nets', wait=True)
    assert table_state(rc)['state'] == 'done'


def test_after_an_edit_only_what_it_can_have_changed_is_computed():
    first = _layout()
    s = api.open_layout(first, tech=synth.tech())
    _quick(s).quick('A')
    _quick(s).quick('D')
    edited = copy.deepcopy(first)
    edited['shapes'].insert(0, synth.box('M1', 40, 2.6, 60, 3.6, net='F'))       # beside B, near A; every number moves by one
    now = s.reindex(edited)
    fresh = _quick(api.open_layout(edited, tech=synth.tech()))
    assert now.change is not None
    for net, taken in (('A', False), ('D', True)):
        got, want = _quick(now).quick(net), fresh.quick(net)
        assert bool(got['c'].get('takenOver')) == taken, net
        assert got['shapeIndices'] == want['shapeIndices'] and got['c']['maps'] == want['c']['maps']
        assert got['c']['couplings'] == want['c']['couplings']
        assert abs(got['r']['ohm'] - want['r']['ohm']) < 1e-9


def test_names_of_the_schematic():
    s = api.open_layout(_layout(), tech=synth.tech())
    table = aliases(s)
    table.set('map', [{'shape': 3, 'name': 'X/TAIL'}, {'net': 'B', 'names': ['B', 'BIAS']}, {'shape': 999, 'name': 'GONE'}])
    assert table.table()['nets'] == {'D': ['X/TAIL'], 'B': ['B', 'BIAS']}
    assert [table.resolve(n) for n in ('x/tail', 'BIAS', 'a', 'NOPE')] == ['D', 'B', 'A', 'NOPE']
    rows = dict((r['net'], r['names']) for r in net_names(s)['nets'])
    assert rows['D'] == ['X/TAIL'] and rows['A'] == []
    edited = _layout()
    edited['shapes'].insert(0, synth.box('M1', 0, 300, 9, 301, net='F'))
    now = s.reindex(edited)
    mine = aliases(now)                                      # taken over with its first use
    table.set('map', [])
    assert mine.table()['nets'] == {'D': ['X/TAIL'], 'B': ['B', 'BIAS']}, 'the shapes have other numbers now'
    assert table.table()['nets'] == {}
    raises('RCP-E4001', table.set, 'map', [{'name': 'X'}])


def test_metal_without_a_name_and_nets_known_by_a_pin_only():
    layout = _layout()
    layout['shapes'] += [synth.box('M2', 150, 0, 160, 80, path='TOP/RING'), synth.box('PINS', 98, 0.2, 99, 0.8, net='A'), synth.box('PINS', 500, 0, 501, 1, net='B')]
    s = api.open_layout(layout, tech=synth.tech())
    ring, pin, stray = 5, 6, 7
    got = _quick(s).quick(indices=[ring])
    assert got['net'] == '_s5' and got['title'] == 'unnamed M2 in TOP/RING', got['title']
    assert [p['to']['label'] for p in got['r']['paths']] == ['other end (M2)']
    sheet = 1.0 / (synth.SIGMA_CU * 0.4e-6)
    assert abs(got['r']['ohm'] - 7.5 * sheet) < 0.1 * 7.5 * sheet, got['r']['ohm']       # 80 x 10 um, less a little at each end
    assert _quick(s).quick(indices=[0], parts=())['title'] is None
    # a pin figure on a layer of its own: by the net's name, else by the metal under it
    assert _quick(s).quick(indices=[stray], names=['b'], parts=())['net'] == 'B'
    assert _quick(s).quick(indices=[pin], parts=())['net'] == 'A'
    raises('RCP-E2001', lambda: _quick(s).quick(indices=[stray], parts=()))


def test_one_end_point_leads_to_the_far_end():
    layout = _layout()
    layout['pins'] = [p for p in layout['pins'] if p['name'] != 'D2']
    r = _quick(api.open_layout(layout, tech=synth.tech())).quick('D', parts=('r',))['r']
    assert [(p['from']['label'], p['to']['label']) for p in r['paths']] == [('D', 'far end (M1)')] and r['ohm'] > 0


def test_routes():
    pack = load_pack('rcprobe')
    assert pack.available, pack.error
    for method, path in (('POST', '/quick'), ('POST', '/net-names'), ('POST', '/net-row'), ('GET', '/table-state'), ('GET', '/aliases'), ('POST', '/aliases')):
        assert pack.routes.find(method, path)[0] is not None, path
