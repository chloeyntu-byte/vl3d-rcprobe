"""Analytic capacitance checks against parallel-plate theory and the 2-D field solver."""
import numpy as np

from probecore.errors import ProbeError
from rcprobe import api, cap, index as I, layout as L, tech as T
from rcprobe.session import Session
from rcprobe.tech import EPS0_F_PER_UM
from tests import synth
from tests.harness import Skip

EPS = 3.9
EF = EPS0_F_PER_UM * EPS * 1e15  # fF per um (per unit eps0*epsr)


def mk(shapes):
    lay = L.load_layout(synth.layout(shapes))
    tech = T.load_tech(synth.tech(), lay.layers_info)
    return I.Index(lay, tech)


# 2-D field-solver references (rcprobe.field2d, eps0 units per unit length), used when
# scipy is unavailable: isolated line w=1, t=0.2, h=1; two such lines at spacing s.
REF_LINE = 3.2839214427888264
REF_TWO = {0.2: (2.351705997305401, 2.5624449515202405), 0.5: (2.4994591831181676, 1.4080521067665017),
           1.0: (2.6933369600001855, 0.8253479642757595), 2.0: (2.9605534851384285, 0.4021444350261499)}


def _field():
    try:
        import scipy  # noqa: F401
    except ImportError:
        raise Skip('field solver reference needs scipy')
    from rcprobe import field2d
    return field2d


def test_parallel_plate_area_term_exact():
    ix = mk([synth.box('M2', 0, 0, 100, 100, net='A'), synth.box('M1', 0, 0, 100, 100, net='B')])
    r = cap.capacitance(ix, ix.comp_rects(ix.net_comps['A']), to='B')
    area = EF * 1e4 / 0.8
    assert abs(r['byMechanism']['area'] - area) / area < 1e-9
    assert 0 < r['C_total'] - area < 0.08 * area        # fringe of a 100 um plate is a few %


def test_field_solver_reference_values():
    F = _field()
    assert abs(F.line_capacitance(1, 0.2, 1.0) / REF_LINE - 1) < 1e-6
    assert abs(F.two_lines(1, 0.2, 1.0, 0.5)[1] / REF_TWO[0.5][1] - 1) < 1e-6


def test_field_solver_vs_closed_forms():
    F = _field()
    # isolated line over a plane: Sakurai-Tamaru (1983), quoted accuracy ~6 %
    for w, t, h in ((1, 1, 1), (2, 0.5, 1), (1, 0.5, 2)):
        c = F.line_capacitance(w, t, h)
        sak = 1.15 * w / h + 2.80 * (t / h) ** 0.222
        assert abs(sak / c - 1) < 0.06, (w, t, h, c, sak)
    # coupling of two lines: Chern et al. (1992) closed form
    w = t = h = s = 1.0
    cg, cc = F.two_lines(w, t, h, s)
    chern = (1.144 * (t / s) * (h / (h + 2.059 * s)) ** 0.0944 + 0.7428 * (w / (w + 1.592 * s)) ** 1.144
             + 1.158 * (w / (w + 1.874 * s)) ** 0.1612 * (h / (h + 0.9801 * s)) ** 1.179)
    assert abs(cc / chern - 1) < 0.05, (cc, chern)


def test_isolated_line_vs_field_solver():
    ix = mk([synth.box('M1', 0, 0, 100, 1, net='A')])
    r = cap.capacitance(ix, ix.comp_rects(ix.net_comps['A']))
    ref = REF_LINE * EF * 100
    assert abs(r['C_total'] / ref - 1) < 0.10, (r['C_total'], ref)


def test_two_lines_coupling_vs_field_solver():
    for s in (0.2, 0.5, 1.0, 2.0):
        ix = mk([synth.box('M1', 0, 0, 100, 1, net='A'), synth.box('M1', 0, 1 + s, 100, 2 + s, net='B')])
        r = cap.capacitance(ix, ix.comp_rects(ix.net_comps['A']), to='B')
        cg, cc = REF_TWO[s]
        assert abs(r['C_to'] / (cc * EF * 100) - 1) < 0.15, (s, r['C_to'], cc * EF * 100)
        assert abs(r['C_total'] / ((cg + cc) * EF * 100) - 1) < 0.10


