"""Parasitics tables: every net's C / R summary and the net-to-net coupling table.

Geometry columns are available immediately; electrical columns are filled by one background job, small nets first (a coupling is
worked out once for both of its nets). The per-net path uses the same contributions, so a table value and
``session.capacitance(net)`` agree exactly - unless the table is a ``draft``: with a layer stack nobody has used before the edge
tables are not waited for, and a second job puts in the final values when they are solved.
"""
from __future__ import division

import collections
import csv
import fnmatch
import hashlib
import io
import json
import os
import re
import threading
import time

import numpy as np

from probecore import fill, jobs, memory, solver
from probecore.errors import Cancelled, ProbeError
from probecore import progress
from probecore.progress import on
from . import cap as capmod
from .ends import NO_ROOM, measure_many
from .estimate import settle

DEFAULT_CLASSES = {
    'ground': ['*VSS*', '*GND*', 'VSUB*', 'SUB', 'PSUB*'],
    'power': ['*VDD*', '*VCC*', '*VPP*', 'AVD*', 'DVD*', 'VBAT*'],
}
COUPLING_MIN_FF = 0.01
COUPLING_MIN_SHARE = 0.01
MEMORY_TABLES = 8
FIRST_PORTION = 0.01                 # of the rectangles, for the first rows of a table
# work (effort.py) that takes as long as: a portion of nets besides its edges; to add up the records per unit of all work so far; the resistance of
# a net per rectangle
PORTION, SUM_WORTH, R_WORTH = 150000.0, 0.05, 90.0
# rectangles: of nets measured on one mesh; from which on a net gets a coarse mesh, and none; bytes of the mesh for each
R_BATCH, R_COARSE, R_MOST, R_BYTES = 10000, 20000, 200000, 12000.0
NET_WORTH = 2000.0                   # ... to add up the records of a net, in units of the work so far
SOLVED = 600                         # values of the edge tables an extraction waits for; for more it uses the general one first
REDUCED = 'where on the metal every capacitance is does not fit into the memory this process may use (%d MB, RCPROBE_MEMORY_MB): only the ' \
          'sums of this table are kept, which are the same; a question about one net is worked out for itself and takes a little longer'
_MEMORY = collections.OrderedDict()   # content key -> results shared by every table with that key (this process)
_MEMORY_LOCK = threading.Lock()
R_FIELDS = ('sheetResistanceOhmSq', 'rhoVsWidth', 'rhoVsWidthSpacing', 'thicknessVsWidthSpacing', 'resistancePerCutOhm',
            'resistancePerCutByLowerOhm', 'resistanceAreaOhmUm2', 'cutSizeUm', 'assumed')


def _rx(patterns):
    pats = [p for p in (patterns or []) if p]
    if not pats:
        return None
    return re.compile('|'.join('(?:%s)' % fnmatch.translate(p.upper()) for p in pats))


class NetClassifier(object):
    def __init__(self, classes=None):
        spec = dict(DEFAULT_CLASSES)
        spec.update(classes or {})
        self.order = [k for k in ('ground', 'power') if k in spec] + [k for k in spec if k not in ('ground', 'power')]
        self.rx = dict((k, _rx(spec[k])) for k in self.order)

    def __call__(self, name):
        if name == fill.NAME:
            return 'floating'
        n = str(name).upper()
        for k in self.order:
            if self.rx[k] is not None and self.rx[k].match(n):
                return k
        return 'signal'


def _common_prefix(paths):
    paths = [p for p in paths if p]
    if not paths:
        return ''
    parts = [p.split('/') for p in paths]
    out = []
    for level in zip(*parts):
        if all(x == level[0] for x in level):
            out.append(level[0])
        else:
            break
    return '/'.join(out)


def _added(a, b):
    """Two contributions to neighbours that have become one."""
    if isinstance(a, dict):
        return dict((k, _added(a[k], b[k]) if k in a and k in b else a.get(k, b.get(k))) for k in list(a) + list(b))
    return a + b


def told(seconds):
    """``etaS`` of an estimate, as it is. Whether the last ones agree with each other, and so are worth showing, is for whoever shows them (the
    viewer's task area): it needs all of them for that."""
    return None if seconds is None else round(max(seconds, 0.0), 1)


class Work(object):
    """Seconds left of a job: ``parts`` (name -> amount) are worked on in turns, each at its own speed. ``units``: ``{part: (other part, how
    much of that one unit of it is likely to be worth)}``, until some of it has been done."""
    LEAST, SHARE = 1.0, 0.2               # seconds and share of a part from which on its speed is believed

    def __init__(self, units=None, **parts):
        self.total = dict((k, float(v)) for k, v in parts.items())
        self.done = dict.fromkeys(parts, 0.0)
        self.seconds = dict.fromkeys(parts, 0.0)
        self.steps = dict((k, [(0.0, 0.0)]) for k in parts)     # (seconds, done) as they were reported
        self.units, self.last = units or {}, time.time()

    def at(self, part, done, aside=0.0):
        """``done`` of ``part`` is there now; the time since the last call went into it, but for ``aside`` seconds."""
        now = time.time()
        self.seconds[part] += max(now - self.last - aside, 0.0)
        self.done[part], self.last = min(float(done), self.total[part]), now
        self.steps[part].append((self.seconds[part], self.done[part]))

    def share(self):
        """Of the whole, by the time it takes; between 0 and 1."""
        worth = dict((k, self.rate(k) or 0.0) for k in self.total)
        whole = sum(worth[k] * self.total[k] for k in worth)
        return sum(worth[k] * self.done[k] for k in worth) / whole if whole else 0.0

    def rate(self, part):
        """Seconds per unit, or ``None``."""
        guess = self.units.get(part)
        rough = self.rate(guess[0]) if guess else None
        rough = rough and rough * guess[1]
        if self.done[part] > 0 and (self.done[part] >= self.SHARE * self.total[part] if guess is None else self.seconds[part] > 0.2):
            # between the speed of all of it and that of the latter half: a beginning with everything still to be read is slow
            half = next(s for s in reversed(self.steps[part]) if s[0] <= 0.5 * self.seconds[part])
            whole = self.seconds[part] / self.done[part]
            late = (self.seconds[part] - half[0]) / max(self.done[part] - half[1], 1e-9)
            own = (whole * min(late, 2.0 * whole)) ** 0.5
            # the first few of the others say little about all of them
            return own if not rough or self.done[part] >= self.SHARE * self.total[part] else min(max(own, rough / 4.0), 4.0 * rough)
        return rough

    def left(self):
        """Seconds, or ``None`` while that cannot be told."""
        return told(self.expected())

    def expected(self):
        """The same as a plain estimate, down to 0."""
        rates = dict((k, self.rate(k)) for k, v in self.total.items() if self.done[k] < v)
        if not rates or None in rates.values() or sum(self.seconds.values()) < self.LEAST:
            return None
        seconds = sum(rates[k] * (self.total[k] - self.done[k]) for k in rates) - (time.time() - self.last)
        return max(seconds, 0.0)


