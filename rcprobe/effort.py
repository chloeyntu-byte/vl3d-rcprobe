"""How much work the edges and tiles of a layout are, for the time that is left of a job.

Counting nets or edges says little: one edge between wide plates with a grid of wires in its view takes as long as a hundred others. The
time goes into the metal every sample point of an edge has in view, so that is what is counted: sample points, times the conductors
there are along their view (looked up for a part of the edges, the others of the layer get their mean).
"""
from __future__ import division

import numpy as np

LOOKED_AT = 200                       # edges per layer
SAMPLE, TILE = 4.0, 2.0               # a sample point by itself, and a tile or contact, in units of one conductor in view


def efforts(m, wanted):
    """``{(kind, layer): work of every number}`` for the ``wanted`` of an ``Evaluated``; units are comparable within a layout only."""
    o, out = m.outlines, {}
    for key, numbers in wanted.items():
        numbers = np.asarray(numbers, dtype=np.int64)
        if key[0] != 'edge':
            out[key] = np.full(len(numbers), TILE)
            continue
        if not len(numbers):
            out[key] = np.zeros(0)
            continue
        _, _, edge = o._sample(key[1], numbers)
        samples = np.bincount(np.searchsorted(numbers, edge), minlength=len(numbers))
        some = np.unique(np.linspace(0, len(numbers) - 1, min(len(numbers), LOOKED_AT)).astype(np.int64))
        seen = _in_view(o, m.units[key][1][numbers[some]], o.edges[key[1]][numbers[some], 5] != 0)
        mean = float((seen * samples[some]).sum()) / max(float(samples[some].sum()), 1.0)
        view = np.full(len(numbers), mean)
        view[some] = seen
        out[key] = samples * (SAMPLE + view)
    return out


def _in_view(o, windows, horizontal):
    """Conductors along the view of every edge: each counts with the part of the edge that has it in view."""
    seen = np.zeros(len(windows))
    lo, hi = np.where(horizontal, windows[:, 0], windows[:, 1]), np.where(horizontal, windows[:, 2], windows[:, 3])
    for sheet in o.sheets.values():
        if not len(sheet):
            continue
        q, i = sheet.grid.query_pairs(windows, pad=0.0)
        r, along = sheet.rects[i], horizontal[q]
        a, b = np.where(along, r[:, 0], r[:, 1]), np.where(along, r[:, 2], r[:, 3])
        part = (np.minimum(b, hi[q]) - np.maximum(a, lo[q])) / np.maximum(hi[q] - lo[q], 1e-6)
        seen += np.bincount(q, weights=np.clip(part, 0.0, 1.0), minlength=len(windows))
    return seen