def test_shielding_by_nearer_conductor():
    # B (M1) fully covered by grounded G on... a plate between A (M2) and substrate
    ix = mk([synth.box('M2', 0, 0, 50, 50, net='A'), synth.box('M1', 0, 0, 50, 50, net='G')])
    r = cap.capacitance(ix, ix.comp_rects(ix.net_comps['A']))
    by = dict((x['net'], x['fF']) for x in r['byNet'])
    assert by['G'] > 10 * by.get('substrate', 0.0)


def test_self_stack_is_not_double_counted():
    # a via-stacked pillar behaves like one tall conductor, not two separate ones
    one = mk([synth.box('M2', 0, 0, 2, 2, net='A')])
    c1 = cap.capacitance(one, one.comp_rects(one.net_comps['A']))['C_total']
    sh = [synth.box('M2', 0, 0, 2, 2, net='A'), synth.box('M1', 0, 0, 2, 2, net='A'),
          synth.box('V1', 0.9, 0.9, 1.1, 1.1, net='A')]
    two = mk(sh)
    c2 = cap.capacitance(two, two.comp_rects(two.net_comps['A']))['C_total']
    assert c2 < 1.6 * c1, (c1, c2)


def test_the_edges_stand_where_they_are_on_silicon():
    # lines that come out 0.1 um wider than drawn: the capacitances of a layout drawn that wide (parallel-plate part included)
    def pair(half, bias=None):
        doc = synth.tech()
        doc['layers'][0]['widthBiasUm'] = bias
        lay = L.load_layout(synth.layout([synth.box('M1', -half, 0, 0.3 + half, 200, net='A'), synth.box('M1', 0.6 - half, 0, 0.9 + half, 200, net='B')]))
        ix = I.Index(lay, T.load_tech(doc, lay.layers_info))
        r = cap.capacitance(ix, ix.comp_rects(ix.net_comps['A']), to='B')
        return r['C_total'], r['C_to']
    drawn, wide, table = pair(0.0), pair(0.05), {'widthsUm': [0.1, 1.0], 'spacingsUm': [0.1, 1.0], 'values': [[0.1, 0.1], [0.1, 0.1]]}
    assert wide[1] > 1.2 * drawn[1]
    for bias in (0.1, table):
        got = pair(0.0, bias)
        assert abs(got[0] / wide[0] - 1) < 0.02 and abs(got[1] / wide[1] - 1) < 0.02, (got, wide)


def test_above_a_declared_stack_is_air_unless_the_technology_says_otherwise():
    def total(**more):
        doc = dict(synth.tech(dielectrics=[{'name': 'D', 'zBottomUm': 0.0, 'zTopUm': 1.3, 'epsilonR': 3.9}]), **more)
        lay = L.load_layout(synth.layout([synth.box('M1', 0, 0, 100, 1, net='A')]))
        ix = I.Index(lay, T.load_tech(doc, lay.layers_info))
        return cap.capacitance(ix, ix.comp_rects(ix.net_comps['A']))['C_total']
    everywhere = total(backgroundEpsilonR=3.9)
    assert abs(everywhere / (REF_LINE * EF * 100) - 1) < 0.1
    assert 0.6 < total() / everywhere < 0.95


def _transistor(contacts, **options):
    """A gate G over an active area: its left side carries S with contacts, the right one nothing."""
    doc = synth.tech(m1=(0.9, 1.1))
    doc['layers'] += [
        {'name': 'OD', 'kind': 'diffusion', 'zBottomUm': 0.0, 'zTopUm': 0.3, 'sheetResistanceOhmSq': 10.0, 'cutBy': ['PO']},
        {'name': 'PO', 'kind': 'poly', 'zBottomUm': 0.32, 'zTopUm': 0.45, 'sheetResistanceOhmSq': 10.0},
        {'name': 'CO', 'kind': 'contact', 'lowerLayer': ['OD', 'PO'], 'upperLayer': 'M1', 'resistancePerCutOhm': 20.0}]
    shapes = [synth.box('OD', 0, 0, 1.0, 4), synth.box('PO', 0.45, -0.3, 0.55, 4.3, 'G')] + \
        [synth.box('CO', 0.25, 0.1 + 0.4 * k, 0.35, 0.2 + 0.4 * k) for k in range(contacts)] + \
        [synth.box('M1', 0.2, 0, 0.36, 4, 'S')] * bool(contacts)
    lay = L.load_layout(synth.layout(shapes))
    ix = I.Index(lay, T.load_tech(doc, lay.layers_info), options)
    r = cap.capacitance(ix, ix.comp_rects(ix.net_comps['G']))
    return ix, dict((x['net'], x['fF']) for x in r['byNet']), r['byLayerPair']


