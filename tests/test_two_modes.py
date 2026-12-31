"""One net at once (``quick``) and the extraction of everything (table, netlist) are the same numbers."""
import copy
import os
import random
import sys
import tempfile

from rcprobe import api
from rcprobe.queries import RcQueries
from rcprobe.quick import QuickQueries
from tests import synth

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
from dspf import Dspf  # noqa: E402

OPTIONS = {'idealCells': ['dev']}
NEAR = 1e-9


def _layout():
    """Nine nets that turn from M1 to M2 at uneven distances over a plane, with two devices on each and one bare corner."""
    rnd = random.Random(5)
    shapes, pins, instances = [synth.box('M1', -5, -40, 160, -12, 'VSS')], [synth.pin('VSS', 'M1', -5, -40, -4, -39)], []
    y = 0.0
    for k in range(9):
        net, x, w = 'N%d' % k, 40.0 + 9 * k, rnd.choice([0.4, 0.6, 1.0])
        shapes += [synth.box('M1', 0, y, x + 1, y + w, net), synth.box('V1', x + 0.3, y, x + 0.7, y + 0.4, net),
                   synth.box('M2', x, -30, x + 1, y + w, net)]
        pins.append(synth.pin(net, 'M1', 0, y, 0.4, y + 0.4))
        for j, (layer, bx) in enumerate((('M2', (x, -30, x + 1, -29)), ('M1', (0.5 * x, y, 0.5 * x + 0.5, y + w)))):
            path = 'TOP/X%d%d' % (k, j)
            shapes.append(synth.box(layer, *bx, net=net, path=path))
            instances.append({'hierPath': path, 'master': {'library': 'L', 'cell': 'dev', 'view': 'layout'}})
        y += w + rnd.choice([0.4, 0.5, 1.5])
    lay = synth.layout(shapes, pins)
    lay['instances'] = instances
    return lay


def _edited(lay):
    """Another wire between two of them, and one wire longer."""
    out = copy.deepcopy(lay)
    out['shapes'].insert(3, synth.box('M2', 60, -30, 60.6, 10, 'NEW'))
    last = [s for s in out['shapes'] if s['net'] == 'N7' and s['layer'] == 'M2'][0]
    last.update(synth.box('M2', last['bbox']['min'][0], -34, last['bbox']['max'][0], last['bbox']['max'][1], 'N7'))
    return out


def _netlist(session):
    fd, path = tempfile.mkstemp(prefix='rcprobe-dspf-', suffix='.dspf')
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write(session.rc.netlist(ground='VSS'))
        return Dspf(path, ground='VSS')
    finally:
        os.remove(path)


def _same(full, session, nets):
    """``session`` is asked for one net at a time, ``full`` for all of them."""
    rows = dict((r['net'], r) for r in full.table('nets', wait=True, page_size=100)['rows'])
    pairs = {}
    for r in full.table('couplings', wait=True, page_size=100000)['rows']:
        pairs.setdefault(r['netA'], {})[r['netB']] = r['fF']
        pairs.setdefault(r['netB'], {})[r['netA']] = r['fF']
    netlist = _netlist(full)
    total, _ = netlist.cap_summary()
    quick = session.feature('rcprobe.quick', QuickQueries)
    for net in nets:
        got, row = quick.quick(net), rows[net]
        for key in ('cTotalFF', 'cSubstrateFF', 'cGroundFF', 'cCouplingFF'):
            assert abs(got['c'][key] - row[key]) <= NEAR * row['cTotalFF'], (net, key)
        near = sorted(pairs[net].items(), key=lambda kv: -kv[1])[:5]
        mine = got['c']['couplings'][:len(near)]                         # the table leaves out what is next to nothing
        assert len(near) >= 2 and [c['net'] for c in mine] == [n for n, _ in near], net
        assert all(abs(c['fF'] - v) <= NEAR * row['cTotalFF'] for c, (_, v) in zip(mine, near)), net
        if net == 'VSS':
            continue
        assert abs(total[net] / row['cTotalFF'] - 1) < 1e-3, net
        # the same paths in the netlist: from the pin to its two devices, the farther one first
        ohm = sorted((netlist.resistance(net, net, p[0]) for p in netlist.inst_pins[net]), reverse=True)
        paths = got['r']['paths']
        assert len(ohm) == len(paths) == 2 and paths[0]['from']['label'] == net, net
        assert all(abs(a / p['ohm'] - 1) < 1e-3 for a, p in zip(ohm, paths)), (net, ohm)


def test_a_net_alone_has_the_numbers_of_the_extraction():
    lay = _layout()
    one = lambda: api.open_layout(copy.deepcopy(lay), tech=synth.tech(), options=OPTIONS)
    session = one()
    _same(one(), session, ['N4', 'N0', 'VSS', 'N8', 'N5'])
    assert session.feature('rcprobe', RcQueries)._tables == {}, 'asked for alone, without the extraction'


def test_and_after_an_edit():
    lay = _layout()
    session = api.open_layout(lay, tech=synth.tech(), options=OPTIONS)
    quick = session.feature('rcprobe.quick', QuickQueries)
    for net in ('N0', 'N7'):
        quick.quick(net)
    edited = _edited(lay)
    now = session.reindex(copy.deepcopy(edited))
    assert now.change is not None
    _same(api.open_layout(edited, tech=synth.tech(), options=OPTIONS), now, ['N0', 'N7', 'N3'])
