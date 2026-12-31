"""Analytic resistance checks (synthetic geometry, textbook copper)."""
import numpy as np

from probecore.errors import Cancelled
from rcprobe import api, index as I, layout as L, rnet, tech as T, solver
from tests import synth

RS = 1.0 / (synth.SIGMA_CU * 0.2e-6)  # ohm/sq of a 0.2 um copper sheet


def run(shapes, terms, acc='coarse', **kw):
    lay = L.load_layout(synth.layout(shapes))
    tech = T.load_tech(synth.tech(), lay.layers_info)
    ix = I.Index(lay, tech)
    return rnet.resistance(ix, np.arange(len(ix.R)), terms, accuracy=acc, **kw)


def test_straight_line_exact():
    for acc in ('coarse', 'fine'):
        r = run([synth.box('M1', 0, 0, 100, 1)], [{'box': [0, 0, 0, 1], 'layer': 'M1'},
                                                  {'box': [100, 0, 100, 1], 'layer': 'M1'}], acc)
        assert abs(r['R'] / (100 * RS) - 1) < 1e-3, r['R']


def test_line_from_overlapping_slabs():
    # union of overlapping shapes with different widths: rho * L / (W t) per section
    sh = [synth.box('M1', -146, -209.56, -68.22, -209.16), synth.box('M1', -68.62, -209.76, -27, -208.96)]
    r = run(sh, [{'point': [-145.5, -209.36]}, {'point': [-28, -209.36]}])
    expected = (-68.62 + 145.5) / 0.4 + (-28 + 68.62) / 0.8
    assert abs(r['R'] / RS / expected - 1) < 0.03, (r['R'] / RS, expected)


def test_l_corner_squares():
    # arms 1 um wide; total = 9 + 9 straight squares + ~0.56 for the corner square
    for acc, tol in (('coarse', 0.25), ('fine', 0.12)):
        r = run([synth.box('M1', 0, 0, 10, 1), synth.box('M1', 9, 0, 10, 10)],
                [{'box': [0, 0, 0, 1], 'layer': 'M1'}, {'box': [9, 10, 10, 10], 'layer': 'M1'}], acc)
        corner = r['R'] / RS - 18.0
        assert abs(corner - 0.56) < tol, corner


def test_via_array_parallel():
    sh = [synth.box('M1', 0, 0, 10, 10), synth.box('M2', 0, 0, 10, 10)]
    for i in range(4):
        for j in range(4):
            sh.append(synth.box('V1', 4 + 0.4 * i, 4 + 0.4 * j, 4.2 + 0.4 * i, 4.2 + 0.4 * j))
    r = run(sh, [{'box': [0, 0, 10, 10], 'layer': 'M1'}, {'box': [0, 0, 10, 10], 'layer': 'M2'}])
    assert abs(r['R'] - 2.0 / 16) < 1e-6
    assert r['byVia'][0]['cuts'] == 16 and r['byVia'][0]['groups'] == 1


def test_port_matrix_is_consistent():
    r = run([synth.box('M1', 0, 0, 30, 1)], [{'box': [0, 0, 0, 1], 'layer': 'M1'},
                                             {'box': [10, 0, 10, 1], 'layer': 'M1'},
                                             {'box': [30, 0, 30, 1], 'layer': 'M1'}])
    m = np.array(r['matrix'])
    assert np.allclose(m, m.T)
    assert abs(m[0, 1] + m[1, 2] - m[0, 2]) / m[0, 2] < 0.02


def test_power_shares_sum_to_one():
    r = run([synth.box('M1', 0, 0, 10, 1), synth.box('M1', 9, 0, 10, 10)],
            [{'box': [0, 0, 0, 1], 'layer': 'M1'}, {'box': [9, 10, 10, 10], 'layer': 'M1'}])
    assert abs(sum(x['share'] for x in r['byLayer']) + sum(x['share'] for x in r['byVia']) - 1) < 1e-6
    assert len(r['maps']['shapeIndices']) == len(r['maps']['potentialOhm'])


