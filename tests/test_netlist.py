"""The experimental netlist export: totals, couplings, DC resistance and first moments of what it was made from."""
import os
import sys
import tempfile

import numpy as np

from rcprobe import api
from tests import synth

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
from dspf import Dspf  # noqa: E402


def _layout():
    """A: a 100 um line with a device at its far end and one half way; B beside its second half; both over a plane VSS."""
    sh = [synth.box('M2', 0, 0, 100, 1, 'A'), synth.box('M2', 50, 1.5, 100, 2.5, 'B'), synth.box('M1', -20, -20, 120, 22, 'VSS'),
          synth.box('M2', 99, 0, 101, 1, 'A', path='TOP/X1'), synth.box('M2', 49.5, 0, 50.5, 1, 'A', path='TOP/X2')]
    lay = synth.layout(sh, [synth.pin('A', 'M2', 0, 0, 1, 1), synth.pin('B', 'M2', 50, 1.5, 51, 2.5), synth.pin('VSS', 'M1', -20, -20, -19, -19)])
    lay['instances'] = [{'hierPath': 'TOP/X%d' % k, 'master': {'library': 'L', 'cell': 'dev', 'view': 'layout'}} for k in (1, 2)]
    return lay


def _read(text):
    fd, path = tempfile.mkstemp(prefix='rcprobe-dspf-', suffix='.dspf')
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write(text)
        return Dspf(path, ground='VSS')
    finally:
        os.remove(path)


def test_the_netlist_has_the_values_of_the_queries():
    s = api.open_layout(_layout(), tech=synth.tech(), options={'idealCells': ['dev']})
    d = _read(s.rc.netlist())
    total, pair = d.cap_summary()
    for net in ('A', 'B'):
        c = s.capacitance(net)
        assert abs(total[net] / c['C_total'] - 1) < 1e-4
        by = dict((r['net'], r['fF']) for r in c['byNet'])
        assert abs(pair[net]['VSS'] - by['VSS'] - by.get('substrate', 0.0)) < 1e-4 * c['C_total']
    assert abs(pair['A']['B'] / s.capacitance('A', to='B')['C_to'] - 1) < 1e-4
    # DC resistance between the pin and the far device
    assert len(d.inst_pins['A']) == 2 and d.ports['A'][0] < 1.0
    far = max(d.inst_pins['A'], key=lambda p: p[1])[0]
    want = s.resistance('A', terminals=[{'pin': 'A'}, {'device': 'TOP/X1'}])['R']
    assert abs(d.resistance('A', 'A', far) / want - 1) < 1e-3
    # first moments from the pin to the far end: every capacitance times the resistance it shares with the path. B is there on
    # the second half only: 3/4 of R C
    def moment(d, far, other):
        r = lambda a, b: d.resistance('A', a, b) if a != b else 0.0
        return sum(v * 1e15 * 0.5 * (r('A', far) + r('A', a) - r(far, a)) for x, y, v in d.C for a, b in ((x, y), (y, x))
                   if d.net_of(a) == 'A' and d.net_of(b) == other)
    assert abs(moment(d, far, 'B') / (0.75 * want * pair['A']['B']) - 1) < 0.02
    # alone over the plane the line is uniform: R C / 2
    lay = _layout()
    del lay['shapes'][1], lay['pins'][1]
    d = _read(api.open_layout(lay, tech=synth.tech(), options={'idealCells': ['dev']}).rc.netlist())
    assert abs(moment(d, far, 'VSS') / (0.5 * want * d.cap_summary()[0]['A']) - 1) < 0.02


def test_every_net_is_there_and_ground_can_be_chosen():
    lay = _layout()
    lay['shapes'].append(synth.box('M1', 200, 0, 210, 1, ''))                  # nothing is connected to it
    s = api.open_layout(lay, tech=synth.tech(), options={'idealCells': ['dev']})
    text = s.rc.netlist(ground='B')
    d = _read(text)
    assert set(d.nets) == {'A', 'VSS', '_s5'} and '*|GROUND_NET B' in text and text.rstrip().endswith('.ENDS')
    assert np.isfinite([v for _, _, v in d.R]).all() and all(v > 0 for _, _, v in d.R + d.C)