class ParasiticTable(object):
    """Per-session table state; build with ``Session.table_state(options)``."""

    def __init__(self, session, options=None):
        self.session = session
        self.ix = session.ix
        self.options = dict(options or {})
        self.accuracy = self.options.get('accuracy', 'coarse')
        self.classify = NetClassifier(self.options.get('classes'))
        self.r_max_rects = int(self.options.get('rMaxRects') or R_MOST)
        self.r_auto = bool(self.options.get('autoR', True))
        self.lock = threading.Lock()
        self.job = None
        self.spacing_cache = {}
        self.rfar_done = {}        # net -> farthest-terminal R result (optional column, on request)
        self.rfar_job = None
        self.spacing_job = None
        self._wiring = {}
        self._geometry()
        # C and R have a key each: an edited sheet or via resistance leaves every capacitance valid
        self.c_key, self.r_key = self._cache_keys()
        self.comp_done, c_hit = self._shared('c', self.c_key)    # comp -> aggregate dict (see _aggregate_comp)
        self.r_done, r_hit = self._shared('r', self.r_key)       # net -> {'ohm', 'pins', 'note'}
        self.cache_hit = c_hit if not self.r_auto or r_hit else None
        self.final = self.comp_done                              # what tables of the same layout share
        self.draft, self.refining = False, None                  # made with rough edge tables; the job that replaces that
        self._final = False                                      # the table job waits for real edge tables
        self._pace = None                                        # Work of the latest pass over the capacitances: how fast it was
        self.finished, self._logged = [], set()                  # nets in the order their rows were completed (again: replaced)

    def adopt(self, earlier, change):
        """Take over what an edit of the layout cannot have changed: the capacitances of nets that are the same metal and
        far enough from the edit, and R between pins of nets that are the same metal."""
        if not change.same_tech:
            return
        nets = change.nets
        near = nets.near(capmod.influence(self.ix, self.accuracy))
        follows = nets.follows.tolist()
        same = nets.same.tolist()
        whole = set()                              # components of nets that still consist of the same pieces
        for comps in earlier.ix.net_comps.values():
            now = [same[c] for c in comps]
            if now[0] >= 0 and sorted(now) == sorted(self.ix.net_comps[self.ix.comp_name[now[0]]]):
                whole.update(now)
        for old, new in enumerate(same):
            agg = earlier.comp_done.get(old) if not earlier.draft else None
            if agg is None or new not in whole or new in near or new in self.comp_done:
                continue
            owners = {}
            for key, value in agg['owners'].items():
                if key != 'substrate':
                    key = follows[int(key)]
                    if key < 0:
                        break                  # that neighbour fell apart: which piece it was is not recorded
                    key = str(key)
                owners[key] = _added(owners[key], value) if key in owners else value
            else:
                self.comp_done[new] = dict(agg, owners=owners)
        for row in self.nets:
            before = earlier.by_name.get(row['net'])
            if before is not None and row['net'] not in self.r_done and before['pins'] == row['pins'] and \
                    earlier.r_max_rects == self.r_max_rects and row['net'] in earlier.r_done and \
                    sorted(int(nets.same[c]) for c in before['components']) == sorted(row['components']):
                self.r_done[row['net']] = earlier.r_done[row['net']]

    # -------------------------------------------------------------- geometry
    def _geometry(self):
        ix = self.ix
        lay = self.session.layout
        self.nets = []
        comp_sizes = np.bincount(ix.comp, minlength=ix.n_comp)
        for name, comps in ix.net_comps.items():
            rects = ix.comp_rects(comps)
            if not len(rects):
                continue
            shapes = np.unique(ix.r_shape[rects])
            layers = sorted(set(ix.layers[int(l)].name for l in np.unique(ix.r_layer[rects])),
                            key=lambda n: (ix.tech.layer(n).zb or 0.0))
            pins = []
            depth = {}
            for c in comps:
                for p in ix.pins_by_comp.get(c, []):
                    d = (p.get('hierPath') or '').count('/')
                    if p['name'] not in depth or d < depth[p['name']]:
                        depth[p['name']] = d
            if depth:
                top = min(depth.values())
                pins = sorted(n for n, d in depth.items() if d == top)
            paths = [lay.shape_path[int(s)] for s in shapes[:2000]]
            self.nets.append({
                'net': name, 'components': list(int(c) for c in comps),
                'group': _common_prefix(paths), 'netClass': self.classify(name),
                'shapeCount': int(len(shapes)), 'rects': int(len(rects)),
                'layers': layers, 'layerSet': '+'.join(layers), 'pins': pins,
                'named': not name.startswith('_s') and name != fill.NAME,
                '_size': int(sum(comp_sizes[c] for c in comps)),
            })
        self.by_name = dict((r['net'], r) for r in self.nets)
        if fill.NAME in self.by_name:
            self.by_name[fill.NAME]['floating'] = fill.describe(ix)

    # -------------------------------------------------------------- caching
    def _cache_keys(self):
        """Content keys (C, R): layout content digest + resolved technology + options that change results.

        No file path or time stamp enters it, so the copy of a layout a viewer import writes (same
        shapes, pins, labels, instances) finds the table the standalone window computed."""
        from probecore.digest import layout_digest
        sess = self.session
        h = hashlib.sha256()
        h.update(layout_digest(sess.layout).encode())
        tech = dict(sess.tech.to_dict())
        tech.pop('source', None)
        tech.pop('name', None)
        opts = dict(sess.options)
        lmap = opts.get('layerMap')
        if isinstance(lmap, str) and os.path.isfile(lmap):
            from probecore.jsonutil import read_json_file
            try:
                opts['layerMap'] = read_json_file(lmap)
            except (OSError, ValueError):
                pass
        h.update(json.dumps(opts, sort_keys=True, default=str).encode())
        h.update(json.dumps({'acc': self.accuracy, 'engine': 'table-v9'}, sort_keys=True).encode())
        c, r = h.copy(), h
        c_tech = dict(tech, layers=[dict((k, v) for k, v in l.items() if k not in R_FIELDS) for l in tech['layers']])
        c.update(json.dumps(c_tech, sort_keys=True, default=str).encode())
        r.update(json.dumps([tech, self.r_max_rects, solver.fast()], sort_keys=True, default=str).encode())
        return c.hexdigest()[:24], r.hexdigest()[:24]

    def _cache_path(self, part, key):
        d = self.options.get('cacheDir') or os.environ.get('RCPROBE_CACHE_DIR')
        return os.path.join(d, 'rcprobe-table-%s-%s.json' % (part, key)) if d else None

    def _shared(self, part, key):
        """``(results, where they came from)``: one dict per key, filled by whichever table evaluates first."""
        with _MEMORY_LOCK:
            done = _MEMORY.get((part, key))
            hit = 'memory' if done else None
            if done is None:
                done = {}
                path = self._cache_path(part, key)
                try:
                    if path and os.path.isfile(path):
                        with open(path) as handle:
                            data = json.load(handle)
                        done = dict((int(k), v) for k, v in data.items()) if part == 'c' else dict(data)
                        hit = 'disk'
                except (OSError, ValueError, AttributeError):
                    done, hit = {}, None
                _MEMORY[(part, key)] = done
            _MEMORY.move_to_end((part, key))
            while len(_MEMORY) > 2 * MEMORY_TABLES:
                _MEMORY.popitem(last=False)
        return done, hit

    def _save_cache(self):
        for part, key, done in (('c', self.c_key, self.comp_done), ('r', self.r_key, self.r_done)):
            path = self._cache_path(part, key)
            if not path or part == 'c' and self.draft:
                continue
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp = '%s.%d.tmp' % (path, os.getpid())
                with open(tmp, 'w') as handle:
                    handle.write(json.dumps(dict(done)))          # several times as fast as json.dump
                os.replace(tmp, path)
            except OSError:
                pass

    # -------------------------------------------------------------- electrical
    def _aggregate_comp(self, comp):
        """The capacitances of one component by owner of the other end (nothing that is not near it is evaluated)."""
        return capmod.aggregate(self.ix, self.accuracy, [comp])[comp]

    def start(self, resume=True, final=False):
        """The running job, a new one for what is missing, or None. A job the user cancelled, or that failed, is only taken up
        again with ``resume``; what it had finished is kept. ``final``: no draft, somebody waits for the real values."""
        with self.lock:
            if self.job is not None and self.job.state == 'running' and not self.job.cancelled():
                return self.job
            if self.job is not None and (self.job.cancelled() or self.job.state == 'error') and not resume:
                return None
            sizes = np.bincount(self.ix.comp, minlength=self.ix.n_comp)
            todo = [int(c) for c in np.argsort(sizes, kind='mergesort') if int(c) not in self.comp_done]
            r_todo = [r for r in sorted(self.nets, key=lambda r: r['_size'])
                      if self.r_auto and r['net'] not in self.r_done]
            if not todo and not r_todo:
                return None
            self._final = final
            self.job = jobs.Job('table', lambda job: self._run(job, todo, r_todo, sizes, final))
            return self.job

    def _r_weight(self, row):
        """Work of its resistance, in rectangles."""
        return 10.0 + row['rects'] if row['rects'] <= self.r_max_rects and row['netClass'] != 'floating' else 0.0

    @staticmethod
    def _portions(todo, sizes):
        """``[(components, rectangles)]``: the small ones first, every portion about twice as much as the one before."""
        out, limit = [([], 0)], FIRST_PORTION * sum(int(sizes[c]) for c in todo)
        for c in todo:
            comps, size = out[-1]
            if comps and size + int(sizes[c]) > limit:
                out.append(([], 0))
                comps, size = out[-1]
                limit *= 2
            comps.append(c)
            out[-1] = (comps, size + int(sizes[c]))
        return out if todo else []

    def _run(self, job, todo, r_todo, sizes, final):
        """A net's row is complete as soon as its portion is. Edge tables that are not solved yet are not waited for (``draft``);
        ``_refine`` replaces afterwards what was made without them."""
        job.task.enter('prepare')
        waiting = collections.OrderedDict((r['net'], r) for r in r_todo)
        work, waited, shown, model = [None], [0.0], [0.0], None

        def report(part, done):
            field = model.outlines.field if model is not None else None
            aside, waited[0] = (field.waited - waited[0], field.waited) if field else (0.0, 0.0)
            work[0].at(part, done, aside)                          # points of the edge tables are solved at the beginning only
            shown[0] = max(shown[0], work[0].share())              # what is known of the speeds changes, what is done stays done
            job.task.count(shown[0], 1.0, '%d of %d nets ready' % (len(self._logged), len(self.nets)))

        def resistances():
            ready = [r for r in waiting.values() if all(c in self.comp_done for c in r['components'])]
            for rows in self._batches(ready):
                if job.cancelled():
                    raise Cancelled()
                with on(None):
                    self._resistances([r for r in rows if r['net'] not in self.r_done], job.cancelled)
                for row in rows:
                    del waiting[row['net']]
                self._log(rows)
                report('r', work[0].done['r'] + sum(self._r_weight(r) for r in rows))
        whole = len(todo) >= 0.2 * self.ix.n_comp                   # else an edit left most of it as it was
        try:
            portions = self._portions(todo, sizes)
            model, wait = capmod.model(self.ix, self.accuracy) if portions else None, None if final else [0, SOLVED]
            self._log()
            amount = 0.0
            if model is not None:
                waited[0] = model.outlines.field.waited
                amount = model.weigh(model.everything() if whole else model.around(todo)) + PORTION * len(portions)
            work[0] = Work({'r': ('c', R_WORTH), 'sum': ('c', SUM_WORTH)}, c=amount, r=sum(self._r_weight(r) for r in waiting.values()), sum=amount * len(portions) + NET_WORTH * len(todo))
            job.task.enter('nets')
            job.task.left = work[0].left
            report('c', 0)
            summed = 0
            for k, (comps, _) in enumerate(portions):
                last = whole and k + 1 == len(portions)
                with model.outlines.lock:                           # nobody else starts over before the sums are made
                    wanted = model.everything() if last else model.around(comps)
                    size, before = model.weigh(wanted) + PORTION, work[0].done['c']
                    report('c', before)
                    model.ensure(wanted, job.cancelled, lambda part: report('c', before + part * size), wait, sums=True)
                    if model.rough and not self.draft:
                        self.draft, self.comp_done = True, dict(self.comp_done)    # not for others with the same layout
                    found = capmod.by_component(model, comps)
                    summed += len(comps)
                    report('sum', work[0].done['sum'] + work[0].done['c'] + NET_WORTH * len(comps))      # all records are looked at every time
                    work[0].total['sum'] = work[0].done['sum'] + amount * (len(portions) - k - 1) + NET_WORTH * (len(todo) - summed)
                for c, got in found.items():
                    self.comp_done.setdefault(c, got)
                self._log()
                report('sum', work[0].done['sum'])
                resistances()
            resistances()
        except Cancelled:
            return None                                # what it had worked out stays with the index
        lost = [r['net'] for r in self.nets if any(c not in self.comp_done for c in r['components']) or self.r_auto and r['net'] not in self.r_done]
        if lost:
            raise ProbeError('RCP-E5000', '%d nets have no result: %s' % (len(lost), ', '.join(lost[:5])))
        self._save_cache()
        job.task.count(1, 1, '%d of %d nets' % (len(self.nets), len(self.nets)))
        self._pace = work[0]
        if self.draft:
            job.next = self.refining = jobs.Job('table-refine', lambda job: self._refine(job, model))
        return {'components': len(todo), 'nets': len(r_todo)}

    def _refine(self, job, model):
        """All capacitances once more, when the edge tables are solved."""
        solving, field = settle(model), model.outlines.field
        points, amount = field.unsolved(), sum(float(work.sum()) for work in model.effort.values())
        pace = lambda part: self._pace.rate(part) or 0.0
        last = 1.5 * amount * pace('sum')                       # adding up and keeping the results
        again = 0.85 * amount * pace('c') + last                # nothing is rough any more: a little faster than the pass before
        tables, nets = Work(points=points), Work(nets=amount)
        job.task.enter('tables')
        job.task.left = lambda: None if tables.expected() is None else told(tables.expected() + again)
        while solving is not None and solving.is_alive():
            if job.cancelled():
                return None
            tables.at('points', points - field.unsolved())
            job.progress(max(points - field.unsolved(), 0), points)
            solving.join(0.2)
        job.task.enter('nets')
        nets.last = begun = time.time()

        def left():
            if nets.share() < 0.15:
                return told(again - (time.time() - begun))
            return told(last + nets.expected()) if nets.expected() is not None else None
        job.task.left = left

        keep = (again - last) / again if again > 0 else 1.0      # the part that is not adding up and writing down

        def report(part):
            nets.at('nets', part * amount)
            job.progress(part * keep, 1.0)
        try:
            with model.outlines.lock:
                model.ensure(model.everything(), job.cancelled, report, sums=True)
                self.final.update(capmod.by_component(model))
        except Cancelled:
            return None
        self.comp_done = self.final
        self.finished.extend(r['net'] for r in sorted(self.nets, key=lambda r: r['_size']))
        self.draft = False                             # last: whoever sees this gets the new rows
        self._save_cache()
        return {'components': len(self.final)}

    def _log(self, rows=None):
        """Note the nets (of ``rows``) whose row has become complete."""
        for row in sorted((r for r in rows or self.nets if r['net'] not in self._logged), key=lambda r: r['_size']):
            if all(c in self.comp_done for c in row['components']) and (not self.r_auto or row['net'] in self.r_done):
                self._logged.add(row['net'])
                self.finished.append(row['net'])

    def failed(self):
        """Raise what the job ended with, if that was an error: somebody waited for rows that will not come."""
        for job in (self.job, self.refining):
            if job is not None and job.error:
                raise ProbeError(job.error['code'], job.error['message'], **job.error.get('details', {}))

    def wait(self, final=True):
        """Until every row is there; ``final``: and none of them a draft."""
        for job in (self.job, self.refining if final else None):
            if job is not None:
                with progress.waiting(job.task):
                    job.wait()
        if final and self.refining is not None:                # begun meanwhile
            with progress.waiting(self.refining.task):
                self.refining.wait()

    def stop(self):
        """The session is gone: nobody will ask any more."""
        for job in (self.job, self.refining):
            if job is not None:
                job.cancel()

    @staticmethod
    def _batches(rows):
        """Rows whose resistances are worked out together: one mesh of many small nets is several times faster than one for each."""
        out, size = [], 0
        for row in rows:
            if not out or size + row['rects'] > R_BATCH:
                out.append([])
                size = 0
            out[-1].append(row)
            size += row['rects']
        return out

    def _resistances(self, rows, cancelled=None):
        """Fill ``r_done`` for the rows: from the start of each net to its device ends (``rcprobe.ends``), and between its two farthest labels."""
        found, todo = {}, []
        for row in rows:
            note = None
            if row['rects'] > self.r_max_rects:
                note = 'too large to be worked out by itself: %d rectangles, the limit is %d (rMaxRects)' % (row['rects'], self.r_max_rects)
            elif row['rects'] > R_BATCH:
                memory.trim()
                if memory.used() + R_BYTES * row['rects'] > memory.limit():
                    note = NO_ROOM % round(memory.limit() / memory.MB)
            if note:
                found[row['net']] = {'ohm': None, 'note': note}
            else:
                todo.append(row)
        large = [r for r in todo if r['rects'] > R_COARSE]
        for some, accuracy in ((large, 'quick'), ([r for r in todo if r['rects'] <= R_COARSE], self.accuracy)):
            if some:
                nets, ends = [(r['net'], r['components']) for r in some], self.session.ends()
                try:
                    found.update(measure_many(self.ix, nets, ends, accuracy, cancelled))
                except MemoryError:                              # the system gave less than the limit promises
                    memory.trim()
                    found.update((r['net'], {'ohm': None, 'note': 'the memory did not suffice for %d rectangles' % r['rects']}) for r in some)
                    continue
                pins = dict((r['net'], self._two_pins(r)) for r in some if len(r['pins']) > 1)
                got = measure_many(self.ix, [n for n in nets if pins.get(n[0])], ends, accuracy, cancelled, pins=pins) if any(pins.values()) else {}
                for net, value in got.items():
                    found[net] = dict(found[net], pin=dict((k, value[k]) for k in ('ohm', 'note')), pins=[t['pin'] for t in pins[net]])
        self.r_done.update(found)

    def _two_pins(self, row):
        """The two labels of the net that are farthest apart, as terminals."""
        # farthest pair of pin centres
        pos = {}
        for c in row['components']:
            for p in self.ix.pins_by_comp.get(c, []):
                if p['name'] in row['pins'] and p['name'] not in pos:
                    b = p['bbox']
                    pos[p['name']] = (0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3]))
        names = sorted(pos)
        best = None
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a, b = pos[names[i]], pos[names[j]]
                d = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
                if best is None or d > best[0]:
                    best = (d, names[i], names[j])
        return [{'pin': best[1]}, {'pin': best[2]}] if best is not None else None

    # -------------------------------------------------------------- views
    def _net_electrical(self, row):
        comps = row['components']
        if any(c not in self.comp_done for c in comps):
            return None
        mine = set(comps)
        owners = collections.defaultdict(float)
        pairs = collections.defaultdict(float)
        mech = collections.defaultdict(float)
        for c in comps:
            for key, o in self.comp_done[c]['owners'].items():
                if key != 'substrate' and int(key) in mine:
                    continue          # other pieces of the same net (virtual connect)
                name = 'substrate' if key == 'substrate' else self.ix.comp_name[int(key)]
                owners[name] += o['fF']
                for k, v in o['pairs'].items():
                    pairs[k] += v
                for k, v in o['mech'].items():
                    mech[k] += v
        return owners, pairs, mech

    def has_wiring(self, net):
        """False for the substrate and for nets that are device interiors only: they have no view of their own."""
        if net not in self._wiring:
            comps = self.ix.net_comps.get(net)
            self._wiring[net] = bool(comps) and capmod.has_wiring(self.ix, comps)
        return self._wiring[net]

    def pair_value(self, net, other, a_to_b):
        """(fF, other direction | None, complete) for a pair of which ``net``'s own view is known."""
        if not self.has_wiring(other):
            return a_to_b, None, True
        comps = self.by_name[other]['components'] if other in self.by_name else self.ix.net_comps[other]
        if any(c not in self.comp_done for c in comps):
            return a_to_b, None, False
        back = 0.0
        for c in comps:
            for mine in self.ix.net_comps[net]:
                o = self.comp_done[c]['owners'].get(str(mine))
                if o is not None:
                    back += o['fF']
        return 0.5 * (a_to_b + back), back, True

    def net_row(self, row):
        out = dict((k, v) for k, v in row.items() if not k.startswith('_') and k != 'components')
        el = self._net_electrical(row)
        if el is None:
            out.update({'cTotalFF': None, 'cGroundFF': None, 'cSubstrateFF': None, 'cCouplingFF': None, 'cFloatingFF': None,
                        'topAggressor': None, 'status': 'pending'})
        else:
            owners, _, mech = el
            total = sum(owners.values())
            sub = owners.get('substrate', 0.0)
            gnd = sum(v for n, v in owners.items() if n != 'substrate' and self.classify(n) == 'ground')
            coup = total - sub - gnd
            if self.options.get('mergeSubstrate'):
                gnd, sub = gnd + sub, 0.0           # report the substrate as part of the ground nets
            aggr = sorted(((self.pair_value(row['net'], n, v)[0], n) for n, v in owners.items()
                           if n != 'substrate' and self.classify(n) not in ('ground', 'floating')), key=lambda a: (-round(a[0], 9), a[1]))
            out.update({'cTotalFF': total, 'cGroundFF': gnd, 'cSubstrateFF': sub, 'cCouplingFF': coup, 'cFloatingFF': owners.get(fill.NAME, 0.0),
                        'topAggressor': {'net': aggr[0][1], 'fF': aggr[0][0]} if aggr else None,
                        'byMechanism': dict(mech), 'status': 'done'})
        r = self.r_done.get(row['net'])
        out.update({'rMaxOhm': None, 'rMedianOhm': None, 'rFrom': None, 'rTo': None, 'rEnds': 0, 'rPinToPinOhm': None})
        if r is None:
            out['rStatus'] = 'pending' if self.r_auto else 'off'
            if not self.r_auto:
                out['rNote'] = 'resistances were switched off'
        else:
            out['rMaxOhm'], out['rMedianOhm'] = r.get('ohm'), r.get('median')
            if r.get('ohm') is not None:
                out.update({'rFrom': r['from'], 'rTo': r['to'], 'rEnds': r['ends'], 'rEstimate': bool(r.get('estimate'))})
            if r.get('note'):
                out['rNote'] = r['note']
            if r.get('pins'):
                out['rPins'], out['rPinToPinOhm'] = r['pins'], r['pin']['ohm']
                if r['pin']['note']:
                    out['rPinNote'] = r['pin']['note']
            out['rStatus'] = 'done' if r.get('ohm') is not None else 'n/a'
        f = self.rfar_done.get(row['net'])
        if f is not None:
            out['rToFarthestTerminalOhm'] = f.get('ohm')
            if f.get('to'):
                out['rFarthest'] = {'from': f.get('from'), 'to': f.get('to')}
            if f.get('note'):
                out['rFarthestNote'] = f['note']
            out['rFarthestStatus'] = 'done' if f.get('ohm') is not None else 'n/a'
        elif self.rfar_job is not None:
            out['rToFarthestTerminalOhm'] = None
            out['rFarthestStatus'] = 'pending'
        return out

    def net_rows(self):
        """Every row of the nets table. A netlist from an extractor names one ground net and lumps on it what all the others
        have to ground; ground nets carry that number next to the capacitance of their own metal."""
        rows = [self.net_row(r) for r in self.nets]
        others = [r for r in rows if r['netClass'] not in ('ground', 'floating')]
        if all(r['status'] == 'done' for r in rows):
            lumped = sum(r['cGroundFF'] + r['cSubstrateFF'] for r in others)
            for r in rows:
                if r['netClass'] == 'ground':
                    r['cGroundNodeFF'] = lumped
        return rows

    def coupling_rows(self, min_ff=COUPLING_MIN_FF, min_share=COUPLING_MIN_SHARE):
        """Unordered net pairs; both nets give the same value (one of them none, where a net has no
        wiring of its own); ``status`` stays "partial" until both nets are evaluated."""
        views = {}
        totals = {}
        for row in self.nets:
            el = self._net_electrical(row)
            if el is None:
                continue
            owners, _, _ = el
            totals[row['net']] = sum(owners.values())
            for other, v in owners.items():
                if other == 'substrate':
                    continue
                views[(row['net'], other)] = v
        pair_layers = collections.defaultdict(lambda: collections.defaultdict(float))
        for row in self.nets:
            comps = row['components']
            if any(c not in self.comp_done for c in comps):
                continue
            mine = set(comps)
            for c in comps:
                for key, o in self.comp_done[c]['owners'].items():
                    if key == 'substrate' or int(key) in mine:
                        continue
                    other = self.ix.comp_name[int(key)]
                    a, b = sorted([row['net'], other])
                    for k, v in o['pairs'].items():
                        la, lb = k.split('|')
                        if row['net'] != a:
                            la, lb = lb, la
                        pair_layers[(a, b)][(la, lb)] += v
        out = []
        done = set()
        for (a, b), v in views.items():
            key = tuple(sorted([a, b]))
            if key in done:
                continue
            done.add(key)
            # a net that is evaluated and does not see the other contributes 0, not "unknown"
            wired = [self.has_wiring(n) for n in key]
            ab = views.get((key[0], key[1]), 0.0 if key[0] in totals and wired[0] else None)
            ba = views.get((key[1], key[0]), 0.0 if key[1] in totals and wired[1] else None)
            known = [x for x in (ab, ba) if x is not None]
            both = len(known) == sum(wired)
            val = sum(known) / len(known)
            share = max(val / totals[n] for n in key if totals.get(n))
            if val < min_ff and share < min_share:
                continue
            nlay = pair_layers.get(key, {})
            scale = 1.0 / len(known)
            out.append({'netA': key[0], 'netB': key[1], 'fF': val, 'fFAtoB': ab, 'fFBtoA': ba,
                        'classA': self.classify(key[0]), 'classB': self.classify(key[1]),
                        'status': 'done' if both else 'partial',
                        'layerPairs': sorted([{'a': la, 'b': lb, 'fF': v * scale} for (la, lb), v in nlay.items()],
                                             key=lambda x: -x['fF']),
                        'minSpacingUm': None})
        out.sort(key=lambda r: -r['fF'])
        return out

    def spacing(self, net_a, net_b):
        key = tuple(sorted([net_a, net_b]))
        if key not in self.spacing_cache:
            self.spacing_cache[key] = min_spacing(self.ix, self.ix.comp_rects(self.ix.net_comps[key[0]]),
                                                  self.ix.comp_rects(self.ix.net_comps[key[1]]))
        return self.spacing_cache[key]

    def spacings(self, pairs, cancelled=None, report=None):
        """``spacing`` of many pairs: those close to each other all at once, the others one after the other. ``report(part)``: of 1."""
        todo = [p for p in sorted(set(tuple(sorted(p)) for p in pairs)) if p not in self.spacing_cache]
        near = 0.7 if len(todo) > 50 else 0.0
        if near:
            self.spacing_cache.update(min_spacings(self.ix, todo, cancelled=cancelled, report=lambda part: report(near * part) if report else None))
        rest = [p for p in todo if p not in self.spacing_cache]
        for n, pair in enumerate(rest):
            if cancelled is not None and cancelled():
                return
            self.spacing(*pair)
            if report is not None:
                report(near + (1.0 - near) * (n + 1) / len(rest))

    # -------------------------------------------------------------- optional work started on request
    def start_farthest(self):
        """Background pass for the optional ``rToFarthestTerminalOhm`` column (label -> farthest device contact)."""
        from .terminals import farthest_r
        with self.lock:
            if self.rfar_job is not None and self.rfar_job.state == 'running':
                return self.rfar_job
            todo = [r for r in sorted(self.nets, key=lambda r: r['_size']) if r['net'] not in self.rfar_done]
            if not todo:
                return None

            def run(job):
                job.progress(0, len(todo))
                for n, row in enumerate(todo):
                    if job.cancelled():
                        return None
                    if row['rects'] > self.r_max_rects:
                        res = {'ohm': None, 'note': 'not computed automatically: net has %d rectangles (> rMaxRects %d)'
                               % (row['rects'], self.r_max_rects)}
                    elif not row['pins']:
                        res = {'ohm': None, 'note': 'no pin or label on this net'}
                    else:
                        try:
                            with on(None):
                                res = farthest_r(self.session, row['net'], row['pins'], self.accuracy)
                        except ProbeError as error:
                            res = {'ohm': None, 'note': error.code + ': ' + error.message}
                    with self.lock:
                        self.rfar_done[row['net']] = res
                    job.progress(n + 1)
                return {'nets': len(todo)}
            self.rfar_job = jobs.Job('table-farthest-r', run)
            return self.rfar_job

    def start_spacing(self, rows):
        """Background fill of ``minSpacingUm`` for every coupling row (after the electrical job)."""
        if self.job is not None and self.job.state == 'running':
            return None
        with self.lock:
            if self.spacing_job is not None and self.spacing_job.state == 'running':
                return self.spacing_job
            todo = [(r['netA'], r['netB']) for r in rows
                    if tuple(sorted([r['netA'], r['netB']])) not in self.spacing_cache]
            if not todo:
                return None

            def run(job):
                job.progress(0, len(todo))
                self.spacings(todo, job.cancelled, lambda part: job.progress(int(part * len(todo))))
                return None if job.cancelled() else {'pairs': len(todo)}
            self.spacing_job = jobs.Job('table-spacing', run)
            return self.spacing_job

    # -------------------------------------------------------------- query
    def query(self, kind='nets', page=0, page_size=100, sort=None, filt=None, group_by=None, extra=None, locate=None,
              resume=False, after=None, final=False, _again=False):
        t0 = time.time()
        job = self.start(resume, final)
        filt = dict(filt or {})
        extra = list(extra or [])
        side_jobs = {}
        if kind == 'nets':
            if 'rToFarthestTerminalOhm' in extra:
                fj = self.start_farthest() or self.rfar_job
                if fj is not None and fj.state == 'running':
                    side_jobs['rToFarthestTerminalOhm'] = fj.id
            finished = len(self.finished)              # before the rows are made: one that comes in between is told next time
            rows = self.net_rows()
            if after is not None:                      # only what was completed since; the caller has the others
                new = set(self.finished[max(int(after), 0):finished])
                rows = [r for r in rows if r['net'] in new]
        elif kind == 'couplings':
            rows = self.coupling_rows(float(filt.get('minFF', COUPLING_MIN_FF)),
                                      float(filt.get('minShare', COUPLING_MIN_SHARE)))
            for r in rows:
                r['minSpacingUm'] = self.spacing_cache.get(tuple(sorted([r['netA'], r['netB']])))
        else:
            raise ProbeError('RCP-E4001', 'kind must be nets or couplings')
        rows = _filter(rows, filt, kind)
        sort_incomplete = False
        if kind == 'couplings':
            missing = sum(1 for r in rows if r['minSpacingUm'] is None)
            sk = sort.get('key') if isinstance(sort, dict) else (sort or '').lstrip('-')
            sort_incomplete = bool(missing) and sk == 'minSpacingUm'
        rows = _sort(rows, sort, kind)
        group_list = None
        if group_by:
            rows, group_list = _group(rows, group_by, kind)
        total = len(rows)
        located = None
        if locate:
            located = _locate(rows, locate, kind)
            if located >= 0 and locate.get('page'):
                page = located // max(1, min(int(page_size or 100), 5000))
        page = max(0, int(page or 0))
        page_size = max(1, min(int(page_size or 100), 5000))
        view = rows[page * page_size:(page + 1) * page_size]
        if kind == 'couplings':
            for r in view:
                if r['minSpacingUm'] is None:
                    r['minSpacingUm'] = self.spacing(r['netA'], r['netB'])
            sj = self.start_spacing(rows)
            spacing_pending = sum(1 for r in rows if tuple(sorted([r['netA'], r['netB']])) not in self.spacing_cache)
            if sort_incomplete and not spacing_pending and not _again:
                # the background fill finished while this query ran: answer with the complete order
                return self.query(kind, page, page_size, sort, filt, group_by, extra, locate, after=after, _again=True)
            sj = sj or self.spacing_job
            if sj is not None and sj.state == 'running':
                side_jobs['minSpacingUm'] = sj.id
        groups = collections.Counter(r.get('group', '') for r in rows) if kind == 'nets' else None
        pending = sum(1 for r in self.nets if any(c not in self.comp_done for c in r['components']))
        pending_r = sum(1 for r in self.nets if r['net'] not in self.r_done) if self.r_auto else 0
        out = {'schema': 'rcprobe.table.v1', 'kind': kind, 'rows': view, 'total': total, 'page': page,
               'pageSize': page_size, 'nets': len(self.nets), 'pendingNets': pending,
               'pendingR': pending_r,
               'jobState': ('cancelled' if self.job.cancelled() else self.job.state) if self.job is not None else None,
               'jobId': job.id if job is not None else (self.job.id if self.job is not None else None),
               'units': {'C': 'fF', 'R': 'ohm', 'spacing': 'um'},
               'notes': ['electrical columns fill in as the background job runs (status "pending" until then)',
                         'cGroundFF = capacitance to nets of class "ground"; cSubstrateFF = to the substrate; '
                         'cCouplingFF = to every other net; cFloatingFF = the part of it to floating metal (fill)',
                         'cSubstrateFF includes what wiring has to the inside of ideal devices; cGroundNodeFF (ground nets) = the '
                         'ground + substrate part of all other nets, the value on the ground node of an extracted netlist',
                         'couplings: one value per pair (fFAtoB, fFBtoA repeat it; one of them null '
                         'where a net has no wiring outside device interiors); rows below %.3g fF and '
                         '%.0f%% of both totals are hidden by default' % (COUPLING_MIN_FF, 100 * COUPLING_MIN_SHARE)],
               'devices': {'mode': self.ix.device_mode}, 'timing': {'querySeconds': round(time.time() - t0, 4)}}
        if job is not None and job.state == 'running':
            out['progress'] = now = job.task.to_dict()
            # somebody who wants final values from the start waits for the edge tables of a technology that is new here
            m = self.ix.cap_models.get(self.accuracy)
            if self._final and m is not None and m.outlines.field.filling:
                now['stage'] = 'tables'
                now.pop('etaS', None)
            out['stage'] = now.get('stage')
            if 'etaS' in now:
                out['etaS'] = now['etaS']
        if kind == 'nets':
            out['next'] = finished
        if self.job is not None and self.job.error:
            out['error'] = self.job.error
        m = self.ix.cap_models.get(self.accuracy)
        if m is not None and m.sums is not None:
            out['memory'] = {'limitMB': int(round(memory.limit() / memory.MB)), 'reduced': True, 'message': REDUCED % round(memory.limit() / memory.MB)}
            out['notes'].append(out['memory']['message'])
        if self.draft:
            out['draft'] = self.refining.to_dict() if self.refining is not None else {'state': 'running', 'done': 0, 'total': 0}
        if side_jobs:
            out['columnJobs'] = side_jobs
        if located is not None:
            out['located'] = located
        if kind == 'couplings':
            out['spacingPending'] = spacing_pending
            if sort_incomplete:
                out['sortIncomplete'] = True
                out['notes'].append('minimum spacing is still being computed for %d pairs; rows without it are '
                                    'listed last' % spacing_pending)
        if group_list is not None:
            out['groupBy'] = group_by
            out['groupList'] = group_list
        if groups is not None:
            out['groups'] = {'module': dict(collections.Counter(r['group'] for r in rows)),
                             'netClass': dict(collections.Counter(r['netClass'] for r in rows)),
                             'layerSet': dict(collections.Counter(r['layerSet'] for r in rows))}
        if self.cache_hit:
            out['cache'] = self.cache_hit
        return out

    def export(self, kind='nets', fmt='csv', filt=None, names=None):
        """CSV or JSON of every row, or of those ``filt`` (as in :meth:`query`) keeps. ``names`` (layout net -> schematic name): the schematic's stand in
        ``net``, ``netA``, ``netB``, those of the layout in ``layoutNet`` ..."""
        if kind not in GROUP_KEYS:
            raise ProbeError('RCP-E4001', 'kind must be nets or couplings')
        filt = dict(filt or {})
        if kind == 'nets':
            rows = _filter(self.net_rows(), filt, kind)
        else:
            rows = _filter(self.coupling_rows(float(filt.get('minFF', COUPLING_MIN_FF)),
                                              float(filt.get('minShare', COUPLING_MIN_SHARE))), filt, kind)
            progress.stage('spacing')
            self.spacings([(r['netA'], r['netB']) for r in rows], report=lambda part: progress.count(int(part * len(rows)), len(rows)))
            for r in rows:
                r['minSpacingUm'] = self.spacing(r['netA'], r['netB'])
        if names:
            rows = [renamed(r, names) for r in rows]
        if fmt == 'json':
            return json.dumps({'schema': 'rcprobe.table.v1', 'kind': kind, 'rows': rows}, default=float)
        cols = (['net', 'netClass', 'group', 'shapeCount', 'layerSet', 'cTotalFF', 'cGroundFF', 'cSubstrateFF',
                 'cCouplingFF', 'cFloatingFF', 'topAggressor', 'rMaxOhm', 'rMedianOhm', 'rFrom', 'rTo', 'rEnds', 'rPinToPinOhm', 'rStatus', 'rNote', 'status'] if kind == 'nets'
                else ['netA', 'netB', 'fF', 'fFAtoB', 'fFBtoA', 'minSpacingUm', 'layerPairs', 'status'])
        if names:
            cols += ['layoutNet'] if kind == 'nets' else ['layoutNetA', 'layoutNetB']
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        for r in rows:
            line = []
            for c in cols:
                v = r.get(c)
                if c == 'topAggressor' and v:
                    v = '%s:%.6g' % (v['net'], v['fF'])
                elif c == 'layerPairs' and v:
                    v = ';'.join('%s-%s:%.4g' % (x['a'], x['b'], x['fF']) for x in v[:6])
                line.append('' if v is None else v)
            w.writerow(line)
        return buf.getvalue()


