"""What a user should know before relying on the numbers of a session, as sentences: what was taken for a device, what the technology does not say."""
from __future__ import division

import collections

import numpy as np

from probecore.techio.check import DRAWN_ONLY, drawn_only
from .outlines import fingers

MANY = 6                    # fingers in a cell that is called a capacitor
SHARE = 0.5                 # and the part of its metal on that layer they are


def capacitor_cells(ix, limit=4000):
    """Cells drawn like finger capacitors - lines of two nets in turn - whose inside is counted as wiring: ``[(cell, how many)]``.

    A dummy looks the same unless its fingers are one net, so this is for asking, not for deciding."""
    layout, seen = ix.layout, collections.OrderedDict()
    paths, code = layout.codes('path')
    number = dict((p, k) for k, p in enumerate(paths))
    for inst in layout.instances:
        cell, path = str((inst.get('master') or {}).get('cell') or inst.get('cell') or ''), inst.get('hierPath')
        if cell and path in number:
            seen.setdefault(cell, []).append(number[path])
    of_path = code[ix.r_shape]
    order = np.argsort(of_path, kind='mergesort')
    start = np.searchsorted(of_path[order], np.arange(len(paths) + 1))
    metal = np.array([l.kind == 'metal' for l in ix.layers] or [False])
    names = np.unique(ix.comp_name, return_inverse=True)[1]
    out = []
    for cell, at in list(seen.items())[:limit]:
        ids = order[start[at[0]]:start[at[0] + 1]]
        ids = ids[metal[ix.r_layer[ids]] & ~ix.r_ideal[ids]]
        for lid in np.unique(ix.r_layer[ids]):
            some = ids[ix.r_layer[ids] == lid]
            r = ix.R[some]
            if len(some) < MANY:
                continue
            is_finger, area = fingers(r, names[ix.comp[some]]), (r[:, 2] - r[:, 0]) * (r[:, 3] - r[:, 1])
            if is_finger.sum() >= MANY and area[is_finger].sum() >= SHARE * area.sum():
                out.append((cell, len(at)))
                break
    return out


def _some(names, most=6):
    return ', '.join(names[:most]) + (' and %d more' % (len(names) - most) if len(names) > most else '')


def remarks(session):
    """``[sentence]``."""
    out, ix = [], session.net_ix
    if not ix.ideal_roots:
        cells = capacitor_cells(ix)
        if cells:
            out.append('cells drawn like finger capacitors are counted as wiring: %s. If they are devices, name them (--ideal-cells), or give the schematic netlist (--names) '
                       'or the ideal cells of your extraction (--xcell)' % _some(['%s (%d)' % c for c in cells]))
    without = drawn_only(session.tech)
    if without:
        out.append('technology: %s for %s. %s' % (DRAWN_ONLY[0], _some(without, 12), DRAWN_ONLY[1]))
    return out
