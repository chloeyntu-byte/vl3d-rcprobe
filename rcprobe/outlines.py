"""Where the capacitances of a layout are: contribution records between pairs of conductors.

One ``Outlines`` object per layout index. It takes every measured conductor apart into

* **faces** - the bottom (top) face of each conductor is tiled; the vertically nearest conductor under (over) every patch
  is a parallel plate to it;
* **edges** - sampled along their length. At each sample the cross-section perpendicular to the edge is read from the
  layout: own width, the neighbour on the same layer, and which conductor is visible below and above at every distance
  (exact intervals). ``_edges`` turns it into capacitances with the edge tables of the technology (``edgefield``);
* **contacts** on diffusion - what each has to the gate beside it.

A record is a capacitance between two pieces of metal, ``a`` and ``b`` (``b`` = -1: the substrate), stored once; a net's
capacitance is the sum of the records that have one end on it. Records are made edge by edge, tile by tile and contact by
contact and depend only on the conductors that touch their window (``windows``), so any part can be evaluated alone and kept
when the layout changes elsewhere.
"""
from __future__ import division

import copy
import threading

import numpy as np

from probecore import geom
from probecore.errors import Cancelled, ProbeError
from probecore.spatial import Coverage, GridIndex, _expand, numbered, present, unique_sorted
from probecore.tech import EPS0_F_PER_UM
from . import edgefield
from .edgefield import MIRROR, OPEN, PLANE

AREA, FRINGE, LATERAL = 0, 1, 2
MECHANISMS = ('area', 'fringe', 'lateral')
ACCURACY = {
    # step: sample distance along an edge in units of the gap to the nearest other layer; many: from this number of samples on
    # (or PER_NET times the number of nets near it, if that is more) a piece of edge gets the geometric mean of the two
    # instead: an average over a long one needs fewer; tile: um
    'coarse': {'step': 1.0, 'minStep': 0.2, 'many': 12, 'tile': 12.0},
    'fine': {'step': 0.5, 'minStep': 0.1, 'many': 100, 'tile': 6.0},
}
PER_NET = 4
SQUARE = 4.0               # um: nets are counted in squares of this size, so a sample can depend on metal that much farther away
TOUCH = 0.05               # layers that touch are kept this far apart, in units of the conductor's thickness
ALIGNED = 0.02            # um: edges of two layers closer than this are one above the other
GOLDEN = 0.6180339887498949
PIECES = 400000           # intervals of metal along rays handled at once by a thread (about 250 bytes each)
# How the field of an edge divides between conductors that end near it. Fitted to 2-D field solutions of two conductors on
# different layers over a plane, in units of the distances and thicknesses involved (docs/METHOD.md, tests/
# test_cross_sections.py); nothing in it belongs to a process.
SIDE = (0.184, 0.178)     # part of a fringe that the end face of the receiving conductor takes: a r / (r + b), r = its thickness / gap
CATCH = (1.05, 0.33)      # reach of the fringe to a plane that ends, in gaps: a + b w / (w + gap)
FACING = (2.83, 1.76)     # ... to a plane that only starts further out: a gap + b thickness
FLUSH = (3.0, 2.33)       # what an edge gives a conductor that ends behind it, and how quickly less with the distance
AROUND = (0.79, 0.164)    # field that goes round a nearer conductor to a deeper one: reach
UNDER = (0.272, 0.125)    # part of the field to a deeper plane that a nearer conductor under the edge takes
BEHIND = 1.384            # reach of a conductor above (below) that lies behind the edge, as part of its surroundings
AHEAD = (0.448, 0.702)    # ... of one in front of it: weight, reach
TALL = (0.754, 2.805)     # its thickness adds to the reach and to its width
CONCAVE = 0.622           # half a cover counts for more than half
FRONT = 1.3               # how far in front of an edge, in gaps, it disturbs the field between the planes above and below it
LID = 0.15                # a lid that goes this far out (in units of its height) squeezes the field like an endless one
CORNER = 0.7              # field missing in the corner between a stack of the edge's own metal and a plane that continues over it
STACK = 0.6               # own metal ending within this many gaps below an edge makes one wall with it
ROUND = 1.5                # width that field coming round its corners adds to a contact, in units of the distance (at most its own)
PAST, PAST_BOTH = 0.6, 0.1  # what gets past a neighbour on the same layer to a nearer / behind a nearer conductor
# metal inside devices (its edges count towards wiring of other layers only):
SEEN = 1.0, 0.1            # a wire is in its view up to this many gaps, and um, to the side
INNER_VIEW = 1.5           # what is around such an edge is looked at up to this many gaps (plus thickness) away
SCREEN = 0.4               # um: metal in every square of this size hides what is behind it
# The convention ``signoff`` (docs/METHOD.md): how a rule-based extractor was seen to count, where that is not what a field solution gives
CONVENTIONS = ('physical', 'signoff')
APART = 4.0                # um: on the same layer nothing is coupled beyond this distance
FINGER = 0.8               # a finger of a capacitor: as much of its length, of both sides together, runs along metal of another net
CHAIN = 6                  # lines after the neighbour that may count as one plate with it




def _chain(q, x0, x1, c, first, n):
    """What follows the neighbour on the layer: gaps and widths of the next ``CHAIN`` pieces of metal per ray (gap inf: none)."""
    gaps, widths = np.full((CHAIN, n), np.inf), np.zeros((CHAIN, n))
    solid = np.nonzero(c >= 0)[0]
    place = np.zeros(len(q) + 1, dtype=np.int64)
    place[solid] = np.arange(len(solid))
    has = np.nonzero(first >= 0)[0]
    at = place[first[has]]
    for k in range(CHAIN):
        ok = at + k + 1 < len(solid)
        has, at = has[ok], at[ok]
        i, j = solid[at + k], solid[at + k + 1]
        ok = q[i] == q[j]
        has, at, i, j = has[ok], at[ok], i[ok], j[ok]
        gaps[k, has], widths[k, has] = np.maximum(x0[j] - x1[i], 0.0), x1[j] - x0[j]
    return gaps, widths


def _merged(q, lo, hi):
    """Intervals ``lo .. hi`` of the lines ``q`` with overlapping ones of a line joined."""
    order = np.lexsort((lo, q))
    q, lo, hi = q[order], lo[order], hi[order]
    if not len(q):
        return q, lo, hi
    line = np.cumsum(np.concatenate([[0], q[1:] != q[:-1]])) * (hi.max() - lo.min() + 1.0)
    far = np.maximum.accumulate(hi + line)
    first = np.nonzero(np.concatenate([[True], (lo + line)[1:] > far[:-1] + 1e-9]))[0]
    return q[first], lo[first], np.maximum.reduceat(hi, first)


def _joined(chain, wb, gap):
    """Width of the neighbour together with what stands close behind it: seen from a distance ``gap`` a row of lines is one plate."""
    out, on = wb.copy(), np.where(np.isfinite(gap), 1.0, 0.0)
    gap = np.where(np.isfinite(gap), gap, 1.0)
    for g, w in zip(*chain):
        there = np.isfinite(g)
        g = np.where(there, g, 0.0)
        on = np.where(there, on / (1.0 + (g / gap) ** 2), 0.0)
        out += on * (g + w)
    return out


def fingers(r, net):
    """Which of these rectangles of a layer run between metal of another net at a distance of about their own width, as the fingers of a capacitor do."""
    size = r[:, 2:] - r[:, :2]
    tall = size[:, 1] >= size[:, 0]
    width, length = size.min(axis=1), size.max(axis=1)
    aside = np.where(tall[:, None], np.array([-1.0, 0.0, 1.0, 0.0]), np.array([0.0, -1.0, 0.0, 1.0]))
    q, i = GridIndex(r).query_pairs(r + 2.0 * width[:, None] * aside, pad=0.0)
    other = net[q] != net[i]
    q, i = q[other], i[other]
    n, a = np.arange(len(q)), np.where(tall[q], 1, 0)
    along = np.clip(np.minimum(r[q][n, a + 2], r[i][n, a + 2]) - np.maximum(r[q][n, a], r[i][n, a]), 0.0, None)
    return np.bincount(q, weights=along, minlength=len(r)) >= FINGER * length