def test_a_gate_has_its_contacts_but_not_its_diffusion():
    ix, by, pairs = _transistor(10, contactCoupling='none')
    # source and drain are cut from one shape: two pieces, two names
    assert sorted(n for n in ix.net_comps if n.startswith('_s')) == ['_s0']
    ix0, by0, _ = _transistor(0)
    assert sorted(n for n in ix0.net_comps if n.startswith('_s')) == ['_s0', '_s0_2'] and not set(by0) & set(ix0.net_comps)
    assert not any('OD' in (p['layer'], p['other']) for p in pairs)
    got = {}
    for n in (5, 10):
        _, with_, pairs = _transistor(n)
        got[n] = with_['S'] - by['S']
        assert [p['mechanism'] for p in pairs if p['other'] == 'OD'] == ['lateral']
    # ten contacts of 0.1 um at 0.1 um from the gate: between the bare plate to the side wall and a closed wall as high as M1
    plate = EF * 10 * 0.1 * (0.13 / 0.1)
    assert plate < got[10] < 5 * plate and abs(got[10] / got[5] - 2) < 1e-6


def test_a_long_edge_is_sampled_for_every_net_under_it():
    """An average over a long edge needs few samples; many small nets beside one need theirs, each."""
    shapes = [synth.box('M2', 0, 0, 240, 1, net='LONG')] + [synth.box('M1', 3 * k, 1.2, 3 * k + 1, 2.2, net='N%d' % k) for k in range(80)]
    by = dict((r['net'], r['fF']) for r in api.open_layout(synth.layout(shapes), tech=synth.tech()).capacitance('LONG')['byNet'])
    values = np.array([by['N%d' % k] for k in range(1, 79)])
    assert np.abs(values / np.median(values) - 1).mean() < 0.4


def test_the_convention_of_rule_based_extractors():
    """A plate over the fingers of its own capacitor and a line far away: what counts for whom."""
    shapes = synth.capacitor(0.0, 0.0, 'TOP/C1', fingers=20, length=6.0) + [
        synth.box('M1', -1.0, 0.0, 0.0, 0.2), synth.box('M1', -1.0, -1.0, -0.8, 0.0), synth.box('V1', -0.95, -0.9, -0.85, -0.8),
        synth.box('M2', -1.0, -1.0, 5.0, 7.0), synth.box('M2', 10.0, -1.0, 10.5, 7.0), synth.box('M2', 12.0, -1.0, 12.5, 7.0)]
    lay = synth.layout(shapes, labels=[{'text': n, 'layer': 'M2', 'x': x, 'y': 3.0, 'hierPath': 'TOP'} for n, x in (('A', 2.0), ('B', 10.2), ('C', 12.2))])
    lay['instances'] = [synth.instance('TOP/C1', 'mom_1')]

    def caps(tech=synth.tech(), **options):
        s = Session(lay, tech=tech, options=dict(options, idealCells=['mom*']))
        return dict((n, s.capacitance(net=n)) for n in 'ABC')
    to = lambda c, n: sum(r['fF'] for r in c['byNet'] if r['net'] == n)
    physical, signoff = caps(), caps(convention='signoff')
    # ten fingers of A's own net below its plate are ground now, those of the other one were before
    more, area = signoff['A']['C_total'] - physical['A']['C_total'], 10 * 0.1 * 6.0 * EF / 0.8
    assert 0.8 * area < more < 1.2 * area, (more, area)
    assert signoff['B']['byNet'] == physical['B']['byNet']
    # thick metal high up: the plate is 5 um from B, B is 1.5 um from C
    high = synth.tech(m2=(6.0, 9.0))
    physical, signoff = caps(high), caps(high, convention='signoff')
    assert to(physical['A'], 'B') > 0.01 and to(signoff['A'], 'B') == 0 == to(signoff['B'], 'A')
    assert abs(to(signoff['B'], 'C') / to(physical['B'], 'C') - 1) < 1e-9
    try:
        caps(convention='other')
    except ProbeError as error:
        assert error.code == 'RCP-E4001'
    else:
        raise AssertionError('an unknown convention was taken')
