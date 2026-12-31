"""One net at once: what the designer asks while drawing it.

``quick`` works out one net and nothing else - no table, no other net's capacitance:

* C: total, its split, and the strongest neighbours with the place where each of them couples most;
* R: from the net's port to the device contacts and other ports, the largest first, and in which layers it is;
* the way through a coil, when the net ends in one.

``tier`` ``quick`` (the default) does not wait for what costs much and changes little: a net with a great many places is
sampled (``estimate.py``), its mesh is coarser, and tables of a technology seen for the first time are rough until the
background has solved them. An answer that any of this touched says so (``estimate``); for the others it is the number of the
full extraction, as always with ``tier`` ``full``.

After an edit of the layout a result that the edit cannot have changed is taken over (``QuickQueries.adopt``).
"""
from __future__ import division

import threading
import time

import numpy as np

from probecore.aliases import aliases
from probecore import fill, progress
from probecore.errors import ProbeError
from probecore.jsonutil import plain
from probecore.session import Feature, content_key
from . import cap as capmod
from .ends import measure
from .estimate import asking, settle, survey, telling
from .neighbours import neighbours
from .queries import RcQueries
from .resistance import resistance
from .table import SOLVED, NetClassifier

SCHEMA = 'rcprobe.quick.v1'


class QuickQueries(Feature):
    def __init__(self, session):
        Feature.__init__(self, session)
        self.rc = session.feature('rcprobe', RcQueries)
        self._done = {}                       # request -> (net, part)
        self._before, self._change = {}, None
        self._guard = threading.Lock()

    def adopt(self, earlier, change):
        if change.same_tech:
            self._before, self._change = dict(earlier._done), change

    # ---------------------------------------------------------------- the answer
    def quick(self, net=None, indices=None, top=5, accuracy='coarse', parts=('c', 'r'), classes=None, cancelled=None, tier='quick', names=()):
        """``parts``: ``c`` (capacitance), ``r`` (resistance), so that a client can show one while the other is on its way."""
        if tier not in ('quick', 'full'):
            raise ProbeError('RCP-E4001', 'tier must be quick or full')
        if tier == 'quick' and accuracy == 'coarse':
            accuracy = 'quick'
        with asking():
            return self._quick(net, indices, top, accuracy, parts, classes, cancelled, names)

    def prepare(self):
        """Get ready in the background what every net needs, while the user still looks for one. Returns the thread."""
        def run():
            try:
                survey(capmod.model(self.session.net_ix))
            except ProbeError:
                pass                                    # whoever asks for a net will be told
        thread = threading.Thread(target=run)
        thread.daemon = True
        thread.start()
        return thread

    def _quick(self, net, indices, top, accuracy, parts, classes, cancelled, names):
        t0 = time.time()
        if net is None:
            net = self._net_of(indices, names)
        comps = self.comps(net)
        ix = self.session.net_ix
        rects = ix.comp_rects(comps)
        out = {'schema': SCHEMA, 'kind': 'quick', 'sessionId': self.id, 'net': net, 'pieces': len(comps),
               'tier': 'quick' if accuracy == 'quick' else 'full',
               'shapeIndices': np.unique(ix.r_shape[rects]).tolist(),
               'layers': [ix.layers[l].name for l in np.unique(ix.r_layer[rects]) if ix.layers[l].is_conductor]}
        for part, make in (('c', self._capacitance), ('r', self._resistance)):
            if part in parts:
                key = content_key([part, net, top, accuracy, classes])
                out[part] = self._result(key, net, part, lambda: make(net, top, accuracy, classes, cancelled))
        if 'r' in parts:
            out['through'] = self._through(net, accuracy, cancelled)
        out['estimate'] = any(out[part].get('estimate') for part in ('c', 'r') if part in out)
        out['joint'] = self._joint_shapes(comps)
        out['alongside'] = self._alongside(comps, out['joint'])
        out['title'] = self.title(net)
        out['timing'] = {'totalSeconds': round(time.time() - t0, 3)}
        return plain(out)

    def _net_of(self, indices, names=()):
        """The net of what is selected in a viewer: of its metal; else by name, for a net that is known by a pin only; else of
        the metal below the shapes (a pin figure on a layer of its own)."""
        ix = self.session.net_ix
        found = self.rc.net_of(indices)['nets']
        if not found or not found[0]['wiring']:
            for name in names or ():
                name = aliases(self.session).resolve(name)
                if name in ix.net_comps and capmod.has_wiring(ix, ix.net_comps[name]):
                    return name
        if not found:
            below = self._below(indices)
            if below is not None:
                return below
            raise ProbeError('RCP-E2001', 'the selected shapes are on no layer the technology describes, and there is no metal under them')
        if not found[0]['wiring']:
            raise ProbeError('RCP-E2001', 'the selected metal is inside devices only: it has no parasitics of its own')
        if found[0]['net'] == fill.NAME:
            raise ProbeError('RCP-E2001', 'the selected metal is fill: one of many equal pieces that nothing connects, so it belongs to no net. '
                             'What the nets have to all of them together is the entry "%s"' % fill.NAME)
        return found[0]['net']

    def _below(self, indices):
        ix, layout = self.session.net_ix, self.session.layout
        boxes = [layout.shape_bbox[int(i)] for i in list(indices or [])[:50] if 0 <= int(i) < layout.n_shapes]
        for at in ix.comps_at([(0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3])) for b in boxes]) if boxes else []:
            for comp, _ in sorted(at, key=lambda hit: -ix.tech.layer(hit[1]).zt):
                if capmod.has_wiring(ix, [comp]):
                    return ix.comp_name[comp]
        return None

    def title(self, net):
        """What to call metal that has no name: where it is and on which layer; ``None`` for a net with a name."""
        ix, layout = self.session.net_ix, self.session.layout
        if net == fill.NAME and net in ix.net_comps:
            return '%s (%d pieces)' % (net, ix.stats['floatingPieces'])
        if not str(net).startswith('_s') or net not in ix.net_comps:
            return None
        rects = ix.comp_rects(ix.net_comps[net], include_ideal=True)
        shapes = np.unique(ix.r_shape[rects])[:2000]
        paths = [layout.shape_path[int(s)].split('/') for s in shapes]
        same = 0
        while all(len(p) > same and p[same] == paths[0][same] for p in paths):
            same += 1
        where = '/'.join(paths[0][:same][-2:]) or layout.cell
        area = np.zeros(len(ix.layers))
        np.add.at(area, ix.r_layer[rects], (ix.R[rects, 2] - ix.R[rects, 0]) * (ix.R[rects, 3] - ix.R[rects, 1]))
        area[[k for k, layer in enumerate(ix.layers) if layer.is_cut]] *= 1e-6
        return 'unnamed %s in %s' % (ix.layers[int(np.argmax(area))].name, where)

    def _alongside(self, comps, joint):
        """Metal behind the coil, up to its other end: the resistance through the coil depends on it as well."""
        if not joint:
            return []
        ix, whole = self.session.net_ix, self.session.ix
        metal = np.unique(whole.comp[ix.comp_rects(comps, include_ideal=True)])
        other = np.isin(whole.comp, metal) & ~np.isin(ix.comp, comps)
        return np.setdiff1d(np.unique(ix.r_shape[other]), joint).tolist()

    def _result(self, key, net, part, make):
        with self._guard:
            hit = self._done.get(key)
        if hit is not None and part == 'c' and hit[1].get('estimate') and self._extracted() != hit[1]['sampling']['extracted']:
            hit = None                                      # an extraction has been here since
        if hit is not None:
            return dict(hit[1], cached=True)
        got = self._taken_over(key, net, part)
        if got is None:
            t0 = time.time()
            got = make()
            got['seconds'] = round(time.time() - t0, 3)
        if (got.get('sampling') or {}).get('drafts'):
            return dict(got, cached=False)                  # better numbers are on their way
        with self._guard:
            self._done[key] = (net, got)
            while len(self._done) > 64:
                self._done.pop(next(iter(self._done)))
        return dict(got, cached=False)

    def _extracted(self):
        """How much of the layout the full extraction has evaluated."""
        return int(sum(h.sum() for h in capmod.model(self.session.net_ix).have.values()))

    # ---------------------------------------------------------------- after an edit
    def _taken_over(self, key, net, part):
        """The earlier result when the net is the same metal and, for C, nothing within reach of it was edited."""
        name, got = self._before.pop(key, (None, None))
        if name != net:
            return None
        ix, pieces = self.session.net_ix, self._change.nets
        same = set(int(c) for c in pieces.same.tolist() if c >= 0)
        comps = set(int(c) for c in ix.net_comps[net])
        if not comps <= same or 'error' in got:
            return None
        number = self._change.shape_map
        now = lambda shape: int(number[shape]) if shape is not None else None
        if part == 'r':
            return dict(got, takenOver=True)
        if comps & set(pieces.near(capmod.sight(ix))):
            return None
        rows = []
        for row in got['couplings']:
            a, b = dict(row['at'], shapeIndex=now(row['at']['shapeIndex'])), row['other'] and dict(row['other'])
            if b is not None:
                b['shapeIndex'] = now(b['shapeIndex'])
                if a['shapeIndex'] < 0 or b['shapeIndex'] < 0 or ix.comp_name[int(ix.shape_comp[b['shapeIndex']])] != row['net']:
                    return None
            rows.append(dict(row, at=a, other=b))
        maps = got['maps']
        shapes = [now(s) for s in maps['shapeIndices']]
        return dict(got, couplings=rows, maps=dict(maps, shapeIndices=shapes), takenOver=True) if min(shapes) >= 0 else None

    # ---------------------------------------------------------------- C
    def _capacitance(self, net, top, accuracy, classes, cancelled):
        progress.stage('fields')
        if accuracy == 'quick':
            ix = self.session.net_ix
            target = ix.comp_rects(self.comps(net))
            rows = capmod.rows_of(ix, target, accuracy, cancelled)
            settle(capmod.model(ix))
            whole = capmod.capacitance(ix, target, accuracy=accuracy, cancelled=cancelled, rows=rows)
            near = neighbours(ix, target, top=int(top) + 2, accuracy=accuracy, cancelled=cancelled, rows=rows)
        else:
            whole = self.rc.capacitance(net=net, accuracy=accuracy, cancelled=cancelled)
            near = self.rc.neighbours(net=net, top=int(top) + 2, accuracy=accuracy, cancelled=cancelled)
        how = whole['model']['sampling']
        if how is not None:
            how = dict(how, extracted=self._extracted())
            if how['drafts']:
                how['jobId'] = telling(capmod.model(self.session.net_ix)).id
        kind = NetClassifier(classes)
        total = whole['C_total']
        by = dict((r['net'], r['fF']) for r in whole['byNet'])
        ground = sum(v for n, v in by.items() if n != 'substrate' and kind(n) == 'ground')
        layers = {}
        for row in whole['byLayerPair']:
            layers[row['layer']] = layers.get(row['layer'], 0.0) + row['fF']
        rows = []
        for n in near['neighbours']:
            if n['net'] == 'substrate':
                continue
            mech = max(n['byMechanism'].items(), key=lambda kv: kv[1])[0]
            rows.append({'net': n['net'], 'title': self.title(n['net']), 'fF': n['fF'], 'share': n['share'], 'netClass': kind(n['net']),
                         'minSpacingUm': n['minSpacingUm'], 'mechanism': mech, 'byMechanism': n['byMechanism'],
                         'at': n['strongest']['a'], 'other': n['strongest']['b'], 'placeFF': n['strongest']['fF']})
        wires = [r for r in rows if r['netClass'] != 'floating'][:int(top)]
        rows = [r for r in rows if r['netClass'] == 'floating' or r in wires]              # fill takes nobody's place
        return {'estimate': bool(how) and (how['evaluated'] < how['samples'] or how['drafts'] > 0), 'sampling': how,
                'cTotalFF': total, 'cSubstrateFF': by.get('substrate', 0.0), 'cGroundFF': ground, 'cFloatingFF': by.get(fill.NAME, 0.0),
                'cCouplingFF': total - by.get('substrate', 0.0) - ground, 'couplings': rows,
                'neighbourCount': near['neighbourCount'] - (1 if 'substrate' in by else 0),
                'byLayer': [{'layer': k, 'fF': v} for k, v in sorted(layers.items(), key=lambda kv: -kv[1])[:4]],
                'maps': dict((k, whole['maps'][k]) for k in ('shapeIndices', 'capFF')),
                'reachUm': capmod.sight(self.session.net_ix), 'model': whole['model']}

    # ---------------------------------------------------------------- R
    def _resistance(self, net, top, accuracy, classes, cancelled):
        """From the start of the net to its device ends, the highest first (``rcprobe.ends``): the value of the table, and in which layers it is."""
        progress.stage('mesh')
        ix = self.session.net_ix
        got, mesh, sol, ports, start, values = measure(ix, net, self.comps(net), self.rc.ends(), accuracy, cancelled, lambda part: progress.count(part, 1.0),
                                                       lambda part: progress.count(part, 1.0))
        out = {'ohm': got['ohm'], 'median': got['median'], 'paths': [], 'endPoints': got['ends'] + 1 if ports else 0, 'devices': got['of'], 'note': got['note'],
               'estimate': got['estimate']}
        if ports is None:
            return out
        order = [k for k in np.argsort(-np.round(values, 9), kind='mergesort') if k != start][:int(top)]
        pot = np.concatenate([sol['potentials'], np.zeros((mesh.n_nodes, 1))], axis=1)
        of_group = np.array([g['layer'] for g in mesh.groups] or [0], dtype=np.int64)
        place = np.where(mesh.ekind >= 0, mesh.ekind, of_group[np.minimum(np.maximum(-1 - mesh.ekind, 0), len(of_group) - 1)])
        for k in order:
            drop = pot[mesh.ei, start] - pot[mesh.ei, k] - pot[mesh.ej, start] + pot[mesh.ej, k]
            power = np.bincount(place, weights=np.where(np.isfinite(drop), mesh.eg * drop * drop, 0.0))
            by_layer = dict((ix.layers[int(l)].name, float(power[l])) for l in np.nonzero(power)[0])
            power = sum(by_layer.values()) or 1.0
            out['paths'].append({'from': _end(ports[start]), 'to': _end(ports[int(k)]), 'ohm': float(values[k]),
                                 'layers': [{'layer': n, 'share': p / power} for n, p in
                                            sorted(by_layer.items(), key=lambda kv: -kv[1])[:3]]})
        return out

    # ---------------------------------------------------------------- the coil
    def _joint_shapes(self, comps):
        """Metal of the coil this net ends in: drawn with the net, not measured with it."""
        ix, whole = self.session.net_ix, self.session.ix
        joint = getattr(ix, 'r_joint', None)
        if joint is None:
            return []
        metal = np.unique(whole.comp[ix.comp_rects(comps, include_ideal=True)])       # both ends and the coil
        return np.unique(ix.r_shape[joint & np.isin(whole.comp, metal)]).tolist()

    def _through(self, net, accuracy, cancelled):
        """End to end through every device whose own metal joins this net to another one."""
        ix, whole = self.session.net_ix, self.session.ix
        if ix is whole:
            return []
        out = []
        names = set([net] + [p['name'] for p in self.pins(net)])
        for warning in ix.warnings:
            if warning.get('code') != 'nets-joined-by-device':
                continue
            for item in warning['items']:
                mine = [n for n in item['nets'] if n in names]
                for other in item['nets'] if mine else []:
                    if other in names:
                        continue
                    row = {'instance': item['instance'], 'from': mine[0], 'to': other}
                    try:
                        row['ohm'] = self._end_to_end(mine[0], other, net, accuracy, cancelled)
                    except ProbeError as error:
                        row['ohm'], row['note'] = None, error.message
                    out.append(row)
        return out

    def _end_to_end(self, a, b, net, accuracy, cancelled):
        ix = self.session.ix
        comps = set(c for c in range(ix.n_comp) for p in ix.pins_by_comp.get(c, []) if p['name'] == a) & \
            set(c for c in range(ix.n_comp) for p in ix.pins_by_comp.get(c, []) if p['name'] == b)
        if not comps:
            raise ProbeError('RCP-E2005', 'the two ends are not one piece of metal')

        def run():
            return {'R': resistance(ix, ix.comp_rects(sorted(comps)), [{'pin': a}, {'pin': b}], accuracy=accuracy,
                                    cancelled=cancelled, want_maps=False)['R']}
        return self.cached(content_key(['through', sorted([a, b]), accuracy]), run)['R']


