"""Coupling neighbours of a net: who couples most, how close, and exactly where.

Uses the same contributions as the capacitance estimate; each keeps the rectangle it lands on and its place on the
selection's edge or face, so the strongest one per neighbour can be pointed at in 3-D.
"""
from __future__ import division

import time

import numpy as np

from . import cap as capmod
from .outlines import MECHANISMS
from .table import min_spacing

FF = 1e15


def neighbours(ix, target, top=8, accuracy='coarse', cancelled=None, rows=None):
    t0 = time.time()
    target = np.asarray(target, dtype=np.int64)
    rows = rows if rows is not None else capmod.rows_of(ix, target, accuracy, cancelled)
    split = {}
    for (n, m), v in rows.sums(rows.net, rows.mech):
        split.setdefault(n, {})[MECHANISMS[m]] = v
    ranked = [(n, v) for (n,), v in rows.sums(rows.net)]
    total = float(rows.c.sum()) * FF
    totals = dict((m, float(sum(s.get(m, 0.0) for s in split.values()))) for m in MECHANISMS)
    totals['all'] = total
    out = []
    for n, value in ranked[:max(1, int(top))]:
        name = rows.names[n]
        mine = np.nonzero(rows.net == n)[0]
        best = mine[int(np.argmax(rows.c[mine]))]
        # the strongest place: everything between the same two shapes
        same = mine[(rows.other[mine] == rows.other[best]) & (ix.r_shape[rows.rect[mine]] == ix.r_shape[rows.rect[best]])]
        a, b = _place(ix, rows.rect[best], rows.x[best], rows.y[best]), None
        shapes = rows.other[mine]
        shapes = np.unique(ix.r_shape[shapes[shapes >= 0]]).tolist()
        # the substrate and nets without wiring of their own (device interiors only) have no view of the selection
        two = False
        if n:
            b = _place(ix, rows.other[best], rows.x[best], rows.y[best])
            two = capmod.has_wiring(ix, ix.net_comps[name])
            spacing = min_spacing(ix, target, ix.comp_rects(ix.net_comps[name]))
        else:
            spacing = float(rows.gap[mine].min())
        out.append({'net': name, 'fF': value, 'aToB': value, 'bToA': value if two else None,
                    'share': value / total if total else 0.0, 'minSpacingUm': spacing,
                    'strongest': {'a': a, 'b': b, 'fF': float(rows.c[same].sum()) * FF},
                    'shapeIndices': shapes[:2000],
                    'byMechanism': dict((m, split[n].get(m, 0.0)) for m in MECHANISMS)})
    return {'kind': 'neighbours', 'unit': 'fF', 'C_total': total, 'neighbours': out, 'totals': totals,
            'neighbourCount': len(ranked),
            'notes': ['a coupling is one number for the pair: aToB and bToA are equal (bToA is null for the substrate and for '
                      'nets that are only device interiors, which have no view of their own)',
                      'share = fF / totals.all (every neighbour and the substrate, also those beyond top); within one '
                      'mechanism divide by totals.<mechanism>',
                      'strongest = the place with the largest single contribution (edge segment or face patch) to that '
                      'neighbour, summed over the same pair of shapes',
                      'minSpacingUm = smallest 3-D gap between the two conductors (rectangles x layer heights); '
                      'for the substrate: the smallest vertical gap',
                      'shapeIndices = the neighbour\'s shapes that receive coupling from the selection'],
            'timing': {'totalSeconds': round(time.time() - t0, 4)}}


def _place(ix, rect, x, y):
    """The point of a rectangle of the index nearest to (x, y), half way up its layer."""
    r, layer = ix.R[rect], ix.layers[int(ix.r_layer[rect])]
    return {'shapeIndex': int(ix.r_shape[rect]), 'layer': layer.name,
            'at': {'x': float(min(max(x, r[0]), r[2])), 'y': float(min(max(y, r[1]), r[3])), 'zUm': 0.5 * (layer.zb + layer.zt)}}
