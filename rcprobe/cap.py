"""Capacitance of a net: totals per neighbour, layer pair and mechanism, and where it is.

The contributions come from ``outlines.Outlines`` (faces and edges of every conductor, evaluated as far as a question needs
them and kept on the layout index); this module selects the ones with an end on the measured conductor and adds them up.
See docs/METHOD.md for the model.
"""
from __future__ import division

import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np

from probecore import memory, progress as told
from probecore.errors import Cancelled, ProbeError
from probecore.spatial import GridIndex
from . import estimate
from .edgefield import cache_folder
from .effort import efforts
from .outlines import AREA, MECHANISMS, SQUARE, Distances, Outlines, Records

FF = 1e15  # farad -> femtofarad
ACCURACIES = ('coarse', 'fine')
EDGES, TILES = 400, 4000    # evaluated at once
WORKERS = 3                 # threads
PIECE = 200000.0            # work (effort.py) of one task: small enough to see it move
ROOM = 64 * memory.MB       # records that are always kept
OVER = 1.25                 # more than the limit by this factor: with the sums alone it does not fit either
AT_ONCE = 1000000           # records added up at once
COPIES = 3.0                # records are put in order and selected from in copies: that much of them must fit in memory


def model(ix, accuracy='coarse'):
    """The ``Evaluated`` contributions of a layout index (one per accuracy)."""
    accuracy = accuracy if accuracy in ACCURACIES else 'coarse'
    with ix.cap_lock:
        if accuracy not in ix.cap_models:
            before = ix.cap_earlier.pop(accuracy, None)
            made = Evaluated(ix, accuracy, before)
            if before is not None and not before.rough and any(h.any() for h in before.have.values()):
                made.take_over(before)
            ix.cap_models[accuracy] = made
        return ix.cap_models[accuracy]


def adopt(ix, earlier):
    """``ix`` is an edited version of the layout of the index ``earlier`` with the same technology: what has been worked out
    there and is far from the edit is used again (when the first capacitance is asked for)."""
    if ix is earlier or ix.cap_models or ix.edit is None:
        return
    for accuracy in list(earlier.cap_earlier):
        model(earlier, accuracy)
    ix.cap_earlier = dict(earlier.cap_models)


def influence(ix, accuracy='coarse'):
    """How far away (um, in the plane) a change of the layout can alter the capacitance of a conductor."""
    return Distances(ix).influence()


def sight(ix):
    """How far away (um, in the plane) a change still shows in the capacitance of a net, as far as the model resolves."""
    return Distances(ix).sight()


def _rows_in(a, b):
    """For every row of ``a`` the number of the same row of ``b``; -1 = not there, or there more than once."""
    out = np.full(len(a), -1, dtype=np.int64)
    if not len(a) or not len(b):
        return out

    def code(v):
        bits = np.ascontiguousarray(v + 0.0).view(np.uint64)
        h = np.full(len(v), 1469598103934665603, dtype=np.uint64)
        for k in range(v.shape[1]):
            h = (h ^ bits[:, k]) * np.uint64(1099511628211)
            h ^= h >> np.uint64(29)
        return h
    ha, hb = code(a), code(b)
    order = np.argsort(hb, kind='mergesort')
    first, last = np.searchsorted(hb[order], ha, side='left'), np.searchsorted(hb[order], ha, side='right')
    k = np.nonzero(last - first == 1)[0]
    at = order[first[k]]
    same = (a[k] == b[at]).all(axis=1)
    out[k[same]] = at[same]
    return out


def _codes(ix, rec, ca, cb, own=None):
    """What ``by_component`` adds up, a row per record and end of it: ``(code of component | other | layer | its layer | mechanism,
    fF)``. ``own``: only for these components."""
    n = len(ix.layers) + 1
    own_, other = np.concatenate([ca, cb]), np.concatenate([cb, ca])
    keep = own_ >= 0 if own is None else np.isin(own_, own)
    mine, its = np.concatenate([rec.a_lid, rec.b_lid]), np.concatenate([rec.b_lid, rec.a_lid])
    mech, val = np.concatenate([rec.mech, rec.mech]), np.concatenate([rec.c, rec.c]) * FF
    own_, other, mine, its, mech, val = (v[keep] for v in (own_, other, mine, its, mech, val))
    return (((own_ * (ix.n_comp + 1) + other + 1) * n + mine) * n + its % n) * 3 + mech, val