class Sheet(object):
    """The conductors of one layer as disjoint rectangles: wiring first, then what is looked at from the wiring only (``ideal``):
    what is inside devices, and ``fill``.

    The interior of a device left out of the extraction still is metal: it shields, and what a wire has to it is counted.
    Towards whom, is a convention (``earth``): to ground, unless it is the wire's own net - so a sign-off extractor takes an
    ideal cell - or to the net the piece belongs to. The gate region of a transistor drawn in the open always is its net's.
    Fill is a net of its own (``probecore.fill``).

    ``signoff``: the fingers of a capacitor are ground also for the wires of their own net (``finger``), and for the field something else than those are."""

    def __init__(self, ix, lid, net_of, grounded, signoff=False):
        ids = ix.layer_rects[lid]
        ideal = ix.r_ideal[ids] | ix.r_fill[ids]
        wires, inner = ids[~ideal], ids[ideal]
        u = geom.union(ix.R[wires])
        terminal = ix.R[inner[~ix.r_fill[inner]]]
        if grounded and len(terminal):               # a wire drawn over a terminal of the device is the terminal there
            u = geom.slab_boolean(u, terminal, 'not')
        rects, src = [u], [self._sources(ix, wires, u)]
        earth = np.zeros(len(inner), dtype=bool)
        if grounded:
            earth = (~ix.r_gate[inner] | ix.shape_ideal[ix.r_shape[inner]]) & ~ix.r_fill[inner]
        owner = ix.comp[inner] * 2 + earth
        order = np.argsort(owner, kind='mergesort')
        for part in np.split(inner[order], np.nonzero(np.diff(owner[order]))[0] + 1) if len(inner) else []:
            v = geom.union(ix.R[part]) if len(part) > 1 else ix.R[part]
            rects.append(v)
            src.append(self._sources(ix, part, v))
        self.rects = np.concatenate(rects)
        self.n_wires = len(u)
        self.ideal = np.arange(len(self.rects)) >= len(u)
        self.grid = GridIndex(self.rects)
        self._wiring = self._screen = self._sides = None
        self.signoff = signoff
        self._belong(ix, lid, net_of, grounded, np.concatenate(src).astype(np.int64))

    def _belong(self, ix, lid, net_of, grounded, src):
        self.src = src                                          # a rectangle of the index inside each
        self.fill = ix.r_fill[src]
        # of a device, not the gate of a drawn transistor; and fill
        self.inside = self.ideal & (~ix.r_gate[src] | ix.shape_ideal[ix.r_shape[src]] | self.fill)
        self.earth = self.inside & ~self.fill & grounded
        self.comp = ix.comp[src]
        self.net = net_of[self.comp]
        # what is one conductor for the field: the net, or a piece of fill
        self.one = np.where(self.fill, len(net_of) + 1 + ix.r_piece[src], self.net) if self.fill.any() else self.net
        self.finger = self._fingers() if self.signoff and self.earth.any() else np.zeros(len(src), dtype=bool)
        if self.finger.any():
            self.one = np.where(self.finger, len(net_of), self.one)
        self.lid = lid
        self.zb, self.zt = ix.layers[lid].zb, ix.layers[lid].zt

    def _fingers(self):
        k = np.nonzero(self.earth)[0]
        out = np.zeros(len(self.rects), dtype=bool)
        out[k] = fingers(self.rects[k], self.net[k])
        return out

    def after_edit(self, was, ix, net_of, grounded):
        """This sheet for the edited version ``ix`` of the index ``was``, when nothing on the layer has changed; else ``None``."""
        lid, old = self.lid, was.layer_rects[self.lid]
        now = ix.edit.rect_map[old]
        if len(now) != len(ix.layer_rects[lid]) or (now < 0).any() or ix.layers[lid].name != was.layers[lid].name:
            return None
        for name in ('r_ideal', 'r_gate', 'r_fill'):
            if (getattr(was, name)[old] != getattr(ix, name)[now]).any():
                return None
        inner = was.r_ideal[old] | was.r_fill[old]
        if (was.shape_ideal[was.r_shape[old[inner]]] != ix.shape_ideal[ix.r_shape[now[inner]]]).any():
            return None
        a, b = was.comp[old[inner]], ix.comp[now[inner]]           # what is one piece of a device still is, and nothing more
        if not len(unique_sorted(a)) == len(unique_sorted(b)) == len(unique_sorted(a * ix.n_comp + b)):
            return None
        out = copy.copy(self)                                      # with what has been worked out from its rectangles
        out._belong(ix, lid, net_of, grounded, ix.edit.rect_map[self.src])
        return out

    def where_wires(self):
        """The wiring for a quick look and for a thorough one."""
        if self._wiring is None:
            u = self.rects[:self.n_wires]
            self._wiring = Coverage(u), GridIndex(u)
        return self._wiring

    def sides_inside(self):
        """Outlines of the metal inside devices, as ``geom.exposed_edges`` gives them."""
        if self._sides is None:
            k = np.nonzero(self.inside)[0]
            E = geom.exposed_edges(self.rects[k]) if len(k) else np.zeros((0, 7))
            E[:, 6] = k[E[:, 6].astype(np.int64)]
            self._sides = E
        return self._sides

    def screen(self):
        if self._screen is None:
            self._screen = Coverage(self.rects, square=SCREEN)
        return self._screen

    @staticmethod
    def _sources(ix, ids, u):
        if not len(u):
            return np.zeros(0, dtype=np.int64)
        R = ix.R[ids]
        ctr = np.stack([0.5 * (u[:, 0] + u[:, 2]), 0.5 * (u[:, 1] + u[:, 3])], axis=1)
        out = np.full(len(u), -1, dtype=np.int64)
        q, i = GridIndex(R).query_pairs(np.concatenate([ctr, ctr], axis=1), pad=1e-7)
        out[q] = ids[i]
        for k in np.nonzero(out < 0)[0]:
            d = np.hypot(np.maximum(np.maximum(R[:, 0] - ctr[k, 0], ctr[k, 0] - R[:, 2]), 0),
                         np.maximum(np.maximum(R[:, 1] - ctr[k, 1], ctr[k, 1] - R[:, 3]), 0))
            out[k] = ids[int(np.argmin(d))]
        return out

    def __len__(self):
        return len(self.rects)


class Rays(object):
    """Points on edges with the outward normal (one of +x, -x, +y, -y)."""

    def __init__(self, x, y, nx, ny):
        self.x, self.y, self.nx, self.ny = x, y, nx, ny
        self.n = len(x)

    def part(self, k):
        return Rays(self.x[k], self.y[k], self.nx[k], self.ny[k])

    def boxes(self, lo, hi):
        ax, ay = self.x + self.nx * lo, self.y + self.ny * lo
        bx, by = self.x + self.nx * hi, self.y + self.ny * hi
        return np.stack([np.minimum(ax, bx), np.minimum(ay, by), np.maximum(ax, bx), np.maximum(ay, by)], axis=1)

    def spans(self, q, r):
        """Distance interval of rectangles ``r`` along rays ``q``."""
        nx, ny = self.nx[q], self.ny[q]
        near = np.where(nx > 0, r[:, 0], np.where(nx < 0, -r[:, 2], np.where(ny > 0, r[:, 1], -r[:, 3])))
        far = np.where(nx > 0, r[:, 2], np.where(nx < 0, -r[:, 0], np.where(ny > 0, r[:, 3], -r[:, 1])))
        at = nx * self.x[q] + ny * self.y[q]
        return near - at, far - at


