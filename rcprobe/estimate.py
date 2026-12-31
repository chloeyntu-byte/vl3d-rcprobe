"""What is near one net, and no more: the capacitance of a net while it is being drawn.

The full extraction evaluates whole edges, each once, for every net at once (``cap.Evaluated``). Here only the places count
that can have a part in the net that was asked for: the samples of its own edges, and of other edges those that look at it.
Up to a number of samples that is the full extraction's answer to the last digit. A net with more of them - a supply - is
estimated from a part of the samples, those that stand for much being more likely to be taken than the others and all weighted
so that the expected sum is that of all of them. Which ones, depends on where they are and nothing else, so an edit elsewhere on
the net does not show as a change here.
"""
from __future__ import division

import threading
import time

import numpy as np

from probecore import jobs, progress
from probecore.errors import Cancelled, ProbeError
from probecore.spatial import Coverage
from .outlines import Rays, Records, dice

EXACT = 20000                        # a net with no more samples of edges than this gets all of them: small changes of it show
SAMPLES, TILES = 6000, 3000          # else: of edges / of faces and contacts evaluated for one net
# What a sample is worth per length: one of the net's own edges; of another edge 1; of another that has the net in its view, but
# not in the nearest part of it (CLOSE).
OWN, FAR, CLOSE = 4.0, 0.1, 0.3
BLOCK = 4000
SOLVED = 300                         # values of the edge tables one query waits for; the rest are drafts at first
_ASKING, _LOCK = [0], threading.Lock()


class asking(object):
    """``with asking():`` somebody waits for an answer; what goes on in the background makes room."""

    def __enter__(self):
        with _LOCK:
            _ASKING[0] += 1

    def __exit__(self, *error):
        with _LOCK:
            _ASKING[0] -= 1


def settle(m):
    """Replace the drafts of edge tables that answers were given with, in the background."""
    return m.outlines.field.pay(lambda: _ASKING[0] > 0)


def telling(m):
    """The job behind which ``settle`` works: it does nothing but tell how many values are solved, and is done when none is missing."""
    from .table import Work
    field = m.outlines.field

    def run(job):
        done, before = 0, field.unsolved()
        work = Work(values=before)                     # tells no time while the speed changes: who asks for a net goes first
        job.task.left = work.left
        while True:
            alive, now = field.solving(), field.unsolved()                    # in this order: what it has solved in the end is seen
            done, before = done + max(before - now, 0), now
            work.total['values'] = float(done + now)
            work.at('values', done)
            job.progress(done, done + now)
            if not alive or job.cancelled():
                break
            time.sleep(0.15)
        if before and not job.cancelled():
            raise ProbeError('RCP-E5000', '%d values of the edge tables could not be solved (%s)' % (before, field.trouble))
    with _LOCK:
        if field.told is None or field.told.state != 'running':
            field.told = jobs.Job('tables', run)
        return field.told


def survey(m):
    """Look at a few places all over a layout of a technology that is new here, so that the tables most nets need get solved
    before they are asked for."""
    if m.outlines.field.known:
        return
    while True:
        while _ASKING[0]:
            time.sleep(0.1)
        try:
            records(m, np.arange(m.ix.n_comp), lambda: _ASKING[0] > 0, [0, 0])
            return settle(m)
        except Cancelled:                                      # somebody waits for an answer: later
            pass


def _chances(size, count):
    """Probability of every row, proportional to its size, so that about ``count`` of them are taken; 1 when there are no more."""
    if len(size) <= count:
        return np.ones(len(size))
    size = np.maximum(size, 1e-12)
    order = np.sort(size)[::-1]
    rest = np.concatenate([np.cumsum(order[::-1])[::-1], [0.0]])
    # the k largest are taken for certain, the others with size / unit
    k = np.arange(count)
    unit = rest[:count] / (count - k)
    unit = unit[np.nonzero(order[:count] <= unit)[0][0]] if (order[:count] <= unit).any() else order[count - 1]
    unit = 2.0 ** (np.ceil(np.log2(unit) * 4.0) / 4.0)                  # steps, so that a small edit keeps it
    return np.minimum(1.0, size / unit)


