#!/usr/bin/env python3
"""Solves ``rcprobe/data/edge-table.txt`` (one minute): the edge tables of a conductor in one dielectric of permittivity 1, with all
lengths in units of its thickness. No process in it: gaps to a plane or mirror below and above from 1/8 to 64 thicknesses."""
from __future__ import division

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rcprobe import edgefield as ef  # noqa: E402


class Vacuum(object):
    def parallel(self, z):
        return np.asarray(z, dtype=float)

    crossing = parallel


def solved(below, above):
    """Array (gap below, gap above, spacing, width, neighbour width, 3)."""
    ups = ef.GAPS if above != ef.OPEN else np.array([1.0])
    grids = np.meshgrid(ef.GAPS, ups, np.append(ef.SPACINGS, np.inf), ef.WIDTHS, ef.NEIGHBOUR_WIDTHS, indexing='ij')
    gb, ga, s, w, wb = (g.ravel() for g in grids)
    out = []
    for a in range(0, len(s), 120):
        k = slice(a, a + 120)
        one = np.ones(len(s[k]))
        zb = gb[k]
        got = ef.solve(Vacuum(), zb, zb + 1.0, ((below * one).astype(int), 0.0 * one),
                       ((above * one).astype(int), zb + 1.0 + (ga[k] if above != ef.OPEN else 0.0)), w[k], s[k], wb[k])
        out.append(np.stack([got[name] for name in ('Fb', 'Fa', 'K')], axis=1))
    return np.concatenate(out).reshape(grids[0].shape + (3,))


def write(path, tables):
    names = {ef.PLANE: 'a plane', ef.MIRROR: 'a mirror', ef.OPEN: 'nothing'}
    with open(path, 'w') as fh:
        fh.write('# Edge tables of a conductor in one dielectric of permittivity 1, lengths in units of its thickness; made by\n'
                 '# tools/make_edge_table.py. A line has one gap below, gap above and spacing (the last one changes first); in it the width,\n'
                 '# the width of the neighbour and Fb, Fa, K (the last ones change first).\n')
        for (below, above), table in zip(ef.GENERAL_ORDER, tables):
            fh.write('# %s below, %s above\n' % (names[below], names[above]))
            for row in table.astype(np.float16).reshape(-1, int(np.prod(table.shape[3:]))):
                fh.write(' '.join(('%s' % v)[1 if 0 < v < 1 and 'e' not in '%s' % v else 0:] for v in row) + '\n')


def main(path=ef.GENERAL):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write(path, [solved(below, above) for below, above in ef.GENERAL_ORDER])
    print(path, os.path.getsize(path), 'bytes')


if __name__ == '__main__':
    main(*sys.argv[1:2])
