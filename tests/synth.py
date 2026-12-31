"""Synthetic layouts and technologies for tests (no process data)."""


def box(layer, x0, y0, x1, y1, net='', idx=None, path='TOP'):
    return {'layer': layer, 'type': 'box', 'net': net, 'hierPath': path, 'purpose': 'drawing',
            'points': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            'bbox': {'min': [x0, y0], 'max': [x1, y1]}}


def poly(layer, pts, net='', holes=None):
    s = {'layer': layer, 'type': 'polygon', 'net': net, 'hierPath': 'TOP', 'purpose': 'drawing',
         'points': [list(p) for p in pts]}
    if holes:
        s['holes'] = holes
    return s


def layout(shapes, pins=None, labels=None, cell='TOP'):
    return {'schemaVersion': 2, 'units': 'um', 'library': 'SYN', 'cell': cell, 'view': 'layout',
            'layers': [], 'shapes': shapes, 'pins': pins or [], 'labels': labels or [], 'instances': []}


def pin(name, layer, x0, y0, x1, y1):
    return {'name': name, 'net': name, 'layer': layer, 'hierPath': 'TOP',
            'points': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}


SIGMA_CU = 5.8e7  # textbook copper, S/m


def tech(eps=3.9, m1=(1.0, 1.2), m2=(2.0, 2.4), sigma=SIGMA_CU, rcut=2.0, substrate=0.0,
         dielectrics=None):
    """Two metals + one via over a substrate in a uniform dielectric (all made up)."""
    return {
        'schema': 'rcprobe.tech.v1', 'name': 'synthetic',
        'layers': [
            {'name': 'M1', 'kind': 'metal', 'zBottomUm': m1[0], 'zTopUm': m1[1], 'conductivitySPerM': sigma},
            {'name': 'V1', 'kind': 'via', 'lowerLayer': 'M1', 'upperLayer': 'M2', 'resistancePerCutOhm': rcut,
             'zBottomUm': m1[1], 'zTopUm': m2[0]},
            {'name': 'M2', 'kind': 'metal', 'zBottomUm': m2[0], 'zTopUm': m2[1], 'conductivitySPerM': sigma},
        ],
        'dielectrics': dielectrics if dielectrics is not None else [
            {'name': 'D', 'zBottomUm': substrate, 'zTopUm': 50.0, 'epsilonR': eps}],
        'substrate': {'zTopUm': substrate, 'epsilonR': 11.9},
        'defaultEpsilonR': eps,
    }


def device_tech(**changes):
    """``tech`` with what a transistor is drawn on."""
    out = tech(**changes)
    out['layers'] += [{'name': 'OD', 'kind': 'diffusion', 'zBottomUm': 0.0, 'zTopUm': 0.05, 'sheetResistanceOhmSq': 10.0, 'cutBy': ['PO']},
                      {'name': 'PO', 'kind': 'poly', 'zBottomUm': 0.06, 'zTopUm': 0.2, 'sheetResistanceOhmSq': 10.0},
                      {'name': 'CO', 'kind': 'contact', 'lowerLayers': ['OD', 'PO'], 'upperLayer': 'M1', 'zBottomUm': 0.2, 'zTopUm': 1.0, 'resistancePerCutOhm': 20.0}]
    return out


def transistor(x, path):
    """One gate at ``x`` .. ``x + 0.1`` over a diffusion with a contact on either side, a contact on the gate below; all three brought to M1."""
    b = lambda *a: box(*a, path=path)
    return [b('OD', x - 0.5, 0, x + 0.6, 1), b('PO', x, -1.0, x + 0.1, 1.2), b('PO', x - 0.1, -1.4, x + 0.2, -1.0),
            b('CO', x - 0.3, 0.4, x - 0.2, 0.5), b('CO', x + 0.3, 0.4, x + 0.4, 0.5), b('CO', x, -1.25, x + 0.1, -1.15),
            b('M1', x - 0.4, 0.3, x - 0.1, 3.0), b('M1', x + 0.2, 0.3, x + 0.5, 0.6), b('M1', x - 0.1, -1.4, x + 0.2, -1.0)]


def capacitor(x, y, path, layer='M1', fingers=12, length=4.0):
    """Fingers of two nets in turn, 0.1 um wide and apart, between two bars: the lower bar at ``y``, the upper one at ``y + length + 0.6``."""
    b = lambda *a: box(*a, path=path)
    top, right = y + length + 0.6, x + 0.2 * fingers - 0.1
    out = [b(layer, x, y, right, y + 0.2), b(layer, x, top - 0.2, right, top)]
    for k in range(fingers):
        at = x + 0.2 * k
        out.append(b(layer, at, y + 0.2, at + 0.1, top - 0.4) if k % 2 else b(layer, at, y + 0.4, at + 0.1, top - 0.2))
    return out


def instance(path, cell):
    return {'hierPath': path, 'parentPath': path.rpartition('/')[0], 'name': path.rpartition('/')[2], 'master': {'library': 'SYN', 'cell': cell, 'view': 'layout'}}


STAGES = """* two stages
.SUBCKT STAGE A Y S
MN Y A S S nch L=100n W=1u $ a comment
.ENDS
.SUBCKT CHAIN IN CTL
X1 IN MID A1 STAGE
X2 MID OUT A2
+ STAGE
XC MID CTL VSS mom nv=4
.ENDS
"""


def stages(with_capacitor=False):
    """The layout of ``STAGES``: the drain of the first transistor on the gate of the second, 20 um apart; a capacitor from there to CTL."""
    shapes = transistor(0.0, 'TOP/IA') + transistor(20.0, 'TOP/IB')
    shapes += [box('M1', 0.4, 0.3, 19.0, 0.6), box('M1', 18.7, -1.4, 19.0, 0.3), box('M1', 19.0, -1.4, 19.9, -1.0), box('M1', -5, -1.3, -0.1, -1.1)]
    if with_capacitor:
        shapes += capacitor(5.0, 0.6, 'TOP/C1') + [box('M1', 5.0, 5.2, 5.4, 8.0)]
    lay = layout(shapes, labels=[{'text': 'IN', 'layer': 'M1', 'x': -4.9, 'y': -1.2, 'hierPath': 'TOP'}], cell='CHAIN')
    lay['instances'] = [instance('TOP/C1', 'mom_17')] if with_capacitor else []
    return lay