def records(m, comps, cancelled=None, draft=None):
    """``(Records, comp a, comp b, how)`` with every record that has an end on the components (and others that do not matter);
    ``m``: the ``cap.Evaluated`` of the layout; ``how``: ``samples``, ``evaluated`` of them, ``drafts``: table values not solved yet.
    ``draft``: see ``EdgeField.lookup``."""
    o = m.outlines
    comps = np.asarray(sorted(comps), dtype=np.int64)
    metal = [s.rects[np.isin(s.comp, comps)] for s in o.sheets.values()]
    metal = np.concatenate(metal) if metal else np.zeros((0, 4))
    near = Coverage(metal).near
    need = dict((key, np.nonzero(near(looks))[0]) for key, (_, looks) in m.units.items())
    if not m.rough and all(m.have[key][numbers].all() for key, numbers in need.items()) and o.lock.acquire(False):
        try:                                                   # an extraction has been here (one that still runs has the lock)
            return m.records() + ({'samples': 0, 'evaluated': 0, 'drafts': 0},)
        finally:
            o.lock.release()
    rays, tiles = [], []
    for (kind, lid), numbers in need.items():
        if not len(numbers):
            continue
        if kind == 'edge':
            r, length, edge = o._sample(lid, numbers)
            sheet = o.sheets[lid]
            own = np.isin(sheet.comp[o.edges[lid][edge, 6].astype(np.int64)], comps)
            keep, other = own.copy(), np.nonzero(~own)[0]
            ahead, behind = max(o.smax(lid), o.reach(lid)), max(o.back(lid))
            looks = r.part(other).boxes(np.full(len(other), -behind), np.full(len(other), ahead))
            keep[other] = near(looks)
            k = np.nonzero(keep)[0]
            # a guess of what each has to do with the net: most its own, least what is far off
            other = np.nonzero(~own[k])[0]
            looks = r.part(k[other]).boxes(np.full(len(other), -CLOSE * behind), np.full(len(other), CLOSE * ahead))
            worth = np.full(len(k), OWN)
            worth[other] = np.where(near(looks), 1.0, FAR)
            rays.append((lid, r.part(k), length[k], edge[k], worth))
        else:
            box = m.units[(kind, lid)][1][numbers]
            tiles.append((kind, lid, numbers, box))
    size = np.concatenate([v[2] * v[4] for v in rays]) if rays else np.zeros(0)
    chance = _chances(size, SAMPLES if len(size) > EXACT else len(size))
    taken = chance >= 1.0
    if rays and not taken.all():
        at = [np.concatenate([getattr(v[1], n) for v in rays]) for n in ('x', 'y', 'nx', 'ny')]
        taken = dice(np.repeat([v[0] for v in rays], [len(v[2]) for v in rays]), *at) < chance
    out, a, draft = [], 0, draft or [0, SOLVED]
    edges, seen = int(taken.sum()), 0
    progress.stage('fields')
    for lid, r, length, edge, _ in rays:
        k, a = np.nonzero(taken[a:a + len(length)])[0], a + len(length)
        weight = length[k] / chance[a - len(length):a][k]
        for part in np.array_split(np.arange(len(k)), len(k) // BLOCK + 1):
            if cancelled is not None and cancelled():
                raise Cancelled()
            progress.count(seen / max(edges, 1), 1.0)
            seen += len(part)
            if len(part):                                      # one after the other: threads only wait for each other here
                out.append(o._edges(lid, r.part(k[part]), weight[part], edge[k[part]], [0], cancelled, draft))
    size = np.concatenate([(b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1]) for _, _, _, b in tiles]) if tiles else np.zeros(0)
    chances, a, done = _chances(size, TILES), 0, 0
    for kind, lid, numbers, box in tiles:
        p, a = chances[a:a + len(numbers)], a + len(numbers)
        k = np.nonzero(dice(np.full(len(box), lid), *box.T) < p)[0] if (p < 1.0).any() else np.arange(len(p))
        done += len(k)
        if len(k):
            rec = (o.face_records if kind == 'face' else o.contact_records)(lid, numbers[k], cancelled)
            whole = np.ones(int(numbers[-1]) + 1)
            whole[numbers] = p
            rec.c = rec.c / whole[rec.unit]
            out.append(rec)
    rec = Records.join(out)
    how = {'samples': len(taken) + len(chances), 'evaluated': int(taken.sum()) + done, 'drafts': draft[0]}
    return rec, o.comp_of(rec.a_lid, rec.a_item)[0], o.comp_of(rec.b_lid, rec.b_item)[0], how
