"""Capacitance of a conductor edge in one particular layer stack, from a 2-D field solution.

A rule-based extractor characterises its process once with a field solver and looks the rest up; this module does the
same for whatever technology file is loaded. The canonical cross-section is an edge of a conductor (its half width on
the left, mirrored) with

* something **below**: a plane (another conductor layer, the substrate) or a mirror,
* something **above**: a plane, a mirror, or nothing,
* optionally a **neighbour** on the same layer, ``s`` to the right and ``wb`` wide,

in the real layered dielectric. A mirror stands for more metal of the same net straight above or below (a stitched
stack of layers acts as one thick wall, and no field crosses half way between two of its layers).

For each combination of layers the per-length values

* ``Fb`` / ``Fa``  to the plane below / above beyond the parallel-plate part under / over the conductor,
* ``K``            to the neighbour

are tabulated over spacing, own width and neighbour width, once per technology, and kept in the cache directory. Only the
points of the tables a layout asks for are solved. The solver needs numpy alone: finite volumes on a graded grid with the same number
of nodes for every problem, so hundreds are eliminated block by block at once.
"""
from __future__ import division

import contextlib
import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from probecore.errors import Cancelled
from probecore.spatial import numbered

VERSION = 5                                             # of the numbers in the cache files
SPACINGS = 0.2 * 2.0 ** np.arange(8)                    # neighbour spacing / size of the conductor's surroundings
WIDTHS = np.array([0.4, 1.2, 4.0, 16.0])                # own width / thickness
NEIGHBOUR_WIDTHS = np.array([0.5, 4.0])                 # neighbour width / thickness
NX = (6, 12, 4, 8)                                      # intervals: own half width, gap, neighbour, beyond
NZ = (8, 6, 8)                                          # intervals: below, conductor, above
FAR = 7.0                                               # how far the open sides are, in units of the pattern's size
OPEN, PLANE, MIRROR = 0, 1, 2
REAL = np.float32                                       # of the elimination: 0.04 % at most, in half the time


def cache_folder():
    """Where edge tables are kept between runs (``RCPROBE_CACHE_DIR``, else the user's cache directory)."""
    from probecore.doctor import cache_dir
    return cache_dir()


def _one_sided(length, first, n):
    """n intervals (rows of an array) growing geometrically from ``first``; uniform where that would not fill ``length``."""
    first = np.minimum(first, length / n)
    lo, hi = np.zeros(len(length)), np.full(len(length), 3.0)       # log of the ratio
    k = np.arange(n)
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        big = (first[:, None] * np.exp(mid[:, None] * k)).sum(axis=1) > length
        lo, hi = np.where(big, lo, mid), np.where(big, mid, hi)
    d = np.exp(lo[:, None] * k)
    return d * (length / d.sum(axis=1))[:, None]