def _added_up(code, value):
    used, inv = np.unique(code, return_inverse=True)
    return used, np.bincount(np.ravel(inv), weights=value, minlength=len(used))


class _NoRoom(Exception):
    pass


class Sums(object):
    """Records of which only the sums are kept that ``by_component`` needs, not where on the metal they are. ``have``: of which
    edges and tiles."""
    ROOM = 1000000              # rows that have not been added up yet

    def __init__(self, m):
        self.m = m
        self.have = dict((key, h.copy()) for key, h in m.have.items())
        self._parts, self._waiting = [], 0

    def add(self, rec):
        if rec is not None and len(rec):
            o = self.m.outlines
            self._parts.append(_added_up(*_codes(self.m.ix, rec, o.comp_of(rec.a_lid, rec.a_item)[0], o.comp_of(rec.b_lid, rec.b_item)[0])))
            self._waiting += len(self._parts[-1][0])
            if self._waiting > max(self.ROOM, len(self._parts[0][0])):
                self.all()

    def all(self):
        """``(codes, fF)``, each code once."""
        if len(self._parts) != 1:
            parts = self._parts or [(np.zeros(0, dtype=np.int64), np.zeros(0))]
            self._parts = [_added_up(*(np.concatenate(v) for v in zip(*parts)))]
        self._waiting = 0
        return self._parts[0]