def test_skin_effect_increases_resistance():
    # M2 is 0.4 um thick: at 200 GHz copper's skin depth (~0.15 um) is below t/2
    sh = [synth.box('M2', 0, 0, 100, 4)]
    r = run(sh, [{'box': [0, 0, 0, 4], 'layer': 'M2'}, {'box': [100, 0, 100, 4], 'layer': 'M2'}], freq_hz=2e11)
    assert r['R_ac'] > r['R'] * 1.05
    r = run(sh, [{'box': [0, 0, 0, 4], 'layer': 'M2'}, {'box': [100, 0, 100, 4], 'layer': 'M2'}], freq_hz=1e8)
    assert abs(r['R_ac'] / r['R'] - 1) < 1e-6


def test_numpy_backends_agree():
    rng = np.random.RandomState(0)
    nx, ny = 30, 20
    n = nx * ny
    idx = np.arange(n).reshape(ny, nx)
    i = np.concatenate([idx[:, :-1].ravel(), idx[:-1, :].ravel()])
    j = np.concatenate([idx[:, 1:].ravel(), idx[1:, :].ravel()])
    g = rng.uniform(0.01, 100, len(i))
    ports = [np.array([0]), np.array([n - 1]), np.array([n // 2])]
    ref = solver.solve_ports(n, i, j, g, ports, backend='numpy-dense')['Z']
    for be in ('numpy-elimination', 'numpy-pcg'):
        z = solver.solve_ports(n, i, j, g, ports, backend=be)['Z']
        assert np.abs(z - ref).max() / np.abs(ref).max() < 1e-6, be


def _wires(rng, pieces=12):
    """A net as meshes of wires are: long strips three cells wide, some of them joined, resistors over six decades, a few of them parallel."""
    i, j, n = [], [], 0
    for _ in range(pieces):
        idx = n + np.arange(3 * int(rng.randint(40, 120))).reshape(3, -1)
        i += [idx[:, :-1].ravel(), idx[:-1].ravel()]
        j += [idx[:, 1:].ravel(), idx[1:].ravel()]
        if n:
            i.append(rng.choice(idx.ravel(), 3))
            j.append(rng.randint(0, n, 3))
        n = int(idx.max()) + 1
    i, j = np.concatenate(i + [i[0][:7]]), np.concatenate(j + [j[0][:7]])
    return n, i, j, 10.0 ** rng.uniform(-3, 3, len(i))


def test_taking_nodes_out_is_exact():
    rng = np.random.RandomState(4)
    for case in range(4):
        n, i, j, g = _wires(rng)
        n, i, j, g = n + 5, np.append(i, [n, n + 1]), np.append(j, [n + 1, n + 2]), np.append(g, [1.0, 2.0])        # and a part that hangs on nothing
        ports = [np.array([3, 4]), np.array([n - 40]), np.array([n // 2]), np.array([n // 3])]
        want = solver.solve_ports(n, i, j, g, ports, backend='numpy-dense')
        said = []
        got = solver.solve_ports(n, i, j, g, ports, backend='numpy-elimination', report=said.append)
        assert len(said) > 5 and said == sorted(said) and 0 <= said[0] < 0.1 and 0.2 < said[-1] < 1
        assert np.abs(got['Z'] - want['Z']).max() < 1e-8 * np.abs(want['Z']).max()
        live = np.isfinite(want['potentials'])
        assert np.array_equal(live, np.isfinite(got['potentials'])) and np.abs(got['potentials'] - want['potentials'])[live].max() < 1e-8 * np.abs(want['Z']).max()
        # what goes in is lost in the resistors
        drop = got['potentials'][i] - got['potentials'][j]
        assert np.abs(np.nansum(g[:, None] * drop ** 2, axis=0) / np.diag(got['Z']) - 1).max() < 1e-9


def test_taking_nodes_out_given_a_matrix_or_a_wide_plate():
    rng = np.random.RandomState(5)
    idx = np.arange(60 * 60).reshape(60, 60)
    i, j = np.concatenate([idx[:, :-1].ravel(), idx[:-1].ravel()]), np.concatenate([idx[:, 1:].ravel(), idx[1:].ravel()])
    g, n = rng.uniform(0.1, 10, len(i)), idx.size
    leak = np.where(rng.uniform(size=n) < 0.01, 0.5, 0.0)
    rows, cols = np.concatenate([i, j, np.arange(n)]), np.concatenate([j, i, np.arange(n)])
    vals = np.concatenate([-g, -g, np.bincount(i, weights=g, minlength=n) + np.bincount(j, weights=g, minlength=n) + leak])
    rhs = rng.normal(size=(n, 3))
    was = solver.LARGEST, solver.WIDE
    try:
        for largest, wide in (was, (300, 12)):                          # dense in the end; or what is left goes to conjugate gradients
            solver.LARGEST, solver.WIDE = largest, wide
            x = solver._band_solve(n, rows, cols, vals, rhs)
            left = np.stack([np.bincount(rows, weights=vals * x[cols, k], minlength=n) for k in range(3)], axis=1) - rhs
            assert np.abs(left).max() < 1e-6 * np.abs(rhs).max()
    finally:
        solver.LARGEST, solver.WIDE = was
    asked = []
    try:
        solver._band_solve(n, rows, cols, vals, rhs, cancelled=lambda: asked.append(1) or len(asked) > 3)
        assert False
    except Cancelled:
        assert len(asked) == 4


def _diag_strip_R(length, sep, acc):
    import math
    s = math.sqrt(0.5)
    b = (length * s, length * s)
    poly = [(s * 0.5, -s * 0.5), (b[0] + s * 0.5, b[1] - s * 0.5), (b[0] - s * 0.5, b[1] + s * 0.5), (-s * 0.5, s * 0.5)]
    c = length / 2.0
    p1 = [(c - sep / 2) * s, (c - sep / 2) * s]
    p2 = [(c + sep / 2) * s, (c + sep / 2) * s]
    return run([synth.poly('M1', poly)], [{'point': p1}, {'point': p2}], acc)['R'] / RS


def test_45_degree_strip_per_length():
    # the difference between two separations removes the terminal end effects:
    # exactly 20 squares of a 1 um wide strip at 45 degrees
    for acc, tol in (('coarse', 0.04), ('fine', 0.02)):
        d = _diag_strip_R(60, 30, acc) - _diag_strip_R(60, 10, acc)
        assert abs(d / 20.0 - 1) < tol, (acc, d)


def test_thick_octagonal_c_ring_stays_connected():
    """Both stepped sides of a wide 45-degree band give slab edges that differ in the last digits;
    they must still meet (regression: the mesh fell apart into five pieces)."""
    pts = [[-16.655, -92.5], [-38.315, -92.5], [-92.5, -38.315], [-92.5, 38.315], [-38.315, 92.5],
           [-16.655, 92.5], [-16.655, 81.0], [-33.555, 81.0], [-81.0, 33.555], [-81.0, -33.555],
           [-33.555, -81.0], [-16.655, -81.0]]
    s = api.open_layout(synth.layout([synth.poly('M1', pts)]), tech=synth.tech())
    r = s.resistance(indices=[0], terminals=[{'box': [-16.655, -92.5, -16.655, -81.0]},
                                             {'box': [-16.655, 81.0, -16.655, 92.5]}])
    # centre line 254.2 um long, 11.5 um wide
    expect = RS * 254.2 / 11.5
    assert abs(r['R'] / expect - 1) < 0.03, (r['R'], expect)


def _line_ohm(tech, width, spacing=None, length=200.0):
    shapes = [synth.box('M1', 0, 0, length, width, 'A')]
    if spacing is not None:
        shapes += [synth.box('M1', 0, width + spacing, length, 2 * width + spacing, 'B'), synth.box('M1', 0, -width - spacing, length, -spacing, 'C')]
    pins = [synth.pin('P', 'M1', 0, 0, width, width), synth.pin('Q', 'M1', length - width, 0, length, width)]
    for p in pins:
        p['net'] = 'A'
    s = api.open_layout(synth.layout(shapes, pins), tech=tech)
    return s.resistance('A', terminals=[{'pin': 'P'}, {'pin': 'Q'}])['R'] * width / (length - 2 * width)


def test_actual_width_resistivity_and_thickness_of_lines():
    """Tables over drawn width and spacing: a line alone comes out wider and thicker than one in a row of them."""
    table = lambda *values: {'widthsUm': [0.1, 1.0], 'spacingsUm': [0.1, 1.0], 'values': list(values)}
    tech = synth.tech()
    tech['layers'][0].update(rhoVsWidth=[[0.1, 0.028], [1.0, 0.02]], widthBiasUm=table(0.03, 0.06, 0.0, -0.05),
                             rhoVsWidthSpacing=table(0.03, 0.028, 0.02, 0.02), thicknessVsWidthSpacing=table(1.0, 1.05, 0.9, 0.95))
    t = 0.2
    for width, spacing, want in ((0.1, None, 0.028 / (t * 1.05) * 0.1 / 0.16), (0.1, 0.1, 0.03 / t * 0.1 / 0.13),
                                 (1.0, None, 0.02 / (t * 0.95) / 0.95), (1.0, 0.1, 0.02 / (t * 0.9)), (0.1, 5.0, 0.028 / (t * 1.05) * 0.1 / 0.16)):
        got = _line_ohm(tech, width, spacing)
        assert abs(got / want - 1) < 1e-2, (width, spacing, got, want)
    # a neighbour on one side only: each side has its own
    s = api.open_layout(synth.layout([synth.box('M1', 0, 0, 200, 0.1, 'A'), synth.box('M1', 0, 0.2, 200, 0.3, 'B')],
                                     [dict(synth.pin(n, 'M1', x, 0, x + 0.1, 0.1), net='A') for n, x in (('P', 0), ('Q', 199.9))]), tech=tech)
    got = s.resistance('A', terminals=[{'pin': 'P'}, {'pin': 'Q'}])['R'] * 0.1 / 199.8
    want = 0.029 / (t * 1.025) * 0.1 / 0.145
    assert abs(got / want - 1) < 2e-3
    # a plate that is meshed in several pieces: where the metal goes on there is no edge
    layer = T.load_tech(tech).layer('M1')
    rs = lambda *sides: float(layer.wire_resistance([1.0], [np.array([v]) for v in sides])[0])
    assert abs(rs(np.inf, np.inf) / rs(0.0, np.inf) - 0.975 / 0.95) < 1e-9 and rs(0.0, 0.0) < rs(0.0, np.inf)


def test_a_contact_has_the_resistance_of_what_it_lands_on():
    tech = synth.tech(rcut=2.0)
    tech['layers'][1].update(lowerLayer=['M1', 'P'], resistancePerCutByLowerOhm={'P': 9.0})
    tech['layers'].append({'name': 'P', 'kind': 'poly', 'zBottomUm': 0.7, 'zTopUm': 0.9, 'sheetResistanceOhmSq': 1e-3})
    tech['layers'][0]['conductivitySPerM'] = tech['layers'][2]['conductivitySPerM'] = 1e12
    for layer, want in (('M1', 1.0), ('P', 4.5)):
        shapes = [synth.box(layer, 0, 0, 2, 1, 'A'), synth.box('M2', 0, 0, 2, 1, 'A')] + [synth.box('V1', x, 0.45, x + 0.1, 0.55, 'A') for x in (0.8, 1.1)]
        s = api.open_layout(synth.layout(shapes), tech=tech)
        got = s.resistance('A', terminals=[{'box': [0, 0, 2, 1], 'layer': layer}, {'box': [0, 0, 2, 1], 'layer': 'M2'}])['R']
        assert abs(got / want - 1) < 0.02, (layer, got)