def _two_sided(length, first, n):
    half = _one_sided(0.5 * length, first, n // 2)
    return np.concatenate([half, half[:, ::-1]], axis=1)


class Dielectric(object):
    """Integrals of the permittivity over height, for one technology."""

    def __init__(self, tech):
        z0 = tech.substrate_top()
        top = max([d[1] for d in tech.dielectrics] + [l.zt for l in tech.conductors()] + [z0 + 1.0])
        segs = tech._segments(z0, top)
        self.z = z0 + np.concatenate([[0.0], np.cumsum([d for d, _ in segs])])
        eps = np.array([e for _, e in segs])
        self.beyond, self.under = tech.eps_above(top), float(eps[0])
        self.sum = np.concatenate([[0.0], np.cumsum(np.diff(self.z) * eps)])
        self.series = np.concatenate([[0.0], np.cumsum(np.diff(self.z) / eps)])
        self.key = [round(float(v), 9) for v in np.concatenate([self.z, eps, [self.beyond]])]

    def parallel(self, z):
        """Integral of eps dz from the substrate up to z (fields along the layers)."""
        return np.interp(z, self.z, self.sum) + np.maximum(z - self.z[-1], 0.0) * self.beyond + np.minimum(z - self.z[0], 0.0) * self.under

    def crossing(self, z):
        """Integral of dz / eps (fields across the layers)."""
        return np.interp(z, self.z, self.series) + np.maximum(z - self.z[-1], 0.0) / self.beyond + np.minimum(z - self.z[0], 0.0) / self.under


def _solve_spd(M, R):
    """``M x = R`` for many symmetric positive definite matrices at once (last axis), both overwritten. ``R``: a full first
    column, the rest diagonal. Plain elimination over the whole batch: the linear algebra library would start its own threads
    for each of the small systems."""
    n = len(M)
    for k in range(n):
        M[k, k + 1:] /= M[k, k]
        R[k, :k + 2] /= M[k, k]
        if k + 1 < n:
            below = M[k + 1:, k]
            M[k + 1:, k + 1:] -= below[:, None] * M[k, k + 1:]
            R[k + 1:, :k + 2] -= below[:, None] * R[k, :k + 2]
    for k in range(n - 2, -1, -1):
        R[k] -= np.einsum('jp,jcp->cp', M[k, k + 1:], R[k + 1:])
    return R


def solve(diel, *problem):
    """Field solution of a batch of patterns: ``solve(diel, zb, zt, below, above, w, s, wb)`` with arrays (``s`` = inf without a
    neighbour), ``below`` / ``above``: ``(kind, z)`` arrays. Returns Fb, Fa, K per edge and length (units of eps0): the values
    of a grid and of the one with every second node of it, extrapolated (the scheme is of second order)."""
    fine, coarse = _on_grid(diel, *problem), _on_grid(diel, *problem, halve=True)
    return dict((k, fine[k] + (fine[k] - coarse[k]) / 3.0) for k in fine)


def _on_grid(diel, zb, zt, below, above, w, s, wb, halve=False):
    P = len(w)
    bkind, z0 = below
    akind, z1 = above
    lone = ~np.isfinite(s)
    t = zt - zb
    gb, ga = zb - z0, np.where(akind == OPEN, np.inf, z1 - zt)
    size = np.maximum(t + gb, np.where(np.isfinite(ga), ga, 0.0))
    fine = np.minimum(np.minimum(np.minimum(t, gb), np.minimum(ga, 0.5 * w)), np.where(lone, np.inf, np.minimum(s, wb))) / 8.0
    z1 = np.where(akind == OPEN, zt + FAR * size, z1)
    dz = np.concatenate([_one_sided(gb, fine, NZ[0])[:, ::-1], _two_sided(t, fine, NZ[1]), _one_sided(z1 - zt, fine, NZ[2])], axis=1)
    far = FAR * size
    left = _one_sided(0.5 * w, fine, NX[0])[:, ::-1]
    sf, wf = np.where(lone, 1.0, s), np.where(lone, 1.0, wb)
    right = np.where(lone[:, None], _one_sided(far, fine, sum(NX[1:])),
                     np.concatenate([_two_sided(sf, fine, NX[1]), _two_sided(wf, fine, NX[2]), _one_sided(far, fine, NX[3])], axis=1))
    dx = np.concatenate([left, right], axis=1)
    nxs, nzs = NX, NZ
    if halve:                                                             # the grid with every second node
        dx, dz = dx[:, ::2] + dx[:, 1::2], dz[:, ::2] + dz[:, 1::2]
        nxs, nzs = [n // 2 for n in NX], [n // 2 for n in NZ]
    z = z0[:, None] + np.concatenate([np.zeros((P, 1)), np.cumsum(dz, axis=1)], axis=1)
    nx, nz = dx.shape[1] + 1, z.shape[1]
    zm = np.concatenate([z[:, :1], 0.5 * (z[:, 1:] + z[:, :-1]), z[:, -1:]], axis=1)
    along = np.diff(diel.parallel(zm), axis=1)                          # per node row: eps times its height
    across = 1.0 / np.diff(diel.crossing(z), axis=1)                    # per interval: eps / height
    wide = np.zeros((P, nx))
    wide[:, :-1] += 0.5 * dx
    wide[:, 1:] += 0.5 * dx
    # nodes: 0 free, 1 the conductor (1 V), 2 neighbour, 3 plane (0 V)
    node = np.zeros((P, nx, nz), dtype=np.int8)
    rows = slice(nzs[0], nzs[0] + nzs[1] + 1)
    node[:, :nxs[0] + 1, rows] = 1
    node[~lone, nxs[0] + nxs[1]:nxs[0] + nxs[1] + nxs[2] + 1, rows] = 2
    node[bkind == PLANE, :, 0] = 3
    node[akind == PLANE, :, -1] = 3
    free = node == 0
    V = (node == 1).astype(float)
    gx = along[:, None, :] / dx[:, :, None]                             # (P, nx - 1, nz) between columns
    gz = wide[:, :, None] * across[:, None, :]                          # (P, nx, nz - 1) within a column
    # one block per column of nodes; eliminate from the left (arrays: ..., problem)
    free = np.moveaxis(free, 0, -1)
    V, gx, gz = (np.ascontiguousarray(np.moveaxis(v, 0, -1), dtype=REAL) for v in (V, gx, gz))
    eye = np.arange(nz)
    y = np.zeros((nz, P), dtype=REAL)
    G, H = [], []
    schur = np.zeros((nz, nz, P), dtype=REAL)
    for i in range(nx):
        f, g = free[i], gz[i]
        d = np.zeros((nz, P), dtype=REAL)
        rhs = np.where(f, y, V[i])
        d[:-1] += g
        d[1:] += g
        rhs[:-1] += np.where(f[:-1] & ~f[1:], g * V[i, 1:], 0.0)
        rhs[1:] += np.where(f[1:] & ~f[:-1], g * V[i, :-1], 0.0)
        for k, j in ((i - 1, i - 1), (i + 1, i)):
            if 0 <= k < nx:
                d += gx[j]
                rhs += np.where(f & ~free[k], gx[j] * V[k], 0.0)
        M = -schur
        off = np.where(f[:-1] & f[1:], -g, 0.0)
        M[eye[:-1], eye[1:]] += off
        M[eye[1:], eye[:-1]] += off
        M[eye, eye] += np.where(f, d, 1.0)
        if i + 1 == nx:
            H.append(_solve_spd(M, rhs[:, None])[:, 0])
            break
        link = np.where(f & free[i + 1], gx[i], 0.0)
        R = np.zeros((nz, nz + 1, P), dtype=REAL)
        R[:, 0] = rhs
        R[eye, eye + 1] = link
        sol = _solve_spd(M, R)
        G.append(sol[:, 1:])
        H.append(sol[:, 0])
        schur = link[:, None] * sol[:, 1:]
        y = link * sol[:, 0]
    U = np.empty((nx, nz, P), dtype=REAL)
    U[-1] = H[-1]
    for i in range(nx - 2, -1, -1):
        U[i] = H[i] + np.einsum('abp,bp->ap', G[i], U[i + 1])
    free, V, gx, gz, U = (np.moveaxis(v, -1, 0) for v in (free, V, gx, gz, U))
    U = np.where(free, U, V)
    out = {}
    for name, kind, col, near, zz in (('Fb', bkind, 0, 1, (z0, zb)), ('Fa', akind, -1, -2, (zt, z1))):
        charge = (gz[:, :, col] * (U[:, :, near] - U[:, :, col])).sum(axis=1)
        plate = 0.5 * w / np.maximum(diel.crossing(zz[1]) - diel.crossing(zz[0]), 1e-12)
        out[name] = np.where(kind == PLANE, charge - plate, 0.0)
    into = np.zeros(P)
    two = node == 2
    dv = gx * (U[:, :-1] - U[:, 1:])
    into += np.where(two[:, 1:] & ~two[:, :-1], dv, 0.0).sum(axis=(1, 2)) - np.where(two[:, :-1] & ~two[:, 1:], dv, 0.0).sum(axis=(1, 2))
    dv = gz * (U[:, :, :-1] - U[:, :, 1:])
    into += np.where(two[:, :, 1:] & ~two[:, :, :-1], dv, 0.0).sum(axis=(1, 2)) - np.where(two[:, :, :-1] & ~two[:, :, 1:], dv, 0.0).sum(axis=(1, 2))
    out['K'] = into
    return out


# ---------------------------------------------------------------------------------------------- tables
_LN_S, _LN_W, _LN_WB = np.log(SPACINGS), np.log(WIDTHS), np.log(NEIGHBOUR_WIDTHS)
_SHAPE = (len(SPACINGS) + 1, len(WIDTHS), len(NEIGHBOUR_WIDTHS), 3)      # last spacing: no neighbour; Fb, Fa, K
_BATCH = 120
_FILES = {}                                     # path -> {pattern key: table}, shared by every session of this process
_FILES_LOCK = threading.Lock()


def step_corner(h, H):
    """Extra capacitance (units of eps) of a step between two plate gaps h < H: what is left of a conductor's edge when
    metal of the same potential continues above it."""
    a = np.clip(np.asarray(h, dtype=float) / np.maximum(H, 1e-9), 1e-6, 1 - 1e-6)
    return np.maximum(((a * a + 1) / a * np.arccosh((1 + a * a) / (1 - a * a)) - 2 * np.log(4 * a / (1 - a * a))) / np.pi, 0.0)


def _axis(values, v):
    i = np.clip(np.searchsorted(values, v) - 1, 0, len(values) - 2)
    return i, np.clip((v - values[i]) / (values[i + 1] - values[i]), 0.0, 1.0)


# One dielectric everywhere, lengths in thicknesses: the same table for every technology (tools/make_edge_table.py). It stands in for
# one that is not solved yet, times a mean permittivity of the layers the field goes through. The exponents were fitted to random stacks
# of dielectrics; on six real ones the sum of the three values was within 6 % for nine patterns out of ten, a single one within 10 to 30 %.
GENERAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'edge-table.txt')
GAPS = 2.0 ** np.arange(-3, 7)                          # gap / thickness
MEANS = ((0.75, -0.05, 0.0, 0.08, 0.05, 0.17), (-0.13, 0.09, 0.67, 0.19, -0.06, 0.24))      # exponents for Fb, Fa, see general_table
GENERAL_ORDER = [(below, above) for below in (PLANE, MIRROR) for above in (PLANE, OPEN, MIRROR)]
_GENERAL = {}


def _general():
    if not _GENERAL:
        with open(GENERAL) as fh:
            values = np.array(' '.join(line for line in fh if not line.startswith('#')).split(), dtype=np.float16).astype(float)
        at, tables = 0, {}
        for below, above in GENERAL_ORDER:
            shape = (len(GAPS), len(GAPS) if above != OPEN else 1) + _SHAPE
            size = int(np.prod(shape))
            tables[(below, above)] = values[at:at + size].reshape(shape)
            at += size
        _GENERAL.update(tables)                         # at once: other threads look at it
    return _GENERAL


def general_table(diel, zb, zt, below, above):
    """Table of the pattern (``below``, ``above``: ``(kind, height)``) from the general one."""
    t = zt - zb
    cells = _general()[(below[0], above[0])]
    z0 = below[1]
    z1 = above[1] if above[0] != OPEN else zt + 3.0 * t
    for gap in (zb - z0, None if above[0] == OPEN else z1 - zt):
        if gap is None:
            cells = cells[0]
            continue
        x = np.clip(np.log2(max(gap, 1e-9) / t) + 3.0, 0.0, len(GAPS) - 1.0)
        i = min(int(x), len(GAPS) - 2)
        cells = cells[i] * (1.0 - (x - i)) + cells[i + 1] * (x - i)

    def means(a, b):                                                     # across the layers, along them
        b = max(b, a + 1e-6)
        return [(b - a) / float(diel.crossing(b) - diel.crossing(a)), float(diel.parallel(b) - diel.parallel(a)) / (b - a)]
    logs = np.log(means(z0, zb) + means(zt, z1) + means(zb, zt))
    out = np.array(cells)
    for col, power in enumerate(MEANS):
        out[..., col] *= np.exp(np.dot(logs, power))
    for i in range(_SHAPE[0]):                                           # between neighbours: as far up and down as they are apart
        far = 0.3 * SPACINGS[min(i, len(SPACINGS) - 1)] * t
        low = max(zb - far, z0 if below[0] == PLANE else 0.0, 0.0) if z0 >= 0 else zb - far
        out[i, ..., 2] *= means(low, zt + far if above[0] != PLANE else min(zt + far, z1))[1]
    return out


class EdgeField(object):
    """Edge tables of one technology; ``lookup`` interpolates and solves the points that are missing."""

    def __init__(self, tech, folder=None):
        self.tech = tech
        self.diel = Dielectric(tech)
        key = json.dumps([VERSION, self.diel.key, [list(map(float, a)) for a in (SPACINGS, WIDTHS, NEIGHBOUR_WIDTHS)], NX, NZ, FAR])
        name = 'rcprobe-edges-%s.npz' % hashlib.sha256(key.encode()).hexdigest()[:20]
        self.path = os.path.join(folder, name) if folder else None
        self.lock = threading.Lock()
        with _FILES_LOCK:
            if (self.path or name) not in _FILES:
                _FILES[self.path or name] = self._read()
            self.known = _FILES[self.path or name]             # pattern -> table, nan where nothing has been solved yet
        self.filling = 0                                       # calls that solve points right now
        self.owed, self.paying, self.owing = {}, None, threading.Lock()      # points answered roughly; who solves them
        self.asked, self.since, self.waited = 0, None, 0.0     # who waits for points in a draft, since when, seconds so far
        self.told = None                                       # Job that tells how far that is (estimate.telling)
        self.handed, self.trouble = 0, None                    # points that are being solved for that; what went wrong
        self.rough = {}                                        # pattern -> what the general table has for it
        self.solved = 0                                        # points, since they were last saved

    def _read(self):
        if self.path and os.path.isfile(self.path):
            try:
                with np.load(self.path, allow_pickle=False) as data:
                    keys, values = data['keys'], data['values']
                if values.shape[1:] == _SHAPE:
                    return dict(zip((str(k) for k in keys), values))
            except (OSError, ValueError, KeyError):
                pass
        return {}

    def save(self):
        """Keep the tables for the next session (merged with what another process has written meanwhile)."""
        if not self.path or not self.solved:
            return
        with self.lock, _FILES_LOCK:
            merged = self._read()
            for key, table in self.known.items():
                merged[key] = np.where(np.isnan(table), merged[key], table) if key in merged else table
            tmp = '%s.%d.npz' % (self.path, os.getpid())
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                np.savez(tmp, keys=np.array(sorted(merged)), values=np.array([merged[k] for k in sorted(merged)]))
                os.replace(tmp, self.path)
                self.solved = 0
            except OSError:
                pass

    @staticmethod
    def _key(zb, zt, below, above):
        return '%.5f %.5f %d %.5f %d %.5f' % (zb, zt, below[0], below[1], above[0], above[1] if above[0] != OPEN else 0.0)

    def _fill(self, zb, zt, patterns, tables, points, cancelled, owed=False):
        """Solve the ``points`` (pattern, spacing, own width, neighbour width; numbers) that are still missing. Returns them."""
        p, i, j, k = points.T
        points = points[np.isnan(tables[p, i, j, k, 0])]
        if not len(points):
            return points
        t = zt - zb
        cols = np.array([[patterns[a][0][0], patterns[a][0][1], patterns[a][1][0], patterns[a][1][1] if patterns[a][1][0] != OPEN else zt,
                          WIDTHS[c] * t, SPACINGS[b] * t if b < len(SPACINGS) else np.inf, NEIGHBOUR_WIDTHS[d] * t]
                         for a, b, c, d in points.tolist()], dtype=float)

        def run(a):
            if cancelled is not None and cancelled():
                raise Cancelled()
            c = cols[a:a + _BATCH]
            full = np.full(len(c), 1.0)
            got = solve(self.diel, zb * full, zt * full, (c[:, 0].astype(int), c[:, 1]), (c[:, 2].astype(int), c[:, 3]), c[:, 4], c[:, 5], c[:, 6])
            if owed:
                with self.owing:
                    self.handed = max(self.handed - len(c), 0)
            return got
        starts = range(0, len(cols), _BATCH)
        with self.owing:
            self.filling += 1
        try:
            with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) // 2, len(starts)))) as pool:
                got = list(pool.map(run, starts))
        finally:
            with self.owing:
                self.filling -= 1
        p, i, j, k = points.T
        tables[p, i, j, k] = np.stack([np.concatenate([g[name] for g in got]) for name in ('Fb', 'Fa', 'K')], axis=1)
        return points

    def _solve_missing(self, zb, zt, patterns, keys, points, cancelled, owed=False):
        """Tables of the patterns with the ``points`` in them, solved now if need be."""
        stack = np.array([self.known[k] if k in self.known else np.full(_SHAPE, np.nan) for k in keys])
        fresh = self._fill(zb, zt, patterns, stack, points, cancelled, owed)
        if len(fresh):
            self.solved += len(fresh)
            self.known.update(zip(keys, stack))
        return stack

    def _rough_missing(self, zb, zt, patterns, keys, points, cancelled, count):
        """The same with values of the general table where there are none yet; ``pay`` replaces them later."""
        stack = np.array([self.known[k] if k in self.known else np.full(_SHAPE, np.nan) for k in keys])
        p, i, j, k = points.T
        lack = points[np.isnan(stack[p, i, j, k, 0])]
        if not len(lack):
            return stack
        if len(lack) <= count[1]:                                # a few are solved at once
            count[1] -= len(lack)
            with self._waiting(), self.lock:
                return self._solve_missing(zb, zt, patterns, keys, points, cancelled)
        count[0] += len(lack)
        p, i, j, k = lack.T
        with self.owing:
            for n in np.unique(p).tolist():
                self.owed.setdefault((zb, zt, patterns[n], keys[n]), set()).update(map(tuple, lack[p == n, 1:].tolist()))
        rough = np.zeros((len(keys),) + _SHAPE)
        for n in np.unique(p).tolist():
            if keys[n] not in self.rough:
                self.rough[keys[n]] = general_table(self.diel, zb, zt, *patterns[n])
            rough[n] = self.rough[keys[n]]
        stack[p, i, j, k] = rough[p, i, j, k]
        return stack

    @contextlib.contextmanager
    def _waiting(self):
        with self.owing:
            self.asked += 1
            self.since = self.since or time.time()
        try:
            yield
        finally:
            with self.owing:
                self.asked -= 1
                if not self.asked:
                    self.waited, self.since = self.waited + time.time() - self.since, None

    def unsolved(self):
        """Points answered roughly that are not solved yet."""
        with self.owing:
            return self.handed + sum(len(points) for points in self.owed.values())

    def solving(self):
        """Somebody is at work on them."""
        return self.paying is not None and self.paying.is_alive()

    def pay(self, busy=None):
        """Solve what was answered roughly, in the background; slower while ``busy()``. Returns the thread, if any."""
        def run():
            try:
                work()
            except Exception as error:                                     # ``unsolved`` still counts what it had in hand
                with self.owing:
                    self.trouble, self.paying = '%s: %s' % (type(error).__name__, error), None

        def work():
            while True:
                for _ in range(20):
                    if busy is None or not busy():
                        break
                    time.sleep(0.05)
                with self.owing:
                    self.handed = 0
                    if not self.owed:
                        self.paying = None
                        break
                    zb, zt = next(iter(self.owed))[:2]                   # some of one layer together: threads share them
                    some = [k for k in self.owed if k[:2] == (zb, zt)][:12]
                    points = [(n,) + p for n, k in enumerate(some) for p in sorted(self.owed.pop(k))]
                    self.handed = len(points)
                with self.lock:
                    self._solve_missing(zb, zt, [k[2] for k in some], [k[3] for k in some], np.array(points, dtype=np.int64), None, True)
            self.save()
        with self.owing:
            if not self.owed or self.solving():
                return self.paying
            self.paying = thread = threading.Thread(target=run)
            thread.daemon = True
            thread.start()                                                # waits for ``owing`` first
        return thread

    def lookup(self, zb, zt, belows, aboves, jk, s, w, wb, cancelled=None, draft=None):
        """``(Fb, Fa, K)`` (units of eps0) of edges of the layer ``zb .. zt``; ``jk`` = (index into ``belows``, index into
        ``aboves``) per edge, ``s`` = inf without a neighbour. ``draft``: ``[drafts, most]``, not to wait for tables: up to ``most`` points are solved, for the others the
        general table will do (``drafts`` counts them)."""
        t = zt - zb
        lone = ~np.isfinite(s)
        ls = np.log(np.maximum(np.where(lone, SPACINGS[-1] * t, s) / t, 1e-3))
        si, sf = _axis(_LN_S, ls)
        si, sf = np.where(lone, len(SPACINGS), si), np.where(lone, 0.0, sf)
        wi, wf = _axis(_LN_W, np.log(np.maximum(w, 1e-4) / t))
        bi, bf = _axis(_LN_WB, np.log(np.maximum(np.where(lone, t, wb), 1e-4) / t))
        bi, bf = np.where(lone, 0, bi), np.where(lone, 0.0, bf)
        used, inv = numbered(jk[0] * len(aboves) + jk[1])
        patterns = [(belows[int(c) // len(aboves)], aboves[int(c) % len(aboves)]) for c in used]
        corners = []
        for c in (0, 1):
            for a in (0, 1):
                for b in (0, 1):
                    part = np.where(a, wf, 1 - wf) * np.where(b, bf, 1 - bf)
                    m = np.nonzero(part * np.where(c, sf, 1 - sf) > 0)[0]
                    corners.append((c, part[m], m, inv[m], si[m] + c, wi[m] + a, bi[m] + b))
        points = np.unique(np.concatenate([((v[3] * _SHAPE[0] + v[4]) * _SHAPE[1] + v[5]) * _SHAPE[2] + v[6] for v in corners]))
        points = np.stack(np.unravel_index(points, (len(used),) + _SHAPE[:3]), axis=1)
        keys = [self._key(zb, zt, *p) for p in patterns]
        if draft is not None:
            stack = self._rough_missing(zb, zt, patterns, keys, points, cancelled, draft)
        else:
            with self.lock:
                stack = self._solve_missing(zb, zt, patterns, keys, points, cancelled)
        F = np.zeros((len(s), 2))
        near = np.zeros((2, len(s)))
        for c, part, m, p, i, j, k in corners:
            T = stack[p, i, j, k]
            F[m] += (part * np.where(c, sf[m], 1 - sf[m]))[:, None] * T[:, :2]
            near[c, m] += part * T[:, 2]
        with np.errstate(divide='ignore'):
            lk = np.where(near > 0, np.log(np.maximum(near, 1e-9)), 0.0)
        close = np.maximum(_LN_S[0] - ls, 0.0)                         # closer than the table: like a plate capacitor
        return F[:, 0], F[:, 1], np.where(lone, 0.0, np.exp(lk[0] * (1 - sf) + lk[1] * sf + close))