def visible(rays, sheets, lo, hi, seen=None):
    """What is met first along the stacking direction at every distance from ``lo`` to ``hi`` along each ray.

    ``sheets``: nearest layer first. Returns arrays sorted by ray and distance: ray, start, end, position in ``sheets``
    (-1: nothing) and rectangle number in that sheet; touching pieces of one conductor are one piece."""
    n = rays.n
    parts = []
    boxes = rays.boxes(lo, hi)
    for c, sheet in enumerate(sheets):
        q, i = sheet.grid.query_pairs(boxes, pad=0.0)
        if not len(q):
            continue
        a, b = rays.spans(q, sheet.rects[i])
        a, b = np.maximum(a, lo[q]), np.minimum(b, hi[q])
        ok = b - a > 1e-6
        parts.append((q[ok], a[ok], b[ok], 2 * c + sheet.ideal[i[ok]], i[ok]))
    base = np.arange(n)
    if parts:
        Q, A, B, C, I = (np.concatenate([p[k] for p in parts]) for k in range(5))
        if seen is not None:
            seen[0] += len(Q)
    else:
        Q, A, B, C, I = (np.zeros(0, dtype=t) for t in (np.int64, float, float, np.int64, np.int64))
    eq, ex = np.concatenate([base, base, Q, Q]), np.concatenate([lo, hi, A, B])
    span = float((hi - lo).max()) + 1.0 if n else 1.0
    order = np.argsort(eq * span + (ex - lo[eq]), kind='mergesort')
    at = np.empty(len(order), dtype=np.int64)
    at[order] = np.arange(len(order))
    eq, ex = eq[order], ex[order]
    m = len(eq)
    wide = np.zeros(m, dtype=bool)
    wide[:-1] = (eq[1:] == eq[:-1]) & (ex[1:] - ex[:-1] > 1e-9)
    # how many pieces of every sheet are open at a place, two bits each: the lowest one set is the nearest
    pa, pb = at[2 * n:2 * n + len(Q)], at[2 * n + len(Q):]
    names, code = numbered(C)
    open_ = np.zeros((len(names) // 26 + 1, m))
    for word in range(len(open_)):
        k = np.nonzero(code // 26 == word)[0]
        weight = 4.0 ** (code[k] % 26)
        open_[word, pa[k]], open_[word, pb[k]] = weight, -weight
    cls, item = np.full(m, -1, dtype=np.int64), np.full(m, -1, dtype=np.int64)
    left = wide.copy()
    for word in range(len(open_)):
        state = np.cumsum(open_[word]).astype(np.int64)
        k = np.nonzero(left & (state > 0))[0]
        cls[k] = (np.frexp((state[k] & -state[k]).astype(float))[1] - 1) // 2 + 26 * word
        left[k] = False
    # the piece itself: the last one of its sheet that has begun (pieces of a sheet lie side by side)
    k = np.nonzero(cls >= 0)[0]
    pieces = order[(order >= 2 * n) & (order < 2 * n + len(Q))] - 2 * n                # in the order they begin
    pieces = pieces[np.argsort(code[pieces].astype(np.int16), kind='mergesort')]
    begun = code[pieces] * m + pa[pieces]
    item[k] = I[pieces[np.searchsorted(begun, cls[k] * m + k, side='right') - 1]]
    cls[k] = names[cls[k]]
    k = np.nonzero(wide)[0]
    q, x0, x1, cls, item = eq[k], ex[k], ex[k + 1], cls[k], item[k]
    # one conductor: same sheet, wiring or interior, same component
    comp = np.full(len(k), -1, dtype=np.int64)
    for c in present(cls[cls >= 0]):
        s = cls == c
        comp[s] = sheets[int(c) // 2].one[np.clip(item[s], 0, len(sheets[int(c) // 2]) - 1)]
    first = np.ones(len(k), dtype=bool)
    first[1:] = (q[1:] != q[:-1]) | (cls[1:] != cls[:-1]) | (comp[1:] != comp[:-1])
    f = np.nonzero(first)[0]
    last = np.append(f[1:], len(k)) - 1
    return q[f], x0[f], x1[last], np.where(cls[f] >= 0, cls[f] // 2, -1), item[f]


def _dim(x, s, gap):
    """How much less reaches a distance ``x`` past a neighbour at ``s`` on the edge's own layer."""
    gap = np.where(np.isfinite(gap), gap, 1.0)
    s = np.where(np.isfinite(s), s, 0.0)
    return np.minimum((s + gap) / (np.maximum(x, 0.0) + gap), 1.0)


def _shares(q, x0, x1, c, gap, thick, w, t, s, sb):
    """What part of an edge's fringe lands on every visible piece, and the part it would get if it went on for ever.

    Sorted by ray and distance; ``gap``: height of the edge's face over the piece (inf: nothing there), ``thick``: thickness
    of the piece's conductor, ``w``, ``t``: width and thickness of the edge's own conductor,
    ``s``, ``sb``: distance of the neighbour on its layer, in front of the edge and behind it."""
    n = len(q)
    if not n:
        return np.zeros(0), np.zeros(0)
    same = np.zeros(n, dtype=bool)
    same[1:] = q[1:] == q[:-1]
    before = np.where(same, np.roll(gap, 1), np.inf)
    after = np.where(np.roll(same, -1), np.roll(gap, -1), np.nan)
    met = np.where(same, np.roll(thick, 1), 0.0)
    a, b = np.maximum(x0, 0.0), np.maximum(x1, 0.0)
    with np.errstate(invalid='ignore', over='ignore', divide='ignore'):
        side = SIDE[0] * (thick / gap) / (thick / gap + SIDE[1])
        reach = (CATCH[0] + CATCH[1] * w / (w + gap)) * gap
        left = lambda x: 1.0 / (1.0 + x / reach)
        around = lambda x, by: 1.0 / (1.0 + AROUND[0] * x / (gap + AROUND[1] * by))
        under = UNDER[0] / (1.0 + UNDER[1] * w / gap)
        down = np.where(x0 >= 0, around(a, met) * (1.0 - under), 1.0 - under * around(-np.minimum(x0, 0.0), met))
        S = np.where(before < gap, down, np.where(x0 <= ALIGNED, 1.0, 1.0 / (1.0 + a / (FACING[0] * gap + FACING[1] * np.minimum(thick, t)))))
        following = np.where(np.roll(same, -1), np.roll(thick, -1), 0.0)
        E = np.where(np.isnan(after) & (c < 0), 0.0,
                     np.where(after < gap, np.minimum(around(b, following), S), S * (1.0 - side) * left(b) / left(a)))
        out = np.maximum(S - E, 0.0)
        back = np.where(thick > 0, FLUSH[0] * side / (1.0 + np.maximum(-x1, 0.0) / (FLUSH[1] * gap)) * gap / (gap + w), 0.0)
    out = np.where(x1 > ALIGNED, out, back)
    past = (a >= s - 1e-6) & (x1 > ALIGNED)
    out = np.where(past, out * np.where(before < gap, PAST_BOTH, np.where(before > gap, PAST, 1.0)) * _dim(a, s, gap), out)
    hidden = (x1 <= ALIGNED) & (-x1 >= sb - 1e-6)
    out = np.where(hidden, out * PAST * _dim(-x1, sb, gap), out)
    out = np.where(np.isfinite(gap), out, 0.0)
    # what nearer pieces of the same or a nearer layer have taken is not there for those behind them
    begin = np.nonzero(~same)[0][np.cumsum(~same) - 1]
    lit = np.ones(n)
    for level in present(c[c >= 0]):
        taken = np.where((c >= 0) & (c <= level) & (x1 > ALIGNED), out, 0.0)
        total = np.cumsum(taken) - taken
        m = c == level
        lit[m] = np.clip(1.0 - (total - total[begin]), 0.0, 1.0)[m]
    out = np.where(x1 > ALIGNED, out * lit, out)
    return out, np.where(np.isfinite(gap) & (x1 > ALIGNED), np.clip(S, 0.0, 1.0), 0.0)


def _surroundings(q, c, own, x0, x1, thick, dim, high, n, base):
    """How much of the field above (below) an edge is as if there were a plane at the height of each layer.

    ``c``: layer of every piece (nearest = 0, -1 = nothing), ``own``: metal of the edge's own net, ``high``: distance between
    the edge and what is on its other side. Returns rows ``(ray, weight, plane)`` that add up to 1 per ray, with ``base`` for
    "nothing nearer than the last plane" and ``base + 1 + layer`` for own metal behind the edge (a mirror: it takes no field)."""
    k = np.nonzero(c >= 0)[0]
    rays, weights, planes = [], [], []
    rest = np.ones(n)
    if len(k):
        H = high[q[k]] + TALL[0] * thick[k]
        tall = TALL[1] * thick[k]
        behind = lambda x: 1.0 / (1.0 + np.maximum(x, 0.0) / (BEHIND * H))
        ahead = lambda x: 1.0 / (1.0 + (np.maximum(x, 0.0) / (AHEAD[1] * H)) ** 2)
        B = np.where(x0[k] < 0, behind(-x1[k]) - behind(-x0[k] + tall), 0.0) * dim[k]
        F = np.where(x1[k] > 0, ahead(x0[k]) - ahead(x1[k] + tall), 0.0) * dim[k]
        code = (q[k] * (base + 1) + c[k]) * 2 + own[k]
        used, inv = numbered(code)
        B = np.clip(np.bincount(inv, weights=B), 0.0, 1.0) ** CONCAVE
        F = (AHEAD[0] * np.clip(np.bincount(inv, weights=F), 0.0, 1.0)) ** CONCAVE
        W = np.clip(1.0 - (1.0 - B) * (1.0 - F), 0.0, 1.0 - 1e-9)
        ray, layer, mine = used // 2 // (base + 1), used // 2 % (base + 1), used % 2 == 1
        # nearest first: what one layer leaves is seen by the next
        logs = np.log(1.0 - W)
        run = np.cumsum(logs) - logs
        first = np.ones(len(used), dtype=bool)
        first[1:] = ray[1:] != ray[:-1]
        run = run - run[first][np.cumsum(first) - 1]
        W = W * np.exp(run)
        rest = np.exp(np.bincount(ray, weights=logs, minlength=n))
        mirror = np.where(mine, B / np.maximum(B + F, 1e-12), 0.0)
        rays, weights, planes = [ray, ray], [W * (1.0 - mirror), W * mirror], [layer, base + 1 + layer]
    rays.append(np.arange(n)); weights.append(rest); planes.append(np.full(n, base, dtype=np.int64))
    return np.concatenate(rays), np.concatenate(weights), np.concatenate(planes)


def _cross(qa, qb, n, a=None, b=None):
    """Pairs (i, j) of two lists sorted by ray with the same ray; ``a``, ``b``: only these entries."""
    if a is not None:
        a, b = np.nonzero(a)[0], np.nonzero(b)[0]
        i, j = _cross(qa[a], qb[b], n)
        return a[i], b[j]
    cb = np.bincount(qb, minlength=n)
    sb = np.cumsum(cb) - cb
    reps = cb[qa]
    i = np.repeat(np.arange(len(qa)), reps)
    j = np.repeat(sb[qa], reps) + np.arange(len(i)) - np.repeat(np.cumsum(reps) - reps, reps)
    return i, j


def dice(*columns):
    """A number between 0 and 1 for every row, from its coordinates (um) only."""
    h = np.zeros(len(columns[0]), dtype=np.uint64)
    with np.errstate(over='ignore'):
        for v in columns:
            h ^= np.round(np.asarray(v, dtype=float) * 1e4).astype(np.int64).astype(np.uint64)
            h = (h ^ (h >> np.uint64(30))) * np.uint64(0xbf58476d1ce4e5b9)
            h = (h ^ (h >> np.uint64(27))) * np.uint64(0x94d049bb133111eb)
            h ^= h >> np.uint64(31)
    return h.astype(float) / 2.0 ** 64


class Records(object):
    """Parallel arrays. ``a``: layer, item (rectangle of its sheet); ``b`` the same, layer -1 = substrate; ``unit``: the edge
    (for ``AREA`` the tile) of the layer ``unit_lid`` the record was made from."""
    FIELDS = ('mech', 'a_lid', 'a_item', 'b_lid', 'b_item', 'c', 'gap', 'ax', 'ay', 'bx', 'by', 'unit', 'unit_lid')

    def __init__(self, **cols):
        self.__dict__.update(cols)

    def __len__(self):
        return len(self.c)

    @classmethod
    def join(cls, parts):
        parts = [p for p in parts if p is not None and len(p)]
        if not parts:
            return cls(**dict((k, np.zeros(0, dtype=float if k in ('c', 'gap', 'ax', 'ay', 'bx', 'by') else np.int64))
                              for k in cls.FIELDS))
        return cls(**dict((k, np.concatenate([getattr(p, k) for p in parts])) for k in cls.FIELDS))

    def nbytes(self):
        return sum(getattr(self, k).nbytes for k in self.FIELDS)

    def take(self, m):
        return Records(**dict((k, getattr(self, k)[m]) for k in self.FIELDS))


class Distances(object):
    """How far from an edge its field is followed; heights only."""

    def __init__(self, ix):
        self.ix = ix
        self.sub_z = ix.tech.substrate_top()

    def _height(self, lid):
        layer = self.ix.layers[lid]
        return layer.zb, layer.zt

    def smax(self, lid):
        """How far away a neighbour on the same layer still couples."""
        zb, zt = self._height(lid)
        return 0.35 * (zt - zb) + 1.7 * max(zb - self.sub_z, 0.0) + 0.35

    def reach(self, lid):
        """How far in front of an edge conductors of other layers are looked for."""
        zb, zt = self._height(lid)
        return min(1.2 * max(zb - self.sub_z, zt - zb) + 0.2, 6.0)

    def back(self, lid):
        """How far behind an edge its own layer / the other layers are looked at."""
        zb, zt = self._height(lid)
        t = zt - zb
        return max(20.0 * t, 5.0), min(3.0 * (max(zb - self.sub_z, 0.05) + t), 8.0)

    def influence(self):
        """A change of the layout further away than this leaves the capacitance of a conductor alone."""
        lids = [k for k, l in enumerate(self.ix.layers) if l.is_conductor and len(self.ix.layer_rects[k])]
        return max([max(self.smax(k), self.reach(k)) + max(self.back(k)) for k in lids] + [1.0]) + SQUARE

    def sight(self):
        """How far away a conductor still counts for a net, on its layer or another one. What is farther off can matter only through
        the width of something between, or by moving the samples on a long edge that comes by - less than the model resolves.
        ``influence`` is the distance without any such remainder."""
        lids = [k for k, layer in enumerate(self.ix.layers) if layer.is_conductor]
        return max([max(self.smax(k), self.reach(k), self.back(k)[1]) for k in lids] + [1.0])


class Outlines(Distances):
    def __init__(self, ix, accuracy='coarse', folder=None, before=None):
        """``before``: the outlines of the layout that ``ix`` is an edit of; layers without a change are taken from there."""
        self.ix = ix
        self.accuracy = accuracy if accuracy in ACCURACY else 'coarse'
        self.spec = ACCURACY[self.accuracy]
        self.sub_z = ix.tech.substrate_top()
        self.field = edgefield.EdgeField(ix.tech, folder)
        mode = str(ix.options.get('deviceCoupling') or 'ground').lower()
        if mode not in ('ground', 'nets'):
            raise ProbeError('RCP-E4001', 'deviceCoupling must be ground or nets')
        number = dict((name, k) for k, name in enumerate(ix.net_comps))
        self.net_of = np.array([number[name] for name in ix.comp_name], dtype=np.int64)       # pieces joined by name are one net
        view = str(ix.options.get('convention') or 'physical').lower()
        if view not in CONVENTIONS:
            raise ProbeError('RCP-E4001', 'convention must be one of: %s' % ', '.join(CONVENTIONS))
        self.signoff = view == 'signoff'
        self.poly = np.append([l.kind == 'poly' for l in ix.layers], False)
        self.diffusion = np.append([l.kind == 'diffusion' for l in ix.layers], False)
        self.sheets, same = {}, set()
        for lid, layer in enumerate(ix.layers):
            if layer.is_conductor and len(ix.layer_rects[lid]):
                old = before.sheets.get(lid) if before is not None and ix.edit is not None and len(ix.layers) == len(before.ix.layers) else None
                again = old.after_edit(before.ix, ix, self.net_of, mode == 'ground') if old is not None else None
                self.sheets[lid] = again if again is not None else Sheet(ix, lid, self.net_of, mode == 'ground', self.signoff)
                if again is not None:
                    same.add(lid)
        self.lids = sorted(self.sheets, key=lambda k: self.sheets[k].zb)
        self.lock = threading.RLock()
        self.block, self._where = {}, None
        self.wires, self.edges = {}, {}                  # outlines of the wiring; those and what counts of the metal inside devices
        for lid in self.lids:
            s = self.sheets[lid]
            if lid in same:
                self.wires[lid] = before.wires[lid]
            else:
                self.wires[lid] = geom.exposed_edges(s.rects[:s.n_wires]) if s.n_wires else np.zeros((0, 7))
        for lid in self.lids:
            inner = self._inner_edges(lid)
            self.edges[lid] = np.concatenate([self.wires[lid], inner]) if len(inner) else self.wires[lid]
        self.cuts, self.wall = {}, {}
        if str(ix.options.get('contactCoupling') or 'count').lower() != 'none':
            for lid, l in enumerate(ix.layers):
                over = [ix.tech.layer(n).zb for n in l.upper if ix.tech.layer(n) is not None and ix.tech.layer(n).zb is not None]
                if l.is_cut and over and any(self.diffusion[ix.layer_id[n]] for n in l.lower if n in ix.layer_id):
                    self.cuts[lid], self.wall[lid] = self._contacts(lid), min(over)          # contacts, and how high they go

    def _inner_edges(self, lid):
        """Edges of the metal inside devices, and of fill, where wiring of another layer is in their view. A device's own capacitances
        are its model's, but the field between the sides of its metal and a wire above or below it is not in it."""
        E = self.sheets[lid].sides_inside()
        if not len(E) or not any(v.n_wires for n, v in self.sheets.items() if n != lid):
            return np.zeros((0, 7))
        fill = self.sheets[lid].fill[E[:, 6].astype(np.int64)]
        return np.concatenate([self._in_view(lid, E[m], pieces) for m, pieces in ((~fill, False), (fill, True)) if m.any()])

    def _in_view(self, lid, E, fill):
        """The parts of the edges ``E`` of a layer that wiring of other layers has in view. ``fill``: they are of fill. Its pieces stand in line
        from layer to layer with nothing between the stacks, so none is hidden by another, and they are looked at as far as wires are."""
        s = self.sheets[lid]
        along = E[:, 5] != 0                                              # horizontal ones
        parts = []
        for side in (self.above(lid), self.below(lid)):
            screens, left = [], np.arange(len(E))                          # those that not all is hidden from yet
            for v in side:
                if v.n_wires and len(left):
                    pad = max(self.reach(lid), self.back(lid)[1]) if fill else \
                        min(self.reach(lid), SEEN[0] * max(v.zb - s.zt, s.zb - v.zt) + SEEN[1])
                    roughly, exactly = v.where_wires()
                    e = left[roughly.near(E[left, :4], pad)]
                    q, i = exactly.query_pairs(E[e, :4], pad=pad)
                    q, r = e[q], v.rects[i]
                    lo = np.maximum(np.where(along[q], r[:, 0], r[:, 1]) - pad, np.where(along[q], E[q, 0], E[q, 1]))
                    hi = np.minimum(np.where(along[q], r[:, 2], r[:, 3]) + pad, np.where(along[q], E[q, 2], E[q, 3]))
                    q, lo, hi = _merged(q, lo, hi)
                    for screen in screens:
                        boxes = np.where(along[q, None], np.column_stack([lo, E[q, 1], hi, E[q, 3]]), np.column_stack([E[q, 0], lo, E[q, 2], hi]))
                        open_ = ~screen.screen().full(boxes)
                        q, lo, hi = q[open_], lo[open_], hi[open_]
                    parts.append((q, lo, hi))
                if not fill:
                    screens.append(v)
                    left = left[~v.screen().full(E[left, :4])]
        if not parts:
            return np.zeros((0, 7))
        q, lo, hi = _merged(*(np.concatenate([p[n] for p in parts]) for n in range(3)))
        long_ = hi - lo > 0.5 * (s.zt - s.zb)                                # not the ends of fingers
        q, lo, hi = q[long_], lo[long_], hi[long_]
        out = E[q]
        for a, b in ((0, 2), (1, 3)):
            m = along[q] == (a == 0)
            out[m, a], out[m, b] = lo[m], hi[m]
        return out

    # ------------------------------------------------------------------ distances
    def below(self, lid):
        """Sheets under a layer, nearest first."""
        zb = self.sheets[lid].zb
        return [self.sheets[k] for k in reversed(self.lids) if k != lid and self.sheets[k].zt <= zb + 1e-6]

    def above(self, lid):
        zt = self.sheets[lid].zt
        return [self.sheets[k] for k in self.lids if k != lid and self.sheets[k].zb >= zt - 1e-6]

    def in_silicon(self, lid):
        """Diffusion: what it has to the bulk is a junction, part of the device model."""
        return self.ix.layers[lid].kind == 'diffusion' or self.sheets[lid].zb <= self.sub_z + 1e-3

    def windows(self, lid, which=None):
        """The boxes the records of edges are made from: whatever does not touch it has no part in them."""
        E = self.edges[lid] if which is None else self.edges[lid][which]
        ahead, behind = max(self.smax(lid), self.reach(lid)), max(self.back(lid))
        out = E[:, :4].copy()
        for k in (0, 1):
            n = E[:, 4 + k]
            out[:, k] -= np.where(n > 0, behind, np.where(n < 0, ahead, 0.0))
            out[:, 2 + k] += np.where(n > 0, ahead, np.where(n < 0, behind, 0.0))
        return out

    # ------------------------------------------------------------------ edges
    def _who_is_where(self):
        """The nets in every square of ``SQUARE`` um, over all layers: ``(low corner, squares, first entry of each, nets)``."""
        if self._where is None:
            low = np.floor(np.min([s.rects[:, :2].min(axis=0) for s in self.sheets.values()], axis=0) / SQUARE) * SQUARE
            size = np.floor((np.max([s.rects[:, 2:].max(axis=0) for s in self.sheets.values()], axis=0) - low) / SQUARE).astype(np.int64) + 1
            seen = []
            for s in self.sheets.values():
                a, b = (np.floor((c - low) / SQUARE).astype(np.int64) for c in (s.rects[:, :2], s.rects[:, 2:]))
                r, x, y = _expand(a[:, 0], a[:, 1], b[:, 0], b[:, 1])
                seen.append(unique_sorted((x * size[1] + y) * (len(self.net_of) + 1) + np.where(s.earth, len(self.net_of), s.net)[r]))
            square, net = np.divmod(unique_sorted(np.concatenate(seen)), len(self.net_of) + 1)
            self._where = low, size, np.searchsorted(square, np.arange(size[0] * size[1] + 1)), net
        return self._where

    def _nets_near(self, lid, E, t0, t1):
        """How many nets the pieces ``t0 .. t1`` of the edges ``E`` have within reach, roughly."""
        if not len(E):
            return np.zeros(0)
        near, along = self.reach(lid), E[:, 5] != 0
        low, size, first, net = self._who_is_where()
        cell = lambda v, axis: np.clip(np.floor((v - low[axis]) / SQUARE), 0, size[axis] - 1).astype(np.int64)
        q, x, y = _expand(cell(np.where(along, t0, E[:, 0] - near), 0), cell(np.where(along, E[:, 1] - near, t0), 1),
                          cell(np.where(along, t1, E[:, 0] + near), 0), cell(np.where(along, E[:, 1] + near, t1), 1))
        square = x * size[1] + y
        count = first[square + 1] - first[square]
        at = np.repeat(first[square] - np.cumsum(count) + count, count) + np.arange(count.sum())
        found = unique_sorted(np.repeat(q, count) * (len(self.net_of) + 1) + net[at])
        return np.bincount(found // (len(self.net_of) + 1), minlength=len(E))

    def _sample(self, lid, which):
        """Sample points on the edges ``which`` of a layer: split where the neighbour on the layer changes."""
        sheet, E = self.sheets[lid], self.edges[lid][which]
        smax = self.smax(lid)
        horizontal = E[:, 5] != 0
        lo = np.where(horizontal, E[:, 0], E[:, 1])
        hi = np.where(horizontal, E[:, 2], E[:, 3])
        n = len(E)
        win = np.stack([np.minimum(E[:, 0], E[:, 0] + E[:, 4] * smax), np.minimum(E[:, 1], E[:, 1] + E[:, 5] * smax),
                        np.maximum(E[:, 2], E[:, 2] + E[:, 4] * smax), np.maximum(E[:, 3], E[:, 3] + E[:, 5] * smax)], axis=1)
        outer = np.nonzero(which < len(self.wires[lid]))[0]                       # those inside devices are not split: there are many alike
        q, i = sheet.grid.query_pairs(win[outer], pad=0.0)
        q, r = outer[q], sheet.rects[i]
        a = np.where(horizontal[q], r[:, 0], r[:, 1])
        b = np.where(horizontal[q], r[:, 2], r[:, 3])
        eq = np.concatenate([np.arange(n), np.arange(n), q, q])
        et = np.concatenate([lo, hi, np.clip(a, lo[q], hi[q]), np.clip(b, lo[q], hi[q])])
        order = np.lexsort((et, eq))
        eq, et = eq[order], et[order]
        k = np.nonzero((eq[1:] == eq[:-1]) & (et[1:] - et[:-1] > 1e-6))[0]
        e, t0, t1 = eq[k], et[k], et[k + 1]
        gaps = [sheet.zb - s.zt for s in self.below(lid)[:1]] + [s.zb - sheet.zt for s in self.above(lid)[:1]]
        step = max(self.spec['step'] * min(gaps + [max(sheet.zb - self.sub_z, 0.05)]), self.spec['minStep'])
        count = np.maximum(1, np.ceil((t1 - t0) / step - 1e-6))
        long_ = np.nonzero(count > self.spec['many'])[0]
        enough = np.full(len(count), float(self.spec['many']))
        nets = self._nets_near(lid, E[e[long_]], t0[long_], t1[long_])
        enough[long_] *= 2.0 ** np.ceil(np.log2(np.maximum(PER_NET * nets / enough[long_], 1.0)))         # steps: one net more changes nothing
        count = np.ceil(np.sqrt(count * np.minimum(count, enough)) - 1e-6).astype(np.int64)
        inner, fill = which[e] >= len(self.wires[lid]), sheet.fill[E[e, 6].astype(np.int64)]
        count[inner] = np.ceil(np.sqrt(count[inner] / np.where(fill[inner], 1.0, 3.0)) - 1e-6)                # there are many alike
        row = np.repeat(np.arange(len(k)), count)
        j = np.arange(len(row)) - np.repeat(np.cumsum(count) - count, count)
        cell = (t1 - t0)[row] / count[row]
        # low-discrepancy places inside the cells: regular ones would beat with regular wiring underneath
        off = np.where(count[row] > 1, np.mod(0.5 + GOLDEN * j, 1.0), 0.5)
        # rows of equal pieces along a wire would all miss it, or all hit it, at the same place: elsewhere on each
        turn = np.zeros(len(k))
        turn[fill] = dice(*np.append(E[e[fill], :4], t0[fill, None], axis=1).T)
        off = np.mod(off + turn[row], 1.0)
        t = t0[row] + (j + off) * cell
        e = e[row]
        x = np.where(horizontal[e], t, E[e, 0])
        y = np.where(horizontal[e], E[e, 1], t)
        return Rays(x, y, E[e, 4], E[e, 5]), cell, which[e]

    def edge_records(self, lid, which=None, cancelled=None, draft=None):
        """Records of the edges ``which`` (numbers into ``self.edges[lid]``) of one layer; ``unit`` = edge number."""
        E = self.edges[lid]
        which = np.arange(len(E)) if which is None else np.asarray(which, dtype=np.int64)
        out = []
        for a in range(0, len(which), 4000):
            rays, length, edge = self._sample(lid, which[a:a + 4000])
            k = 0
            while k < rays.n:
                if cancelled is not None and cancelled():
                    raise Cancelled()
                size = self.block.get(lid, 2000)
                part = slice(k, k + size)
                seen = [0]
                out.append(self._edges(lid, Rays(rays.x[part], rays.y[part], rays.nx[part], rays.ny[part]), length[part], edge[part], seen, cancelled, draft))
                k += size
                # as many at once as keep about this many pieces of metal in memory
                self.block[lid] = int(np.clip(size * PIECES / max(seen[0], 1), 0.25 * size, 4 * size).clip(100, 30000))
        return Records.join(out)

    def _edges(self, lid, rays, length, edge, seen, cancelled, draft=None):
        sheet, layer = self.sheets[lid], self.ix.layers[lid]
        t = sheet.zt - sheet.zb
        smax, reach = self.smax(lid), self.reach(lid)
        back, deep = self.back(lid)
        full = lambda v: np.full(rays.n, float(v))
        # ---- this layer: own width behind the edge, the neighbour in front of it
        q, x0, x1, c, item = visible(rays, [sheet], full(-back), full(smax))
        own = (x0 < -1e-4) & (x1 > -1e-4) & (c >= 0)
        w = np.full(rays.n, 1e-3)
        w[q[own]] = -x0[own]
        shut = np.zeros(rays.n, dtype=bool)
        shut[q[own & (x1 > 1e-4)]] = True                 # runs into the interior of a device: not an edge at all
        ahead = np.nonzero((x0 > -1e-4) & (c >= 0) & (x1 > 1e-4))[0]
        first = np.full(rays.n, -1, dtype=np.int64)
        first[q[ahead][::-1]] = ahead[::-1]
        has = first >= 0
        s, wb, nbr = np.full(rays.n, np.inf), np.full(rays.n, t), np.full(rays.n, -1, dtype=np.int64)
        s[has], nbr[has] = np.maximum(x0[first[has]], 0.0), item[first[has]]
        wb[has] = np.where(x1[first[has]] >= smax - 1e-9, 20.0 * t, x1[first[has]] - x0[first[has]])
        chain = _chain(q, x0, x1, c, first, rays.n)
        sb = np.full(rays.n, np.inf)
        other = np.nonzero((c >= 0) & (x1 < -1e-4))[0]                       # sorted: the last one of a ray is the nearest
        sb[q[other]] = -x1[other]
        mine = sheet.one[sheet_item_of(self, lid, edge)]
        shut |= has & (s < 1e-4)                          # touches something: covered metal
        keep = np.nonzero(~shut)[0]
        if not len(keep):
            return None
        rays = Rays(rays.x[keep], rays.y[keep], rays.nx[keep], rays.ny[keep])
        length, edge, w, s, sb, wb, nbr, mine = (v[keep] for v in (length, edge, w, s, sb, wb, nbr, mine))
        chain = [v[:, keep] for v in chain]
        inner = edge >= len(self.wires[lid])
        n = rays.n
        aitem = sheet_item_of(self, lid, edge)
        # ---- drawn -> actual size
        bias = layer.width_bias(w, s)
        nbias = layer.width_bias(wb, s)
        half = 0.5 * bias
        sr = np.where(np.isfinite(s), np.maximum(s - half - 0.5 * nbias, 0.2 * np.where(np.isfinite(s), s, 1.0)), s)
        wr, wbr = np.maximum(w + bias, 0.3 * w), np.maximum(wb + nbias, 0.3 * wb)
        # ---- the other layers
        high = max(sheet.zb - self.sub_z, 0.05)
        near = INNER_VIEW * (max([v.zb - sheet.zt for v in self.above(lid)[:1]] + [sheet.zb - v.zt for v in self.below(lid)[:1]] + [t]) + t)
        device = inner & ~sheet.fill[aitem]
        behind = np.where(device, -min(deep, near), -deep)
        front = np.where(device, min(reach, near), reach)
        lows, highs = self.below(lid), self.above(lid)
        below = self._pieces(rays, lows, behind, front, sheet.zb, -1, t, wr, s, sb, seen)
        above = self._pieces(rays, highs, behind, front, sheet.zt, +1, t, wr, s, sb, seen)
        zs_b = np.array([z.zt for z in lows] + [self.sub_z])        # the last one: position -1
        zs_a = np.array([z.zb for z in highs] + [np.inf])
        # what the edge "sees" as its surroundings: planes at these heights; mirrors half way to its own metal there
        low, peak = sheet.zb - TOUCH * t, sheet.zt + TOUCH * t
        B = [(PLANE, min(z, low)) for z in zs_b[:-1]] + [(PLANE, min(self.sub_z, sheet.zb - 0.05))] + [(MIRROR, min(0.5 * (z + sheet.zb), low)) for z in zs_b[:-1]]
        A = [(PLANE, max(z, peak)) for z in zs_a[:-1]] + [(OPEN, 0.0)] + [(MIRROR, max(0.5 * (z + sheet.zt), peak)) for z in zs_a[:-1]]
        wall_b, cover_b, out_b = self._own(below, lows, mine, w)
        wall_a, cover_a, out_a = self._own(above, highs, mine, w)
        cb, ca = self._context(below, wall_b, np.full(n, high), len(lows)), self._context(above, wall_a, np.full(n, high + t), len(highs))
        silicon = self.in_silicon(lid)
        out = []
        dense = [wbr, wbr]
        if device.any():
            nearest = [np.full(n, np.inf), np.full(n, np.inf)]
            for v, side in zip(nearest, (below, above)):
                k = np.isfinite(side['gap']) & (side['share'] > 0.05)
                np.minimum.at(v, side['q'][k], side['gap'][k])
            dense = [np.where(device, _joined(chain, wb, v) + nbias, wbr) for v in nearest]
        size = (sr, wr, wbr)
        row_a, far_a = self._lid(above, n)
        row_b, far_b = self._lid(below, n)
        lid_a = (np.where(row_a >= 0, zs_a[above['c'][row_a]], np.inf), far_a, (row_a >= 0) & above['own'][row_a])
        lid_b = (np.where(row_b >= 0, zs_b[below['c'][row_b]], self.sub_z), np.where(row_b >= 0, far_b, np.inf), (row_b >= 0) & below['own'][row_b])
        # fringe down / up
        for side, sheets_, other, cover, sticks, back, sign, col, lid_ in ((below, lows, ca, cover_b, out_b, wall_a, -1, 0, lid_a),
                                                                             (above, highs, cb, cover_a, out_a, wall_b, +1, 1, lid_b)):
            F = self._fringe(sheet, side, other, B, A, col, (sr, wr, dense[col]), cancelled, draft)
            v = F * side['share'] * self._limit(side, F, n)
            m = cover[side['q']] >= 0
            if m.any():
                v[m] = self._wall(sheet, side, m, F, sr, cover, sticks, back, zs_b if sign < 0 else zs_a, zs_a if sign < 0 else zs_b, sign, lid_)
            # the first member of a stack under a lid
            k = np.nonzero((cover[side['q']] < 0) & (back[side['q']] >= 0) & (lid_[1][side['q']] > 0) & np.isfinite(lid_[0][side['q']]) & (v > 0))[0]
            if len(k):
                g = side['gap'][k]
                H = g + t + np.abs(lid_[0][side['q'][k]] - (sheet.zt if sign < 0 else sheet.zb))
                v[k] *= self._arc(g, g + t, H, lid_[1][side['q'][k]]) / np.maximum(self._arc(g, g + t, np.full(len(k), np.inf), np.zeros(len(k))), 1e-9)
            under = (side['x0'] < ALIGNED) & (side['x1'] > ALIGNED) & np.isfinite(side['gap'])
            v = v + np.where(under, half[side['q']] * side['plate'], 0.0)
            m = v > 1e-9
            if silicon and sign < 0:
                m &= side['c'] >= 0
            k = np.nonzero(m)[0]
            if len(k):
                qk = side['q'][k]
                start = np.maximum(side['x0'][k], 0.0)
                mid = 0.5 * (start + np.minimum(side['x1'][k], side['gap'][k] + start))
                out.append(self._make(FRINGE, lid, aitem[qk], sheets_, side['c'][k], side['item'][k], v[k] * length[qk], side['gap'][k],
                                      rays, qk, np.maximum(mid, 0.0), edge[qk]))
        # what is in front of the edge above and below: the edge takes part of the field between those two
        i, j = _cross(below['q'], above['q'], n, (below['share'] > 0) & (below['x1'] > ALIGNED) & (cover_b[below['q']] < 0),
                      (above['front'] > 0) & (above['c'] >= 0) & (wall_a[above['q']] < 0))
        r = below['q'][i]
        if len(r):
            Fb, _, _ = self._table(sheet, B, A, below['c'][i] % (len(lows) + 1), above['c'][j], (sr, wr, dense[0]), r, cancelled, draft)
            z0, z1 = zs_b[below['c'][i]], zs_a[above['c'][j]]
            H = z1 - z0
            eps = self._series(z0, z1)
            lost = Fb - eps * edgefield.step_corner(sheet.zb - z0, H)
            room = np.where(np.isfinite(sr[r]), 0.5 * sr[r], np.inf) * eps / H
            lost = np.clip(lost, 0.0, 0.95 * room) * above['front'][j] * below['share'][i]
            k = np.nonzero(lost > 1e-9)[0]
            qk = r[k]
            out.append(self._pair(FRINGE, lid, highs, above['c'][j[k]], above['item'][j[k]], lows, below['c'][i[k]], below['item'][i[k]], -lost[k] * length[qk],
                                  H[k], rays, qk, np.minimum(0.25 * H[k], 0.5 * np.where(np.isfinite(s[qk]), s[qk], 1e3)), edge[qk]))
        # the same for a stack of the edge's own metal: its last member stands for the corner under the plane over it
        k = np.nonzero((cover_b[below['q']] >= 0) & (wall_a[below['q']] < 0) & (row_a[below['q']] >= 0) & (below['x1'] > ALIGNED))[0]
        if len(k):
            qk = below['q'][k]
            u = row_a[qk]
            z0, z1 = zs_b[below['c'][k]], zs_a[above['c'][u]]
            H, eps = z1 - z0, self._series(z0, z1)
            corner = lambda x: np.maximum(x / H - 2.0 / np.pi * np.log(np.cosh(np.minimum(0.5 * np.pi * x / H, 300.0))), 0.0)
            reach_ = np.minimum(far_a[qk], np.where(np.isfinite(sr[qk]), sr[qk], np.inf))
            lost = CORNER * eps * np.maximum(corner(np.minimum(np.minimum(below['x1'][k], reach_), 50.0 * H)) - corner(np.minimum(np.maximum(below['x0'][k], 0.0), reach_)), 0.0)
            j = np.nonzero(lost > 1e-9)[0]
            qk, k, u = qk[j], k[j], u[j]
            out.append(self._pair(FRINGE, lid, highs, above['c'][u], above['item'][u], lows, below['c'][k], below['item'][k], -lost[j] * length[qk], H[j],
                                  rays, qk, np.minimum(0.25 * H[j], 0.5 * reach_[j]), edge[qk]))
        # sideways; between two diffusions there is silicon - a channel, or a trench in the grounded bulk - not a dielectric:
        # that belongs to the device model like the junction to the bulk
        has = np.nonzero((nbr >= 0) & ~inner & (s <= (APART if self.signoff else np.inf)))[0]                       # what a wire has to the metal of a device is all counted at its own edge
        if len(has) and not silicon:
            i, j = _cross(cb['q'], ca['q'], n, (nbr[cb['q']] >= 0) & ~inner[cb['q']], (nbr[ca['q']] >= 0) & ~inner[ca['q']])
            m = cb['w'][i] * ca['w'][j] > 1e-3
            i, j = i[m], j[m]
            r = cb['q'][i]
            _, _, K = self._table(sheet, B, A, cb['k'][i], ca['k'][j], size, r, cancelled, draft)
            ww = cb['w'][i] * ca['w'][j]
            kk = np.bincount(r, weights=K * ww, minlength=n) / np.maximum(np.bincount(r, weights=ww, minlength=n), 1e-9)
            other = nbr[has]
            weight = np.where(sheet.ideal[other], 1.0, 0.5)             # the neighbour's own edge has the other half
            out.append(self._make(LATERAL, lid, aitem[has], [sheet], np.zeros(len(has), dtype=np.int64), other, kk[has] * weight * length[has],
                                  s[has], rays, has, s[has], edge[has]))
        return self._clean(Records.join(out))

    # ---- the parts of ``_edges``
    def _table(self, sheet, B, A, jb, ja, size, r, cancelled, draft):
        """``EdgeField.lookup`` for the rays ``r``: what is asked for again and again is looked up once."""
        if not len(jb):
            return np.zeros(0), np.zeros(0), np.zeros(0)
        ja = np.where(ja < 0, [k for k, a in enumerate(A) if a[0] == OPEN][0], ja)
        code = jb * len(A) + ja
        used = np.nonzero(np.bincount(code))[0]
        place = np.zeros(used[-1] + 1, dtype=np.int64)
        place[used] = np.arange(len(used))
        code = r * len(used) + place[code]
        there = np.zeros(len(size[0]) * len(used), dtype=bool)
        there[code] = True
        once = np.nonzero(there)[0]
        ray, pattern = once // len(used), used[once % len(used)]
        got = self.field.lookup(sheet.zb, sheet.zt, B, A, (pattern // len(A), pattern % len(A)), size[0][ray], size[1][ray], size[2][ray], cancelled, draft)
        number = np.zeros(len(there), dtype=np.int64)
        number[once] = np.arange(len(once))
        number = number[code]
        return [v[number] for v in got]

    def _fringe(self, sheet, side, other, B, A, col, size, cancelled, draft):
        """Fringe of the edge to a full plane at the height of every piece, averaged over what is on the other side."""
        n = len(size[0])
        i, j = _cross(side['q'], other['q'], n, side['share'] > 1e-4, other['w'] > 1e-3)
        planes = len([1 for a in (A if col else B) if a[0] == PLANE])
        c = np.where(side['c'][i] < 0, planes - 1, side['c'][i])
        F = self._table(sheet, B, A, *((c, other['k'][j]) if col == 0 else (other['k'][j], c)), size, side['q'][i], cancelled, draft)[col]
        w = other['w'][j]
        return np.bincount(i, weights=F * w, minlength=len(side['q'])) / np.maximum(np.bincount(i, weights=w, minlength=len(side['q'])), 1e-9)

    @staticmethod
    def _limit(side, F, n):
        """Factor per piece that keeps an edge from giving the scattered conductors below (above) it more than it would give
        the best of them as a full plane from where it starts, with the farthest one everywhere else."""
        q, ok = side['q'], np.isfinite(side['gap']) & (side['share'] > 0)
        far = np.zeros(n)
        k = np.nonzero(ok)[0]
        k = k[np.argsort(side['gap'][k], kind='mergesort')]
        far[q[k]] = F[k]                                                    # the farthest is written last
        best = far.copy()
        np.maximum.at(best, q[ok], (F * side['start'] + far[q] * (1.0 - side['start']))[ok])
        total = np.bincount(q[ok], weights=(F * side['share'])[ok], minlength=n)
        return np.minimum(1.0, best / np.maximum(total, 1e-12))[q]

    def _own(self, side, sheets, mine, w):
        """The edge's own metal right below (above) it. Per ray: position in ``sheets`` of the nearest layer whose own metal
        ends in line with the edge (a wall), else -1; the same for own metal that reaches at least as far as the edge; how far
        it sticks out. ``side['own']`` marks every piece of the edge's net."""
        n = len(mine)
        wall, cover, out = np.full(n, -1, dtype=np.int64), np.full(n, -1, dtype=np.int64), np.zeros(n)
        net = np.full(len(side['q']), -2, dtype=np.int64)
        for c in present(side['c'][side['c'] >= 0]):
            m = side['c'] == c
            net[m] = sheets[int(c)].one[side['item'][m]]
        side['own'] = net == mine[side['q']]
        near = np.maximum(np.minimum(STACK * np.where(np.isfinite(side['gap']), side['gap'], 0.0), 0.5 * w[side['q']]), ALIGNED)
        k = np.nonzero(side['own'] & (side['x1'] >= -near) & (side['x0'] < -ALIGNED))[0]
        k = k[np.argsort(-side['gap'][k], kind='mergesort')]                       # the nearest is written last
        cover[side['q'][k]] = side['c'][k]
        out[side['q'][k]] = np.maximum(side['x1'][k], 0.0)
        k = k[side['x1'][k] <= near[k]]
        wall[side['q'][k]] = side['c'][k]
        return wall, cover, out

    @staticmethod
    def _context(side, wall, high, base):
        """Rows (ray, weight, number of the plane or mirror) of what is below (above) every edge; one mirror where the edge is
        part of a wall."""
        n = len(wall)
        q, w, k = _surroundings(side['q'], side['c'], side['own'], side['x0'], side['x1'], side['thick'], side['dim'], high, n, base)
        keep = (wall[q] < 0) & (w > 0.01)
        own = np.nonzero(wall >= 0)[0]
        q, w, k = np.concatenate([q[keep], own]), np.concatenate([w[keep], np.ones(len(own))]), np.concatenate([k[keep], base + 1 + wall[own]])
        order = np.argsort(q, kind='mergesort')
        return {'q': q[order], 'w': w[order], 'k': k[order]}

    @staticmethod
    def _lid(side, n):
        """The conductor right in front of every edge above (below) it: (row in ``side`` or -1, how far it goes)."""
        k = np.nonzero((side['c'] >= 0) & (side['x0'] <= ALIGNED) & (side['x1'] > ALIGNED))[0]
        row, far = np.full(n, -1, dtype=np.int64), np.zeros(n)
        row[side['q'][k]], far[side['q'][k]] = k, side['x1'][k]
        return row, far

    @staticmethod
    def _arc(a, b, H, far):
        """Field between a wall and a floor, leaving the wall between the heights ``a`` and ``b``: quarter circles, squeezed
        under a lid at the height ``H`` that goes ``far`` out."""
        with np.errstate(divide='ignore', invalid='ignore', over='ignore'):
            H = H * np.maximum(1.0, LID * H / np.maximum(far, 1e-6))
            H = np.where(np.isfinite(H) & (far > 0), H, 1e6)
            turn = lambda v: np.log(np.sin(np.clip(0.5 * np.pi * v / H, 1e-9, 0.5 * np.pi)))
            return np.where(b > a, 2.0 / np.pi * (turn(b) - turn(np.maximum(a, 1e-4))), 0.0)

    def _wall(self, sheet, side, m, F, s, cover, sticks, wall, zs, zs_back, sign, lid):
        """Field of an upper (lower) member of a stack of the edge's own metal to the planes below (above) the stack: it
        leaves the side of the stack in quarter circles; the last member adds what leaves its far face."""
        q = side['q'][m]
        near, far = (sheet.zb, sheet.zt) if sign < 0 else (sheet.zt, sheet.zb)
        half = 0.5 * np.abs(near - zs[cover[q]])                           # to the middle of the gap to its mate
        t = sheet.zt - sheet.zb
        back, d = wall[q], sticks[q]
        extra = np.where(back >= 0, 0.5 * np.abs(zs_back[np.maximum(back, 0)] - far), 0.0)
        g = side['gap'][m]
        x0, x1 = np.maximum(side['x0'][m], 0.0), side['x1'][m]
        plane = np.where(np.isfinite(g), near + sign * np.where(np.isfinite(g), g, 0.0), far)
        eps = self._along(np.minimum(plane, far), np.maximum(plane, far))

        z_lid, far_lid, own_lid = (v[q] for v in lid)
        H = np.where(far_lid > 0, np.abs(z_lid - plane), np.inf)
        # over the top corner of a nearer conductor in front, or not at all
        nearer = side['before'][m]
        clear = np.hypot(x0, np.where(np.isfinite(g) & (nearer < g), np.where(np.isfinite(g), g, 0.0) - np.where(np.isfinite(nearer), nearer, 0.0), 0.0))

        def arcs(lo, hi):
            return self._arc(np.maximum(lo + d, clear), np.minimum(np.minimum(hi + d, x1), s[q]), H, far_lid) * eps
        with np.errstate(invalid='ignore'):
            out = arcs(np.maximum(g - half, 1e-3), g + t + extra)
            tip = np.where(x0 < s[q] - 1e-6, np.maximum(F[m] * side['share'][m] - arcs(g, g + t), 0.0), 0.0)
        out = out + np.where(back < 0, 0.5 * tip / (1.0 + np.where(own_lid, 2.0 * far_lid / np.maximum(np.abs(z_lid - far), 1e-3), 0.0)), 0.0)
        return np.where(np.isfinite(g) & (x1 > ALIGNED), out, 0.0)

    def _along(self, z0, z1):
        d = self.field.diel
        return (d.parallel(z1) - d.parallel(z0)) / np.maximum(z1 - z0, 1e-9)

    def _series(self, z0, z1):
        d = self.field.diel
        return (z1 - z0) / np.maximum(d.crossing(z1) - d.crossing(z0), 1e-12)

    def _pieces(self, rays, sheets, lo, hi, face, sign, t, width, spacing, backing, seen):
        """What is visible below (above) the edges, and the shares of their fringe."""
        q, x0, x1, c, item = visible(rays, sheets, lo, hi, seen)
        z = np.array([(s.zt if sign < 0 else s.zb) for s in sheets] + [self.sub_z if sign < 0 else np.inf])
        thick = np.array([s.zt - s.zb for s in sheets] + [0.0])[c]
        cut = x1 >= hi[q] - 1e-9                                   # goes on where the rays end
        for k in present(c[cut & (c >= 0)]):
            m = np.nonzero(cut & (c == k))[0]
            x1[m] = np.maximum(x1[m], rays.spans(q[m], sheets[int(k)].rects[item[m]])[1])
        gap = np.maximum(sign * (z[c] - face), 1e-3)
        before = np.where(np.concatenate([[False], q[1:] == q[:-1]]) if len(q) else np.zeros(0, dtype=bool), np.roll(gap, 1), np.inf)
        share, start = _shares(q, x0, x1, c, gap, thick, width[q], t, spacing[q], backing[q])
        reach = FRONT * np.where(np.isfinite(gap), gap, 1.0)
        a, b = np.maximum(x0, 0.0), np.maximum(x1, 0.0)
        front = np.where(np.isfinite(gap) & (x1 > ALIGNED), np.where(cut & (c < 0), 1.0, b / (b + reach)) - a / (a + reach), 0.0)
        plate = np.zeros(len(q))
        k = np.nonzero(np.isfinite(gap))[0]
        plate[k] = self._series(np.minimum(z[c[k]], face), np.maximum(z[c[k]], face)) / gap[k]
        return {'q': q, 'x0': x0, 'x1': x1, 'c': c, 'item': item, 'gap': gap, 'thick': thick, 'share': share, 'start': start,
                'front': front, 'plate': plate, 'before': before,
                'dim': np.where(x0 >= spacing[q] - 1e-6, _dim(x0, spacing[q], gap), np.where(-x1 >= backing[q] - 1e-6, _dim(-x1, backing[q], gap), 1.0))}

    def _make(self, mech, lid, aitem, sheets, c, item, value, gap, rays, q, x, unit):
        lids = np.array([s.lid for s in sheets] + [-1], dtype=np.int64)
        px, py, nx, ny = rays.x[q], rays.y[q], rays.nx[q], rays.ny[q]
        x = np.where(np.isfinite(x), x, 0.0)
        m = len(value)
        return Records(mech=np.full(m, mech, dtype=np.int64), a_lid=np.full(m, lid, dtype=np.int64), a_item=aitem, b_lid=lids[c],
                       b_item=item, c=value * EPS0_F_PER_UM, gap=np.where(np.isfinite(gap), gap, 0.0), ax=px, ay=py,
                       bx=px + nx * x, by=py + ny * x, unit=unit, unit_lid=np.full(m, lid, dtype=np.int64))

    def _pair(self, mech, lid, up, uc, ui, down, dc, di, value, gap, rays, q, x, unit):
        ul = np.array([s.lid for s in up] + [-1], dtype=np.int64)
        dl = np.array([s.lid for s in down] + [-1], dtype=np.int64)
        px, py = rays.x[q] + rays.nx[q] * x, rays.y[q] + rays.ny[q] * x
        return Records(mech=np.full(len(value), mech, dtype=np.int64), a_lid=ul[uc], a_item=ui, b_lid=dl[dc], b_item=di,
                       c=value * EPS0_F_PER_UM, gap=gap, ax=px, ay=py, bx=px, by=py, unit=unit,
                       unit_lid=np.full(len(value), lid, dtype=np.int64))

    def _clean(self, rec):
        """Drop what is inside one net or inside devices."""
        if not len(rec):
            return rec
        ca, ia = self.comp_of(rec.a_lid, rec.a_item)
        cb, ib = self.comp_of(rec.b_lid, rec.b_item)
        net = np.append(self.net_of, -1)
        # a gate and its source or drain: overlap and fringe are the transistor's own (contacts are not: contact_records)
        channel = (self.poly[rec.a_lid] & self.diffusion[rec.b_lid] & ~ib) | (self.poly[rec.b_lid] & self.diffusion[rec.a_lid] & ~ia)
        inside = (ia & ib) | (ia & (cb < 0)) | (ib & (ca < 0)) | (channel & ~np.isin(rec.unit_lid, list(self.cuts)))
        other = net[ca] != net[cb]
        if self.signoff:                                              # a wire over the fingers of its own capacitor has all of them for ground
            other |= (rec.mech == AREA) & (self._finger(rec.a_lid, rec.a_item) != self._finger(rec.b_lid, rec.b_item))
        rec = rec.take(np.nonzero(other & ~inside & (rec.c != 0))[0])
        for lid, sheet in self.sheets.items():
            for lids, items in ((rec.a_lid, rec.a_item), (rec.b_lid, rec.b_item)) if sheet.earth.any() else ():
                m = np.nonzero(lids == lid)[0]
                m = m[sheet.earth[items[m]]]
                lids[m], items[m] = -1, -1
        return rec

    def _finger(self, lids, items):
        out = np.zeros(len(lids), dtype=bool)
        for lid, sheet in self.sheets.items():
            if sheet.finger.any():
                m = lids == lid
                out[m] = sheet.finger[items[m]]
        return out

    def comp_of(self, lids, items):
        comp, ideal = np.full(len(lids), -1, dtype=np.int64), np.zeros(len(lids), dtype=bool)
        for lid in np.unique(lids):
            if lid >= 0:
                m = lids == lid
                comp[m], ideal[m] = self.sheets[int(lid)].comp[items[m]], self.sheets[int(lid)].ideal[items[m]]
        return comp, ideal

    # ------------------------------------------------------------------ contacts
    def _contacts(self, lid):
        """Contacts of wiring to diffusion as ``(x0, y0, x1, y1, layer, item)`` with the diffusion they stand on."""
        ix = self.ix
        ids = ix.layer_rects[lid]
        ids = ids[~ix.r_ideal[ids]]
        R = ix.R[ids]
        out = []
        for name in ix.layers[lid].lower:
            on = ix.layer_id.get(name)
            if on is None or not self.diffusion[on] or on not in self.sheets or not len(ids):
                continue
            x, y = 0.5 * (R[:, 0] + R[:, 2]), 0.5 * (R[:, 1] + R[:, 3])
            q, i = self.sheets[on].grid.query_pairs(np.stack([x, y, x, y], axis=1), pad=0.0)
            q, first = np.unique(q[~self.sheets[on].ideal[i]], return_index=True)
            i = i[~self.sheets[on].ideal[i]][first]
            out.append(np.column_stack([R[q], np.full(len(q), on), i]))
        return np.concatenate(out) if out else np.zeros((0, 6))

    def contact_reach(self, lid):
        """As far as the field from the top of a gate can go to a contact: the height of the contact."""
        return max([self.wall[lid] - s.zt for k, s in self.sheets.items() if self.diffusion[k]] + [0.0])

    def contact_records(self, lid, which=None, cancelled=None):
        """What the contacts ``which`` of a layer have to the poly beside them: the gate's side wall and top face to a wall as
        high as the contact (quarter circles over the corner), as wide as the contact and what comes round its corners."""
        C = self.cuts[lid] if which is None else self.cuts[lid][which]
        which = np.arange(len(C)) if which is None else np.asarray(which, dtype=np.int64)
        top, reach, out = self.wall[lid], self.contact_reach(lid), []
        for sheet in (s for k, s in self.sheets.items() if self.poly[k] and s.zt < top and reach > 0 and len(C)):
            for nx, ny in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                x = np.where(nx > 0, C[:, 2], np.where(nx < 0, C[:, 0], 0.5 * (C[:, 0] + C[:, 2])))
                y = np.where(ny > 0, C[:, 3], np.where(ny < 0, C[:, 1], 0.5 * (C[:, 1] + C[:, 3])))
                width = np.where(nx != 0, C[:, 3] - C[:, 1], C[:, 2] - C[:, 0])
                rays = Rays(x, y, np.full(len(C), float(nx)), np.full(len(C), float(ny)))
                q, x0, x1, c, item = visible(rays, [sheet], np.zeros(len(C)), np.full(len(C), reach))
                k = np.nonzero((c >= 0) & (x0 > 1e-4))[0]
                k = k[np.unique(q[k], return_index=True)[1]]                    # the nearest one
                if not len(k):
                    continue
                q, s = q[k], x0[k]
                side, over = self._along(np.array([sheet.zb, sheet.zt]), np.array([sheet.zt, top]))
                value = side * (sheet.zt - sheet.zb) / s + over * 2.0 / np.pi * np.log(np.maximum(np.minimum(top - sheet.zt, x1[k]) / s, 1.0))
                rec = self._make(LATERAL, lid, C[q, 5].astype(np.int64), [sheet], np.zeros(len(q), dtype=np.int64), item[k],
                                 value * (width[q] + np.minimum(ROUND * s, width[q])), s, rays, q, s, which[q])
                rec.a_lid = C[q, 4].astype(np.int64)
                out.append(rec)
        return self._clean(Records.join(out))

    # ------------------------------------------------------------------ faces
    def tiles(self, lid):
        """Wiring rectangles of a layer cut into tiles: (boxes, sheet item)."""
        s = self.sheets[lid]
        u, size = s.rects[:s.n_wires], self.spec['tile']
        nx = np.maximum(1, np.ceil((u[:, 2] - u[:, 0]) / size - 1e-9)).astype(np.int64)
        ny = np.maximum(1, np.ceil((u[:, 3] - u[:, 1]) / size - 1e-9)).astype(np.int64)
        k = np.repeat(np.arange(len(u)), nx * ny)
        j = np.arange(len(k)) - np.repeat(np.cumsum(nx * ny) - nx * ny, nx * ny)
        i, j = j // ny[k], j % ny[k]
        dx, dy = (u[k, 2] - u[k, 0]) / nx[k], (u[k, 3] - u[k, 1]) / ny[k]
        x0, y0 = u[k, 0] + i * dx, u[k, 1] + j * dy
        return np.stack([x0, y0, x0 + dx, y0 + dy], axis=1), k

    def face_records(self, lid, which=None, cancelled=None):
        """Parallel-plate records of the tiles ``which`` of a layer; ``unit`` = tile number."""
        boxes, item = self.tiles(lid)
        which = np.arange(len(boxes)) if which is None else np.asarray(which, dtype=np.int64)
        sheet = self.sheets[lid]
        out = []
        silicon = self.in_silicon(lid)
        for sheets, sign in ((self.below(lid), -1), ([s for s in self.above(lid)], +1)):
            if sign > 0 and not any(s.ideal.any() for s in sheets):
                continue          # wiring above has its own bottom face
            for a in range(0, len(which), 2000):
                if cancelled is not None and cancelled():
                    raise Cancelled()
                part = which[a:a + 2000]
                got = _patches(boxes[part], sheets)
                q, c, it, area, x, y = got
                z = np.array([(s.zt if sign < 0 else s.zb) for s in sheets] + [self.sub_z])
                keep = np.ones(len(q), dtype=bool)
                if sign > 0:
                    keep = c >= 0
                    for n, s in enumerate(sheets):
                        m = c == n
                        keep[m] = s.ideal[it[m]]
                elif silicon:
                    keep = c >= 0
                q, c, it, area, x, y = (v[keep] for v in (q, c, it, area, x, y))
                if not len(q):
                    continue
                face = sheet.zb if sign < 0 else sheet.zt
                gap = np.maximum(sign * (z[c] - face), 1e-3)
                val = self._series(np.minimum(z[c], face), np.maximum(z[c], face)) * area / gap * EPS0_F_PER_UM
                lids = np.array([s.lid for s in sheets] + [-1], dtype=np.int64)
                m = len(q)
                out.append(Records(mech=np.full(m, AREA, dtype=np.int64), a_lid=np.full(m, lid, dtype=np.int64), a_item=item[part[q]],
                                   b_lid=lids[c], b_item=it, c=val, gap=gap, ax=x, ay=y, bx=x, by=y, unit=part[q],
                                   unit_lid=np.full(m, lid, dtype=np.int64)))
        return self._clean(Records.join(out))


def sheet_item_of(model, lid, edge):
    return model.edges[lid][edge, 6].astype(np.int64)


def _patches(boxes, sheets):
    """Nearest conductor under (over) every part of the boxes: (box, position in sheets | -1, item, area, x, y)."""
    qs, cs, its = [], [], []
    for c, s in enumerate(sheets):
        q, i = s.grid.query_pairs(boxes, pad=0.0)
        r, b = s.rects[i], boxes[q]
        ok = (np.minimum(r[:, 2], b[:, 2]) - np.maximum(r[:, 0], b[:, 0]) > 1e-9) & \
             (np.minimum(r[:, 3], b[:, 3]) - np.maximum(r[:, 1], b[:, 1]) > 1e-9)
        qs.append(q[ok]); cs.append(np.full(int(ok.sum()), c, dtype=np.int64)); its.append(i[ok])
    cat = lambda v: np.concatenate(v) if v else np.zeros(0, dtype=np.int64)
    q, c, it = cat(qs), cat(cs), cat(its)
    rects = np.zeros((len(q), 4))
    for n, s in enumerate(sheets):
        m = c == n
        rects[m] = s.rects[it[m]]
    ideal = np.zeros(len(q), dtype=bool)
    for n, s in enumerate(sheets):
        m = c == n
        ideal[m] = s.ideal[it[m]]
    order = np.lexsort((-(2 * c + ideal), q))               # farthest first: nearer ones are painted over them
    q, c, it, rects = q[order], c[order], it[order], rects[order]
    ends = np.searchsorted(q, np.arange(len(boxes) + 1))
    out = []
    for k in range(len(boxes)):
        a, b = ends[k], ends[k + 1]
        x0, y0, x1, y1 = boxes[k]
        whole = (x1 - x0) * (y1 - y0)
        if a == b:
            out.append((k, -1, -1, whole, 0.5 * (x0 + x1), 0.5 * (y0 + y1)))
            continue
        r = rects[a:b]
        rx0, rx1 = np.clip(r[:, 0], x0, x1), np.clip(r[:, 2], x0, x1)
        ry0, ry1 = np.clip(r[:, 1], y0, y1), np.clip(r[:, 3], y0, y1)
        if rx0[-1] <= x0 and rx1[-1] >= x1 and ry0[-1] <= y0 and ry1[-1] >= y1:          # the nearest covers all of it
            out.append((k, int(c[b - 1]), int(it[b - 1]), whole, 0.5 * (x0 + x1), 0.5 * (y0 + y1)))
            continue
        xs, ys = np.unique(np.concatenate([[x0, x1], rx0, rx1])), np.unique(np.concatenate([[y0, y1], ry0, ry1]))
        grid = np.full((len(ys) - 1, len(xs) - 1), -1, dtype=np.int64)
        i0, i1, j0, j1 = np.searchsorted(xs, rx0), np.searchsorted(xs, rx1), np.searchsorted(ys, ry0), np.searchsorted(ys, ry1)
        for n in range(b - a):
            grid[j0[n]:j1[n], i0[n]:i1[n]] = n
        area = (np.diff(ys)[:, None] * np.diff(xs)[None, :]).ravel()
        flat = grid.ravel() + 1
        tot = np.bincount(flat, weights=area, minlength=b - a + 1)
        for n in np.nonzero(tot > 1e-12)[0]:
            if n == 0:
                out.append((k, -1, -1, float(tot[0]), 0.5 * (x0 + x1), 0.5 * (y0 + y1)))
            else:
                out.append((k, int(c[a + n - 1]), int(it[a + n - 1]), float(tot[n]), 0.5 * (rx0[n - 1] + rx1[n - 1]), 0.5 * (ry0[n - 1] + ry1[n - 1])))
    v = np.array(out, dtype=float).reshape(-1, 6)
    return v[:, 0].astype(np.int64), v[:, 1].astype(np.int64), v[:, 2].astype(np.int64), v[:, 3], v[:, 4], v[:, 5]