def renamed(row, names):
    """A row with the names of the schematic."""
    out = dict(row)
    for key in ('net', 'netA', 'netB'):
        if key in out:
            out['layout' + key[0].upper() + key[1:]] = out[key]
            out[key] = names.get(out[key], out[key])
    if out.get('topAggressor'):
        out['topAggressor'] = dict(out['topAggressor'], net=names.get(out['topAggressor']['net'], out['topAggressor']['net']))
    return out


GROUP_KEYS = {
    'nets': {'module': lambda r: r.get('group') or '(top)', 'netClass': lambda r: r.get('netClass') or 'signal',
             'layerSet': lambda r: r.get('layerSet') or '(none)'},
    'couplings': {'layerPair': lambda r: ('%s-%s' % (r['layerPairs'][0]['a'], r['layerPairs'][0]['b'])
                                          if r.get('layerPairs') else '(none)'),
                  'netClass': lambda r: '-'.join(sorted([r.get('classA') or '?', r.get('classB') or '?']))},
}
GROUP_SUMS = {'nets': ('cTotalFF', 'cGroundFF', 'cSubstrateFF', 'cCouplingFF', 'cFloatingFF'), 'couplings': ('fF',)}


def _group(rows, group_by, kind):
    """Stable re-order of sorted rows by group (groups by name; ground/power/signal first for classes).

    Returns (rows, [{key, count, offset, pending, sums: {col: fF}}]) where ``offset`` is the index of the
    group's first row in the returned order (rows inside a group keep the requested sort)."""
    fn = GROUP_KEYS.get(kind, {}).get(group_by)
    if fn is None:
        raise ProbeError('RCP-E4001', 'groupBy for %s must be one of %s' % (kind, ', '.join(sorted(GROUP_KEYS[kind]))))
    buckets = collections.OrderedDict()
    for r in rows:
        buckets.setdefault(fn(r), []).append(r)
    rank = {'ground': 0, 'power': 1, 'signal': 2, 'floating': 4}
    keys = sorted(buckets, key=lambda k: (rank.get(k, 3), str(k).upper()))
    out, groups = [], []
    for k in keys:
        items = buckets[k]
        sums = {}
        for col in GROUP_SUMS[kind]:
            vals = [r.get(col) for r in items if r.get(col) is not None]
            sums[col] = float(sum(vals)) if vals else None
        groups.append({'key': k, 'count': len(items), 'offset': len(out), 'sums': sums,
                       'pending': sum(1 for r in items if r.get('status') == 'pending')})
        out.extend(items)
    return out, groups


