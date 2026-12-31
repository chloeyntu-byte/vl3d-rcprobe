"""2-D electrostatic cross-section solver (finite volume on a graded tensor grid).

An independent reference for the tests (the extraction itself uses ``edgefield``, which
needs no scipy and knows layered dielectrics). Uniform relative permittivity 1;
results are per unit length in units of eps0 (multiply by eps0*epsr*length).
"""
from __future__ import division

import numpy as np

try:
    import scipy.sparse as _sp
    import scipy.sparse.linalg as _spla
except Exception:  # pragma: no cover
    _sp = None
    _spla = None


def graded_axis(features, lo, hi, hmin, hmax, ratio=1.2):
    """Grid coordinates on [lo, hi] refined (spacing hmin) at feature points."""
    feats = sorted(set([lo, hi] + [f for f in features if lo <= f <= hi]))
    pts = set(feats)
    for a, b in zip(feats, feats[1:]):
        gap = b - a
        # grow from both ends towards the middle
        h = hmin
        x = a
        left = []
        while x + h < a + gap / 2:
            x += h
            left.append(x)
            h = min(h * ratio, hmax)
        h = hmin
        x = b
        right = []
        while x - h > a + gap / 2:
            x -= h
            right.append(x)
            h = min(h * ratio, hmax)
        pts.update(left)
        pts.update(right)
    out = np.array(sorted(pts))
    keep = np.ones(len(out), dtype=bool)
    keep[1:] = np.diff(out) > hmin * 1e-3
    return out[keep]


class Problem(object):
    """Conductors are axis-aligned rectangles (x0, x1, y0, y1) with fixed potential.

    ``bottom_plane`` at y=0 (potential 0) is always present; ``top_plane`` is an
    optional y coordinate (potential 0); other boundaries are Neumann.
    """

    def __init__(self, xlim, ylim, conductors, top_plane=None, hmin=0.02, hmax=None, ratio=1.2):
        self.xlim, self.ylim = xlim, ylim
        self.conductors = conductors  # list of dict(name, rect, v)
        self.top_plane = top_plane
        fx = [c['rect'][0] for c in conductors] + [c['rect'][1] for c in conductors]
        fy = [c['rect'][2] for c in conductors] + [c['rect'][3] for c in conductors] + [0.0]
        if top_plane is not None:
            fy.append(top_plane)
        hmax = hmax or max(xlim[1] - xlim[0], ylim[1] - ylim[0]) / 20.0
        self.x = graded_axis(fx, xlim[0], xlim[1], hmin, hmax, ratio)
        ytop = top_plane if top_plane is not None else ylim[1]
        self.y = graded_axis(fy, 0.0, ytop, hmin, hmax, ratio)

    def solve(self):
        x, y = self.x, self.y
        nx, ny = len(x), len(y)
        X, Y = np.meshgrid(x, y)  # (ny, nx)
        fixed = np.zeros((ny, nx), dtype=bool)
        owner = np.full((ny, nx), -1, dtype=np.int64)  # -1 free, 0.. conductors, -2 bottom, -3 top
        value = np.zeros((ny, nx))
        fixed[0, :] = True
        owner[0, :] = -2
        if self.top_plane is not None:
            fixed[-1, :] = True
            owner[-1, :] = -3
        for k, c in enumerate(self.conductors):
            x0, x1, y0, y1 = c['rect']
            m = (X >= x0 - 1e-12) & (X <= x1 + 1e-12) & (Y >= y0 - 1e-12) & (Y <= y1 + 1e-12)
            fixed |= m
            owner[m] = k
            value[m] = c['v']
        dx = np.diff(x)
        dy = np.diff(y)
        # dual face lengths
        fx = np.zeros(nx); fx[:-1] += dx / 2; fx[1:] += dx / 2
        fy = np.zeros(ny); fy[:-1] += dy / 2; fy[1:] += dy / 2
        idx = np.arange(nx * ny).reshape(ny, nx)
        # horizontal edges (j, i)-(j, i+1): conductance fy[j] / dx[i]
        hi_ = idx[:, :-1].ravel(); hj_ = idx[:, 1:].ravel()
        hg = (fy[:, None] / dx[None, :]).ravel()
        vi_ = idx[:-1, :].ravel(); vj_ = idx[1:, :].ravel()
        vg = (dy[:, None] ** -1 * fx[None, :]).ravel()
        ei = np.concatenate([hi_, vi_]); ej = np.concatenate([hj_, vj_]); eg = np.concatenate([hg, vg])
        fixed_f = fixed.ravel(); val_f = value.ravel(); own_f = owner.ravel()
        free = np.nonzero(~fixed_f)[0]
        pos = np.full(nx * ny, -1, dtype=np.int64); pos[free] = np.arange(len(free))
        n = len(free)
        diag = np.zeros(n)
        rhs = np.zeros(n)
        pa, pb = pos[ei], pos[ej]
        for a, b, g in ((pa, pb, eg), (pb, pa, eg)):
            m = a >= 0
            np.add.at(diag, a[m], g[m])
        # couplings to fixed nodes -> rhs
        m = (pa >= 0) & (pb < 0)
        np.add.at(rhs, pa[m], eg[m] * val_f[ej[m]])
        m = (pb >= 0) & (pa < 0)
        np.add.at(rhs, pb[m], eg[m] * val_f[ei[m]])
        both = (pa >= 0) & (pb >= 0)
        rows = np.concatenate([pa[both], pb[both], np.arange(n)])
        cols = np.concatenate([pb[both], pa[both], np.arange(n)])
        vals = np.concatenate([-eg[both], -eg[both], diag])
        if _sp is not None:
            A = _sp.csc_matrix((vals, (rows, cols)), shape=(n, n))
            sol = _spla.spsolve(A, rhs)
        else:  # pragma: no cover - slow path
            from probecore.solver import _Csr, _pcg
            sol, _ = _pcg(_Csr(rows, cols, vals, n), diag, rhs, tol=1e-10)
        V = val_f.copy()
        V[free] = sol
        # charge on each fixed group: sum of flux leaving its nodes
        charges = {}
        for a, b in ((ei, ej), (ej, ei)):
            oa, ob = own_f[a], own_f[b]
            m = fixed_f[a] & ((~fixed_f[b]) | (oa != ob))
            flux = eg[m] * (V[a[m]] - V[b[m]])
            for o in np.unique(oa[m]):
                charges[int(o)] = charges.get(int(o), 0.0) + float(flux[oa[m] == o].sum())
        self.V = V.reshape(ny, nx)
        return charges


