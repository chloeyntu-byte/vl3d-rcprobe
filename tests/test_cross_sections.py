"""The capacitance rules against 2-D field solutions of long parallel conductors, one mechanism at a time.

The stack is made up. The references come from a finite-volume solution of the cross-section in its layered dielectric on
a grid with 12 cells across the smallest feature, in fF per um of length. ``C``: what the net A has to every other
conductor (S: the substrate)."""
from rcprobe import api
from tests import synth

TECH = {
    'schema': 'rcprobe.tech.v1', 'name': 'three metals', 'substrate': {'zTopUm': 0.0},
    'layers': [{'name': 'M%d' % (k + 1), 'kind': 'metal', 'zBottomUm': b, 'zTopUm': t, 'conductivitySPerM': 4e7}
               for k, (b, t) in enumerate(((0.5, 0.7), (1.0, 1.25), (1.6, 2.2)))] +
              [{'name': 'V%d' % k, 'kind': 'via', 'lowerLayer': 'M%d' % k, 'upperLayer': 'M%d' % (k + 1), 'resistancePerCutOhm': 1.0}
               for k in (1, 2)],
    'dielectrics': [{'zBottomUm': 0.0, 'zTopUm': 0.7, 'epsilonR': 4.0}, {'zBottomUm': 0.7, 'zTopUm': 1.25, 'epsilonR': 3.0},
                    {'zBottomUm': 1.25, 'zTopUm': 3.0, 'epsilonR': 4.2}]}
LENGTH = 200.0
STACK = [('M1', 0, 0.4, 'A'), ('M2', 0, 0.4, 'A'), ('M3', 0, 0.4, 'A')]
# what: (conductors as (layer, x0, x1, net), field solution)
CASES = {
    'a line': ([('M2', 0, 0.3, 'A')], {'S': 0.0741}),
    'a line over a plane': ([('M2', 0, 0.3, 'A'), ('M1', -15, 15, 'B')], {'B': 0.1099, 'S': 0.0005}),
    'a line between planes': ([('M2', 0, 0.3, 'A'), ('M1', -15, 15, 'B'), ('M3', -15, 15, 'C')], {'B': 0.0695, 'C': 0.0834}),
    'a strip beside and below: takes a part, the substrate keeps the rest': (
        [('M2', 0, 0.3, 'A'), ('M1', 0.5, 0.9, 'B')], {'B': 0.0370, 'S': 0.0497}),
    'a plane that starts beside the line': ([('M2', 0, 0.3, 'A'), ('M1', 0.4, 15, 'B')], {'B': 0.0573, 'S': 0.0335}),
    'a plane that ends under the line': ([('M3', 0, 1.0, 'A'), ('M1', -15, 0.5, 'B')], {'B': 0.0702, 'S': 0.0381}),
    'a strip under the edge of a wide wire': ([('M3', -3, 3, 'A'), ('M1', 2.6, 3.4, 'B')], {'B': 0.0433, 'S': 0.1674}),
    'a stack of layers is one wall': (STACK, {'S': 0.1506}),
    'two stacks': (STACK + [(l, 1.0, 1.4, 'B') for l in ('M1', 'M2', 'M3')], {'B': 0.1128, 'S': 0.1080}),
    'the upper part of a stack reaches the plane beside it': (
        STACK[1:] + [('M1', -15, 15, 'B')], {'B': 0.1516, 'S': 0.0011}),
    'a neighbour, a strip below and one above': (
        [('M2', 0, 0.3, 'A'), ('M2', 0.6, 0.9, 'B'), ('M1', 0.35, 0.55, 'C'), ('M3', -0.4, 0.7, 'D')],
        {'B': 0.0324, 'C': 0.0269, 'D': 0.0718, 'S': 0.0168}),
}


def _measure(rows, accuracy='coarse', tech=TECH):
    s = api.open_layout(synth.layout([synth.box(l, a, 0, b, LENGTH, net=n) for l, a, b, n in rows]), tech=tech)
    got = dict((r['net'], r['fF'] / LENGTH) for r in s.capacitance('A', accuracy=accuracy)['byNet'])
    got['S'] = got.pop('substrate', 0.0)
    return got


def test_totals_and_couplings_follow_the_field_solution():
    worst = {}
    for name, (rows, want) in CASES.items():
        got = _measure(rows)
        total, right = sum(got.values()), sum(want.values())
        print('      %-70s %+5.1f %%' % (name, 100 * (total / right - 1)), dict((k, round(got.get(k, 0.0), 4)) for k in want), want)
        worst[name] = total / right - 1
        assert abs(total / right - 1) < 0.10, (name, got, want)
        for net, c in want.items():
            assert abs(got.get(net, 0.0) - c) < 0.12 * right, (name, net, got, want)


def _comb(layer, start, count):
    return [(layer, round(start + 0.4 * k, 3), round(start + 0.4 * k + 0.2, 3)) for k in range(count)]


# a wire A of the first layer and the metal inside a device: (wire, metal, all of it that A has)
DEVICES = {
    'a wide wire over the fingers of a device': (('M3', 0, 3.0), _comb('M2', -4.9, 32), 0.4264),
    'a wire over the fingers of a device': (('M3', 0, 0.6), _comb('M2', -4.9, 28), 0.1782),
    'a wide wire under the fingers of a device': (('M1', 0, 3.0), _comb('M2', -4.9, 32), 0.5551),
    'a wire over the rim of a device': (('M2', 0, 0.6), [('M1', -3, 0.1)], 0.1158),
    'a wire beside a strip in a device': (('M2', 0, 0.6), [('M1', -0.5, -0.2)], 0.1019),
}


def _beside_a_device(wire, metal, **options):
    lay = synth.layout([synth.box(wire[0], wire[1], 0, wire[2], LENGTH, net='A')] +
                       [synth.box(l, a, -3, b, LENGTH + 3, net='F', path='TOP/D') for l, a, b in metal])
    lay['instances'] = [{'hierPath': 'TOP/D', 'master': {'cell': 'dev'}}]
    s = api.open_layout(lay, tech=TECH, options=dict({'idealCells': ['dev']}, **options))
    return dict((r['net'], r['fF'] / LENGTH) for r in s.capacitance('A')['byNet'])


def test_wires_near_the_metal_of_a_device():
    """Nobody asks what the metal inside a device has, but the field between its sides and a wire belongs to the wire."""
    for name, (wire, metal, want) in DEVICES.items():
        for mode in ('nets', 'ground'):
            got = _beside_a_device(wire, metal, deviceCoupling=mode)
            total = sum(got.values())
            print('      %-70s %+5.1f %%' % (name, 100 * (total / want - 1)))
            assert abs(total / want - 1) < 0.12, (name, mode, got, want)
            assert mode == 'nets' or list(got) == ['substrate']


if __name__ == '__main__':
    test_totals_and_couplings_follow_the_field_solution()
    test_wires_near_the_metal_of_a_device()