def _locate(rows, locate, kind):
    """Index of a net (nets) or of a pair / first pair touching a net (couplings) in the final order."""
    net = locate.get('net')
    other = locate.get('other')
    for i, r in enumerate(rows):
        if kind == 'nets':
            if r['net'] == net:
                return i
        elif other:
            if set((r['netA'], r['netB'])) == set((net, other)):
                return i
        elif net in (r['netA'], r['netB']):
            return i
    return -1


def _match(value, pattern):
    if pattern is None or pattern == '':
        return True
    value, pattern = str(value).upper(), str(pattern).upper()
    if any(ch in pattern for ch in '*?['):
        return fnmatch.fnmatchcase(value, pattern)
    return pattern in value


def _filter(rows, filt, kind):
    search, names = filt.get('search'), filt.get('names') or {}                # names: what else a net is called
    called = lambda net: _match(net, search) or net in names and _match(names[net], search)
    out = []
    for r in rows:
        if kind == 'nets':
            if search and not (called(r['net']) or any(p.upper() == search.upper() for p in r.get('pins') or ())):
                continue
            if filt.get('netClass') and r['netClass'] != filt['netClass']:
                continue
            if filt.get('group') and not str(r['group']).startswith(filt['group']):
                continue
            if filt.get('layer') and filt['layer'] not in r['layers']:
                continue
            if filt.get('named') is not None and bool(r['named']) != bool(filt['named']):
                continue
            if filt.get('status') and r['status'] != filt['status']:
                continue
        else:
            if search and not (called(r['netA']) or called(r['netB'])):
                continue
            if filt.get('net') and filt['net'] not in (r['netA'], r['netB']):
                continue
        out.append(r)
    return out