class Evaluated(object):
    """The records of a layout that have been worked out so far: any edge or tile once.

    When they would take more memory than there is (``probecore.memory``), whoever only needs sums (``ensure(..., sums=True)``)
    gets those, and the places are let go of: the numbers are the same, a question about one net is worked out for itself."""

    def __init__(self, ix, accuracy, before=None):
        self.ix = ix
        self.accuracy = accuracy
        self.outlines = o = Outlines(ix, accuracy, cache_folder(), before.outlines if before is not None else None)
        self.tiles = dict((lid, o.tiles(lid)) for lid in o.lids)
        # what records are made from, and where they look: (rows that tell one from another, windows)
        self.units = {}
        for lid in o.lids:
            self.units[('edge', lid)] = (o.edges[lid][:, :6], o.windows(lid))
            self.units[('face', lid)] = (self.tiles[lid][0], self.tiles[lid][0])
        for lid, cuts in o.cuts.items():
            self.units[('cut', lid)] = (cuts[:, :5], cuts[:, :4] + o.contact_reach(lid) * np.array([-1.0, -1.0, 1.0, 1.0]))
        self.have = dict((key, np.zeros(len(rows), dtype=bool)) for key, (rows, _) in self.units.items())
        self._parts, self._all, self._kept = [], None, 0       # records, in order, their bytes
        self.sums = None                       # Sums, once the records were too many
        self.rough = False                     # some of the records were made with edge tables that are not solved yet
        self.last = None                       # the latest ``Rows``: capacitance and neighbours of one net follow each other
        self.taken_over = 0                    # edges and tiles that came from an earlier version of the layout
        self.effort = {}                       # (kind, layer) -> work of every edge / tile, once ``weigh`` has looked

    # ---------------------------------------------------------------- evaluation
    def weigh(self, wanted):
        """The work (effort.py) of those of ``wanted`` that are missing from the sums."""
        have = self.sums.have if self.sums is not None else self.have
        new = dict((key, np.setdiff1d(np.asarray(numbers, dtype=np.int64), np.nonzero(have[key])[0])) for key, numbers in wanted.items())
        lack = dict((key, numbers[np.isnan(self.effort[key][numbers])] if key in self.effort else numbers) for key, numbers in new.items())
        for key, work in efforts(self, lack).items():
            if key not in self.effort:
                self.effort[key] = np.full(len(self.have[key]), np.nan)
            self.effort[key][lack[key]] = work
        return sum(float(self.effort[key][numbers].sum()) for key, numbers in new.items())

    def _forget(self):
        self.have = dict((key, np.zeros(len(h), dtype=bool)) for key, h in self.have.items())
        self._parts, self._all, self.last, self._kept = [], None, None, 0

    def _full(self):
        """The records do not fit in memory. (What is asked is what they take; the process may have room it does not use now.)"""
        return COPIES * self._kept + ROOM > memory.limit() or self._kept > ROOM and memory.used() + (COPIES - 1.0) * self._kept > memory.limit()

    def _only_sums(self):
        self.sums = Sums(self)
        while self._parts:
            self.sums.add(self._parts.pop())
        self._forget()

    def ensure(self, wanted, cancelled=None, progress=None, draft=None, sums=False):
        """``wanted``: {(kind, layer): numbers} of edges / tiles; those that are missing are evaluated; ``progress(part)`` is called
        as it goes on. ``draft``: do not wait for
        edge tables (``EdgeField.lookup``); the records are ``rough`` then, and made anew for whoever wants the real ones.
        ``sums``: only ``by_component`` is going to be asked for them."""
        with self.outlines.lock:
            for others in (self._kept > 0, False):
                try:
                    return self._ensure(wanted, cancelled, progress, draft, sums)
                except _NoRoom:
                    if not others:
                        raise memory.too_much('the capacitance of so much metal, place by place,')
                    self._forget()                         # what was worked out for other questions

    def _ensure(self, wanted, cancelled, progress, draft, sums):
        o, progress = self.outlines, progress or (lambda part: told.count(part, 1.0))
        with o.lock:
            if self.rough and draft is None:
                self._forget()
                self.rough = False
                self.sums = Sums(self) if self.sums is not None else None
            if not sums and self.sums is not None:
                self._forget()                                 # there is no room for more than one question
            have = self.sums.have if sums and self.sums is not None else self.have
            todo = []
            for key, numbers in wanted.items():
                numbers = np.asarray(numbers, dtype=np.int64)
                new = numbers[~have[key][numbers]]
                if len(new):
                    todo.append((key, new))
            tasks = []
            make = {'edge': (o.edge_records, EDGES, 1.0), 'face': (o.face_records, TILES, 0.05), 'cut': (o.contact_records, TILES, 0.05)}
            for (kind, lid), new in todo:
                size, weight = make[kind][1:]
                work = self.effort[(kind, lid)][new] if (kind, lid) in self.effort else np.full(len(new), np.nan)
                if np.isnan(work).any():
                    work = np.full(len(new), weight)
                cut = np.arange(len(new)) // size + (np.cumsum(work) // PIECE).astype(np.int64)
                starts = np.nonzero(np.concatenate([[True], np.diff(cut) != 0]))[0].tolist()
                tasks.extend((kind, lid, new[a:b], float(work[a:b].sum())) for a, b in zip(starts, starts[1:] + [len(new)]))
            amount = sum(task[3] for task in tasks) or 1.0
            stop = [False]
            halted = lambda: stop[0] or (cancelled is not None and cancelled())

            def run(task):
                if halted():
                    raise Cancelled()
                kind, lid, part, work = task
                begun.append(work)
                return make[kind][0](lid, part, halted, *([draft] if kind == 'edge' else []))
            done, begun = 0.0, []
            # numpy lets go of the interpreter while it works: a few threads are worth it
            with ThreadPoolExecutor(max(1, min(WORKERS, (os.cpu_count() or 2) // 2, len(tasks)))) as pool:
                jobs = dict((pool.submit(run, task), task) for task in tasks)
                try:
                    for job in as_completed(list(jobs)):
                        kind, lid, part, work = jobs.pop(job)
                        if sums and self.sums is not None:
                            self.sums.add(job.result())
                            self.sums.have[(kind, lid)][part] = True
                        else:
                            rec = job.result()
                            self._parts.append(rec)
                            self._kept += rec.nbytes()
                            self.have[(kind, lid)][part] = True
                            self._all = self.last = None
                            if self._full():
                                if not sums:
                                    raise _NoRoom()
                                self._only_sums()
                        if self.sums is not None and sums and memory.used() > OVER * memory.limit():
                            raise memory.too_much('this layout')
                        done += work
                        progress(min(0.5 * (done + sum(begun)) / amount, 1.0))      # what is being worked on is half done, on average
                finally:
                    self.rough = self.rough or bool(draft and draft[0])
                    stop[0] = True                       # after an error the others have nothing to finish
                    o.field.save()

    def everything(self):
        return dict((key, np.arange(len(h))) for key, h in self.have.items())

    def records(self):
        """All records so far with the components of both ends: ``(Records, comp a, comp b)``."""
        with self.outlines.lock:
            if self._all is None:
                rec = Records.join(self._parts)
                # by edge and tile, not by when they were evaluated: sums come out the same to the last digit
                rec = rec.take(np.argsort((rec.unit_lid * 2 + (rec.mech == AREA)) * (1 << 40) + rec.unit, kind='mergesort'))
                self._parts = [rec]
                self._all = (rec, self.outlines.comp_of(rec.a_lid, rec.a_item)[0], self.outlines.comp_of(rec.b_lid, rec.b_item)[0])
            return self._all

    # ---------------------------------------------------------------- what one conductor needs
    def around(self, comps, boxes=None):
        """The edges and tiles whose records can have an end on the components: their own and those of whatever is near.
        ``boxes``: only on this part of them."""
        o = self.outlines
        if boxes is not None:
            return self._touching(boxes)
        comps = np.asarray(sorted(comps), dtype=np.int64)
        boxes = [s.rects[np.isin(s.comp, comps)] for s in o.sheets.values()]
        return self._touching(np.concatenate(boxes) if boxes else np.zeros((0, 4)))

    def _touching(self, boxes, margin=0.0):
        """The edges and tiles with something inside the boxes, on any layer, in their view (or ``margin`` beyond it)."""
        out = {}
        grid = GridIndex(boxes) if len(boxes) else None
        for key, (_, looks) in self.units.items():
            pick = np.zeros(len(looks), dtype=bool)
            if grid is not None and len(looks):
                pick[grid.query_pairs(looks, pad=1e-6 + (margin if key[0] == 'edge' else 0.0))[0]] = True
            out[key] = np.nonzero(pick)[0]
        return out

    # ---------------------------------------------------------------- an edited layout
    def take_over(self, old):
        """Keep the records of an earlier version of the layout whose surroundings are the same in this one.

        A record depends on the conductors that touch the window of its edge (or its tile) - their boxes and which of them
        are one net - and on nothing else, so the ones with a changed conductor there are left out and made anew."""
        a, b = old.outlines, self.outlines
        now, nets = {}, []
        for lid in range(len(self.ix.layers)):
            s, t = a.sheets.get(lid), b.sheets.get(lid)
            rows = lambda v: np.column_stack([v.rects, v.ideal, v.earth]).astype(float) if v is not None else np.zeros((0, 6))
            now[lid] = _rows_in(rows(s), rows(t))
            back = _rows_in(rows(t), rows(s))
            now[lid] = np.where(now[lid] >= 0, np.where(back[now[lid]] >= 0, now[lid], -1), -1) if len(back) else now[lid]
            k = np.nonzero(now[lid] >= 0)[0]
            if len(k):
                nets.append(np.column_stack([np.full(len(k), lid), k, s.net[k], t.net[now[lid][k]]]))
        # nets that fell apart or were joined: all but the largest part counts as changed
        if nets:
            nets = np.concatenate(nets)
            pair, inv, count = np.unique(nets[:, 2] * (int(nets[:, 3].max()) + 1) + nets[:, 3], return_inverse=True, return_counts=True)
            first = np.zeros(len(pair), dtype=np.int64)
            first[inv] = np.arange(len(inv))
            stays = np.ones(len(pair), dtype=bool)
            for side in (2, 3):
                order = np.lexsort((-count, nets[first, side]))
                name = nets[first, side][order]
                stays[order[1:][name[1:] == name[:-1]]] = False
            for lid in now:
                m = nets[(nets[:, 0] == lid) & ~stays[inv]]
                now[lid][m[:, 1]] = -1
        changed = []
        for lid, to in now.items():
            if lid in a.sheets:
                changed.append(a.sheets[lid].rects[to < 0])
            if lid in b.sheets:
                fresh = np.ones(len(b.sheets[lid]), dtype=bool)
                fresh[to[to >= 0]] = False
                changed.append(b.sheets[lid].rects[fresh])
        redo = self._touching(np.concatenate(changed) if changed else np.zeros((0, 4)), SQUARE)
        rec = old.records()[0]
        ends = [np.where(v < 0, w, -1) for v, w in ((rec.a_lid, rec.a_item), (rec.b_lid, rec.b_item))]
        for lid in a.lids:
            for v, item, out in ((rec.a_lid, rec.a_item, ends[0]), (rec.b_lid, rec.b_item, ends[1])):
                m = v == lid
                out[m] = now[lid][item[m]]
        lost = ((rec.a_lid >= 0) & (ends[0] < 0)) | ((rec.b_lid >= 0) & (ends[1] < 0))
        number = np.full(len(rec), -1, dtype=np.int64)
        for key, (was, _) in old.units.items():
            if key not in self.units:
                continue
            fresh = np.zeros(len(self.units[key][0]), dtype=bool)
            fresh[redo[key]] = True
            to = _rows_in(was, self.units[key][0])
            to[~old.have[key]] = -1
            k = np.nonzero(to >= 0)[0]
            to[k[fresh[to[k]]]] = -1
            m = np.nonzero((rec.unit_lid == key[1]) & ((rec.mech == AREA) == (key[0] == 'face')))[0]
            to[rec.unit[m[lost[m]]]] = -1
            number[m] = to[rec.unit[m]]
            self.have[key][to[to >= 0]] = True
            self.taken_over += int((to >= 0).sum())
        keep = np.nonzero(number >= 0)[0]
        rec = rec.take(keep)
        rec.unit, rec.a_item, rec.b_item = number[keep], ends[0][keep], ends[1][keep]
        self._parts, self._all = [rec], None


def aggregate(ix, accuracy='coarse', comps=None, cancelled=None, progress=None):
    """``{component: {'total', 'owners': {str(component) | 'substrate': {'fF', 'mech', 'pairs'}}}}`` in fF; ``comps``: only
    these (default: every component)."""
    m = model(ix, accuracy)
    m.ensure(m.everything() if comps is None else m.around(comps), cancelled, progress, sums=True)
    return by_component(m, comps)


def by_component(m, comps=None):
    """``aggregate`` from the records there are, or from their sums."""
    ix = m.ix
    names = [l.name for l in ix.layers] + ['substrate']
    n = len(ix.layers) + 1
    out = dict((int(c), {'owners': {}, 'total': 0.0}) for c in (range(ix.n_comp) if comps is None else comps))
    chosen = None if comps is None else np.asarray(sorted(comps), dtype=np.int64)
    if m.sums is not None:
        used, total = m.sums.all()
        if chosen is not None:
            k = np.nonzero(np.isin(used // (3 * n * n * (ix.n_comp + 1)), chosen))[0]
            used, total = used[k], total[k]
    else:
        rec, ca, cb = m.records()
        parts = []
        for a in range(0, max(len(rec), 1), AT_ONCE):
            some = slice(a, a + AT_ONCE)
            parts.append(_added_up(*_codes(ix, rec.take(some) if len(rec) > AT_ONCE else rec, ca[some], cb[some], chosen)))
        used, total = parts[0] if len(parts) == 1 else _added_up(*(np.concatenate(v) for v in zip(*parts)))
    for u, v in zip(used.tolist(), total.tolist()):
        u, k = divmod(u, 3)
        u, li = divmod(u, n)
        u, lm = divmod(u, n)
        c, oc = divmod(u, ix.n_comp + 1)
        agg = out[c]
        o = agg['owners'].setdefault('substrate' if oc == 0 else str(oc - 1), {'fF': 0.0, 'mech': {}, 'pairs': {}})
        o['fF'] += v
        o['mech'][MECHANISMS[k]] = o['mech'].get(MECHANISMS[k], 0.0) + v
        pair = names[lm] + '|' + names[li]
        o['pairs'][pair] = o['pairs'].get(pair, 0.0) + v
        agg['total'] += v
    return out


# -------------------------------------------------------------------------------------------- one conductor
def has_wiring(ix, comps):
    """True when a net has conductor geometry outside device interiors, i.e. can be measured itself."""
    ids = ix.comp_rects(comps)
    return bool(len(ids)) and any(ix.layers[int(l)].is_conductor for l in np.unique(ix.r_layer[ids]))


class Rows(object):
    """The contributions of one conductor (or of part of one) as parallel arrays:

    ``lid``, ``other_lid``  layer of its own metal and of the other conductor (-1: substrate)
    ``net``                 number of the other net in ``names`` (0: substrate)
    ``mech``, ``c``         mechanism (index into ``outlines.MECHANISMS``), farad
    ``rect``, ``other``     rectangle of the index on either side (-1: substrate)
    ``box``                 number in ``boxes`` of the piece of measured metal; -1 = on an interior of one of its devices
    ``x``, ``y``, ``gap``   where on its own metal, and how far the two are apart there
    ``boxes``: ``(layer, x0, y0, x1, y1)``; ``target``: rectangles that were asked for; ``comps``: their components
    """

    def __init__(self, ix, target, accuracy='coarse', cancelled=None):
        """``accuracy`` ``quick``: of the coarse one, what is near this conductor and no more (``rcprobe/estimate.py``)."""
        self.target = target = np.unique(np.asarray(target, dtype=np.int64))
        if not len(target) or not any(ix.layers[int(l)].is_conductor for l in np.unique(ix.r_layer[target])):
            raise ProbeError('RCP-E2001', 'selection has no conductor geometry')
        m = model(ix, accuracy)
        o = m.outlines
        self.accuracy, self.how = m.accuracy, None
        self.names = ['substrate'] + list(ix.net_comps)
        self.comps = comps = np.unique(ix.comp[target])
        whole = len(ix.comp_rects(comps)) == len(target)
        if accuracy == 'quick':
            self.accuracy = 'quick'
            rec, ca, cb, self.how = estimate.records(m, comps, cancelled)
        else:
            m.ensure(m.around(comps, None if whole or not ix.r_fill[target].any() else ix.R[target]), cancelled)
            rec, ca, cb = m.records()
        told.stage('sums')
        asked = np.ones(len(ix.R), dtype=bool)
        if not whole:
            asked[:] = False
            asked[target] = True
        boxes, place, count = [], {}, 0
        for lid in o.lids:
            s = o.sheets[lid]
            items = np.nonzero(np.isin(s.comp, comps) & (~s.ideal | s.fill))[0]
            if not whole and len(items):
                items = items[_covered(ix, lid, s.rects[items], target)]
            place[lid] = np.full(len(s), -1, dtype=np.int64)
            place[lid][items] = count + np.arange(len(items))
            boxes.append(np.column_stack([np.full(len(items), lid), s.rects[items]]))
            count += len(items)
        self.boxes = np.concatenate(boxes) if boxes else np.zeros((0, 5))
        net_of = np.append(o.net_of + 1, 0)
        parts = []
        for mine, other, lid, item, olid, oitem, x, y, ox, oy in (
                (ca, cb, rec.a_lid, rec.a_item, rec.b_lid, rec.b_item, rec.ax, rec.ay, rec.bx, rec.by),
                (cb, ca, rec.b_lid, rec.b_item, rec.a_lid, rec.a_item, rec.bx, rec.by, rec.ax, rec.ay)):
            k = np.nonzero(np.isin(mine, comps) & ~np.isin(other, comps))[0]
            rect = _rects_at(ix, o, lid[k], item[k], x[k], y[k])
            if not whole:
                hold = asked[rect] & ~ix.r_ideal[rect]
                k, rect = k[hold], rect[hold]
            box = np.full(len(k), -1, dtype=np.int64)
            for l in np.unique(lid[k]):
                on = lid[k] == l
                box[on] = place[int(l)][item[k][on]]
            parts.append((lid[k], olid[k], net_of[other[k]], rec.mech[k], rec.c[k], rect, _rects_at(ix, o, olid[k], oitem[k], ox[k], oy[k]),
                          box, x[k], y[k], rec.gap[k]))
        self.lid, self.other_lid, self.net, self.mech, self.c, self.rect, self.other, self.box, self.x, self.y, self.gap = \
            (np.concatenate(v) for v in zip(*parts))

    def __len__(self):
        return len(self.c)

    def sums(self, *keys, **select):
        """``[(key values, fF)]`` of the rows (``rows``: only these) grouped by columns, largest first."""
        rows = select.get('rows')
        cols = [k if rows is None else k[rows] for k in keys]
        val = (self.c if rows is None else self.c[rows]) * FF
        if not len(val):
            return []
        low = [int(c.min()) for c in cols]
        size = [int(c.max()) - l + 1 for c, l in zip(cols, low)]
        code = np.ravel_multi_index([c - l for c, l in zip(cols, low)], size)
        used, inv = np.unique(code, return_inverse=True)
        total = np.bincount(np.ravel(inv), weights=val)
        order = np.argsort(-np.round(total, 9), kind='mergesort')          # equal ones: always in the same order
        keys = [(u + l).tolist() for u, l in zip(np.unravel_index(used[order], size), low)]
        return list(zip(zip(*keys), total[order].tolist()))


def rows_of(ix, target, accuracy='coarse', cancelled=None):
    m = model(ix, accuracy)
    rows, target = m.last, np.unique(np.asarray(target, dtype=np.int64))
    if rows is None or (rows.accuracy == 'quick') != (accuracy == 'quick') or not np.array_equal(rows.target, target):
        if accuracy == 'quick':
            rows = Rows(ix, target, accuracy, cancelled)
        else:
            with m.outlines.lock:                      # an extraction must not come in between the evaluation and the sums
                rows = Rows(ix, target, accuracy, cancelled)
        if rows.how is None or not rows.how['drafts']:
            m.last = rows
    return rows


def _covered(ix, lid, boxes, target):
    """Which boxes have some of the target's own rectangles in them."""
    ids = target[ix.r_layer[target] == lid]
    if not len(ids):
        return np.zeros(len(boxes), dtype=bool)
    q, i = GridIndex(ix.R[ids]).query_pairs(boxes, pad=0.0)
    return np.isin(np.arange(len(boxes)), q[_shared(ix.R[ids[i]], boxes[q]) > 1e-15])


def _shared(a, b):
    """Common area of boxes, pair by pair."""
    return np.clip(np.minimum(a[:, 2], b[:, 2]) - np.maximum(a[:, 0], b[:, 0]), 0.0, None) * \
        np.clip(np.minimum(a[:, 3], b[:, 3]) - np.maximum(a[:, 1], b[:, 1]), 0.0, None)


def _rects_at(ix, o, lids, items, x, y):
    """A rectangle of the index at every point of the conductors ``(lids, items)``; -1 for the substrate."""
    out = np.full(len(lids), -1, dtype=np.int64)
    for lid in np.unique(lids):
        if lid < 0:
            continue
        m = np.nonzero(lids == lid)[0]
        s = o.sheets[int(lid)]
        out[m] = s.src[items[m]]
        ids = ix.layer_rects[int(lid)]
        box = s.rects[items[m]]
        px, py = np.clip(x[m], box[:, 0], box[:, 2]), np.clip(y[m], box[:, 1], box[:, 3])
        q, i = ix.grids[int(lid)].query_pairs(np.stack([px, py, px, py], axis=1), pad=1e-6)
        r = ids[i]
        ok = (ix.comp[r] == s.comp[items[m[q]]]) & ((ix.r_ideal[r] | ix.r_fill[r]) == s.ideal[items[m[q]]])
        out[m[q[ok]]] = r[ok]
    return out


def capacitance(ix, target, to=None, accuracy='coarse', top_n=8, substrate_net=None, cancelled=None, want_maps=True, rows=None):
    """``rows``: those of ``target``, when they are at hand."""
    t0 = time.time()
    rows = rows if rows is not None else rows_of(ix, target, accuracy, cancelled)
    t1 = time.time()
    layer = lambda l: ix.layers[int(l)].name if l >= 0 else 'substrate'
    names = [substrate_net or 'substrate'] + rows.names[1:]
    by_net = {}                          # the substrate can be told to be one of the nets
    for (n,), v in rows.sums(rows.net):
        by_net[names[n]] = by_net.get(names[n], 0.0) + v
    by_net = by_net or {names[0]: 0.0}
    total = float(rows.c.sum()) * FF
    pairs = lambda select: [{'layer': layer(l), 'other': layer(o), 'mechanism': MECHANISMS[m], 'fF': v}
                            for (l, o, m), v in rows.sums(rows.lid, rows.other_lid, rows.mech, rows=select)]
    result = {'kind': 'capacitance', 'unit': 'fF', 'C_total': total,
              'byNet': sorted([{'net': k, 'fF': v, 'share': v / total if total else 0.0} for k, v in by_net.items()], key=lambda r: -r['fF']),
              'byLayerPair': pairs(None), 'byMechanism': dict((MECHANISMS[m], v) for (m,), v in rows.sums(rows.mech))}
    wanted = [to] if isinstance(to, str) else list(to or [])
    chosen = np.isin(np.array(names, dtype=object).astype(str), wanted)[rows.net] if wanted else np.zeros(len(rows), dtype=bool)
    if wanted:
        result['to'] = wanted
        result['C_to'] = float(rows.c[chosen].sum()) * FF
        result['toByLayerPair'] = pairs(np.nonzero(chosen)[0])
        result['toPairs'] = [{'net': t, 'fF': by_net.get(t, 0.0), 'aToB': by_net.get(t, 0.0), 'bToA': by_net.get(t, 0.0)
                              if t in ix.net_comps and has_wiring(ix, ix.net_comps[t]) else None} for t in wanted]
        missing = [t for t in wanted if t not in by_net and t not in ix.net_comps and t != 'substrate']
        if missing:
            result['warnings'] = [{'code': 'unknown-reference-net', 'nets': missing}]
    if ix.r_fill[rows.target].any():
        result.setdefault('warnings', []).append({'code': 'floating-metal', 'message': 'fill: only what the wires have to it is worked '
                                                  'out, not what its pieces have among themselves or to the substrate'})
    on_metal = np.nonzero(rows.box >= 0)[0]
    result['hotspots'] = [{'layer': layer(rows.boxes[b, 0]), 'other': names[n], 'fF': v, 'bbox': rows.boxes[b, 1:].tolist()}
                          for (b, n), v in rows.sums(rows.box, rows.net, rows=on_metal)[:top_n]]
    if want_maps:
        result['maps'] = _maps(ix, rows, on_metal, chosen if wanted else None)
    result['timing'] = {'computeSeconds': round(t1 - t0, 4), 'totalSeconds': round(time.time() - t0, 4)}
    result['model'] = {'accuracy': rows.accuracy, 'rows': len(rows), 'sampling': rows.how,
                       'layers': [ix.layers[int(l)].name for l in np.unique(rows.boxes[:, 0])]}
    return result


def _maps(ix, rows, on_metal, chosen):
    """Capacitance per shape: every piece of the outline shared among the shapes drawn there, by area. One entry per shape of
    the selection: cuts carry none and metal inside the net's own outline has nothing to give, so a heat map covers it all."""
    target = rows.target
    keys, where = np.unique(ix.r_shape[target], return_inverse=True)
    out = {}
    share = []
    for lid in np.unique(rows.boxes[:, 0]):
        b = np.nonzero(rows.boxes[:, 0] == lid)[0]
        k = np.nonzero(ix.r_layer[target] == lid)[0]
        q, i = GridIndex(ix.R[target[k]]).query_pairs(rows.boxes[b, 1:], pad=0.0)
        a = _shared(ix.R[target[k[i]]], rows.boxes[b[q], 1:])
        share.append((b[q], where[k[i]], a))
    box, shape, a = (np.concatenate(v) for v in zip(*share)) if share else (np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros(0))
    whole = np.bincount(box, weights=a, minlength=len(rows.boxes))
    for name, select in (('capFF', on_metal), ('capToFF', None if chosen is None else on_metal[chosen[on_metal]])):
        if select is not None:
            per = np.bincount(rows.box[select], weights=rows.c[select] * FF, minlength=len(rows.boxes))
            out[name] = np.bincount(shape, weights=per[box] * a / np.maximum(whole[box], 1e-300), minlength=len(keys)).tolist()
    return dict(out, shapeIndices=keys.tolist(), deviceInteriorFF=float(rows.c[rows.box < 0].sum()) * FF,
                note='per-shape contribution; via/contact shapes are 0 (via capacitance not modelled); deviceInteriorFF = the part '
                     'other nets\' wiring has to this net\'s device interiors, which belong to no shape of the selection')