def _end(end):
    return {'label': end['label'], 'also': end.get('also', []), 'kind': end['kind'], 'spec': end['spec']}


# -------------------------------------------------------------------- around the table
def net_names(session):
    """Every net worth looking for: ``[{net, names, shapes, pins}]``, named ones first, the largest first."""
    table = aliases(session).table()
    rows = [{'net': r['name'], 'names': table['nets'].get(r['name'], []), 'shapes': r['shapes'], 'pins': r['pins'][:12]}
            for r in session.nets() if r['named'] or r['name'] in table['nets']]
    return {'kind': 'net-names', 'version': table['version'], 'nets': rows}


def net_of_coil(session, path):
    """A net that ends in the coil of the instance ``path`` (or of one inside or around it)."""
    path = str(path)
    for warning in session.net_ix.warnings:
        for item in warning['items'] if warning.get('code') == 'nets-joined-by-device' else []:
            at = item['instance']
            if at == path or at.startswith(path + '/') or path.startswith(at + '/'):
                for name in item['nets']:
                    if aliases(session).resolve(name) in session.net_ix.net_comps:
                        return aliases(session).resolve(name)
    raise ProbeError('RCP-E2001', '%s is not a coil between two nets: choose a net' % path)


def net_row(rc, net, options=None):
    """One row of the table (``kind: nets``) with its values, computed now if need be. No other net is evaluated and no job is
    started; a table that runs later has this row already."""
    from probecore.jsonutil import plain as numbers
    state = rc.table_state(options)
    row = state.by_name.get(net)
    if row is None:
        raise ProbeError('RCP-E2001', 'net %s has no wiring outside devices' % net if net in rc.net_ix.net_comps
                         else 'unknown net %s' % net)
    todo = [comp for comp in row['components'] if comp not in state.comp_done]
    if todo:
        progress.stage('prepare')
        model = capmod.model(state.ix, state.accuracy)
        lock = model.outlines.lock
        if not lock.acquire(False):
            progress.stage('waiting')                       # an extraction is at the middle of a portion
            lock.acquire()
        try:                                                # it must not come in between the evaluation and the sum
            progress.stage('fields')
            model.ensure(model.around(todo), draft=[0, SOLVED] if state.draft else None, sums=True)     # as rough as the rest of the table
            progress.stage('sums')
            state.comp_done.update(capmod.by_component(model, todo))
        finally:
            lock.release()
    if state.r_auto and net not in state.r_done:
        state._resistances([row])
    return numbers({'kind': 'net-row', 'sessionId': rc.id, 'row': state.net_row(row)})


def table_state(rc):
    """``{state: none | running | done | cancelled, ...}`` of the full extraction of this session."""
    best = {'state': 'none'}
    for table in list(rc._tables.values()):
        job = table.job
        if job is None:
            continue
        state = 'running' if job.state == 'running' and not job.cancelled() else 'cancelled' if job.cancelled() else 'done'
        best = {'state': state, 'jobId': job.id, 'options': table.options}
        if state != 'cancelled':
            break
    return best