def line_capacitance(w, t, h, ha=None, extent=10.0, hmin_frac=1.0 / 24):
    """Total capacitance of an isolated line (width w) over a plane (units eps0/len)."""
    scale = max(w, t, h, ha or 0)
    xr = w / 2 + extent * scale
    top = h + t + ha if ha is not None else None
    ylim = top if top is not None else h + t + extent * scale
    prob = Problem((0.0, xr), (0.0, ylim), [{'name': 'A', 'rect': (0.0, w / 2, h, h + t), 'v': 1.0}],
                   top_plane=top, hmin=min(w, t, h) * hmin_frac, hmax=scale / 2, ratio=1.15)
    q = prob.solve()
    return 2.0 * q.get(0, 0.0)  # mirror at x=0 doubles the half geometry


def two_lines(w, t, h, s, extent=10.0, hmin_frac=1.0 / 24):
    """Two identical lines over a plane: returns (C_ground_per_line, C_coupling) in eps0/len."""
    scale = max(w, t, h, s)
    # mirror plane at x=0 between the lines would make it symmetric; use full domain
    xl, xr = -(s / 2 + w + extent * scale), s / 2 + w + extent * scale
    a = (-(s / 2 + w), -s / 2, h, h + t)
    b = (s / 2, s / 2 + w, h, h + t)
    prob = Problem((xl, xr), (0.0, h + t + extent * scale),
                   [{'name': 'A', 'rect': a, 'v': 1.0}, {'name': 'B', 'rect': b, 'v': 0.0}],
                   hmin=min(w, t, h, s) * hmin_frac, hmax=scale / 2, ratio=1.15)
    q = prob.solve()
    return -q.get(-2, 0.0), -q.get(1, 0.0)