def _sort(rows, sort, kind):
    if not sort:
        sort = {'key': 'cTotalFF' if kind == 'nets' else 'fF', 'desc': True}
    if isinstance(sort, str):
        sort = {'key': sort.lstrip('-'), 'desc': sort.startswith('-')}
    key, desc = sort.get('key'), bool(sort.get('desc', False))

    def k(r):
        v = r.get(key)
        if isinstance(v, dict):
            v = v.get('fF')
        if isinstance(v, list):
            v = len(v)
        missing = v is None
        if isinstance(v, str):
            return (missing, 0.0, v.upper())
        return (missing, -(v or 0.0) if desc else (v or 0.0), '')
    return sorted(rows, key=lambda r: (r.get('netClass') == 'floating',) + k(r))             # fill below all nets, whatever the order


def min_spacings(ix, pairs, radii=(0.4, 1.5), cancelled=None, report=None, chunk=20000):
    """``min_spacing`` for the pairs of nets that are no farther apart than the last of ``radii``, um: ``{(net, net): um}``, the names of a pair in order."""
    from probecore.spatial import GridIndex
    names = sorted(set(n for p in pairs for n in p))
    number, count = dict((n, k) for k, n in enumerate(names)), len(names)
    of_comp = np.full(ix.n_comp, -1, dtype=np.int64)
    for n in names:
        of_comp[ix.net_comps[n]] = number[n]
    net = np.where(ix.r_ideal, -1, of_comp[ix.comp])
    conductor = np.array([l.is_conductor for l in ix.layers])[ix.r_layer]
    z = np.array([[np.nan if v is None else v for v in (l.zb, l.zt)] for l in ix.layers], dtype=float)[ix.r_layer]
    wanted, out = np.unique(np.array([number[a] * count + number[b] for a, b in pairs], dtype=np.int64)), {}
    for turn, rad in enumerate(radii):
        there = np.zeros(count + 1, dtype=bool)
        there[wanted // count] = there[wanted % count] = True
        there[-1] = False
        ids = np.nonzero(there[net])[0]
        if not len(ids):
            break
        best, grid = np.full(len(wanted), np.inf), GridIndex(ix.R[ids])
        ask = ids[conductor[ids]]
        for start in range(0, len(ask), chunk):
            if cancelled is not None and cancelled():
                return out
            a = ask[start:start + chunk]
            q, k = grid.query_pairs(ix.R[a] + np.array([-rad, -rad, rad, rad]), pad=0.0)
            a, b = a[q], ids[k]
            ok = net[a] < net[b]
            a, b = a[ok], b[ok]
            code = net[a] * count + net[b]
            at = np.minimum(np.searchsorted(wanted, code), len(wanted) - 1)
            ok = wanted[at] == code
            a, b, at = a[ok], b[ok], at[ok]
            gap = lambda lo, hi: np.maximum(0.0, np.maximum(lo[b] - hi[a], lo[a] - hi[b]))
            d = np.sqrt(gap(ix.R[:, 0], ix.R[:, 2]) ** 2 + gap(ix.R[:, 1], ix.R[:, 3]) ** 2 + gap(z[:, 0], z[:, 1]) ** 2)
            order = np.lexsort((d, at))
            at, d = at[order], d[order]
            first = np.concatenate([[True], np.diff(at) != 0]) if len(at) else np.zeros(0, dtype=bool)
            best[at[first]] = np.minimum(best[at[first]], d[first])
            if report is not None:
                report((turn + min(1.0, float(start + chunk) / len(ask))) / len(radii))
        done = best <= rad
        out.update(((names[c // count], names[c % count]), float(d)) for c, d in zip(wanted[done].tolist(), best[done]))
        wanted = wanted[~done]
        if not len(wanted):
            break
    return out


def min_spacing(ix, a, b, radii=(1.0, 4.0, 16.0, 64.0)):
    """Smallest 3-D gap between two rectangle sets (rect boxes x layer z ranges), um."""
    a = np.asarray(a, dtype=np.int64)
    b = np.asarray(b, dtype=np.int64)
    a = a[np.array([l.is_conductor for l in ix.layers])[ix.r_layer[a]]] if len(a) else a
    if not len(a) or not len(b):
        return None
    from probecore.spatial import GridIndex
    z = np.array([[np.nan if v is None else v for v in (l.zb, l.zt)] for l in ix.layers], dtype=float)
    az, bz = z[ix.r_layer[a]], z[ix.r_layer[b]]
    grid = GridIndex(ix.R[b])
    for rad in radii:
        q, k = grid.query_pairs(ix.R[a] + np.array([-rad, -rad, rad, rad]), pad=0.0)
        if not len(q):
            continue
        ra, rb = ix.R[a[q]], ix.R[b[k]]
        dx = np.maximum(0, np.maximum(rb[:, 0] - ra[:, 2], ra[:, 0] - rb[:, 2]))
        dy = np.maximum(0, np.maximum(rb[:, 1] - ra[:, 3], ra[:, 1] - rb[:, 3]))
        dz = np.maximum(0, np.maximum(bz[k, 0] - az[q, 1], az[q, 0] - bz[k, 1]))
        d = np.sqrt(dx * dx + dy * dy + dz * dz)
        m = float(d.min())
        if m <= rad:
            return m
    return None
