"""From where to where the resistance of a net is measured, and that resistance.

A net has one number to compare it by: from where the signal comes in to the device end that is hardest to reach, and next to it the
median over all device ends.

* **Start.** The label of the net in the top cell, all places with that name together. A net without one starts at its driver: the
  sources and drains of the cell that has the widest ones on this net, together. A net with ends of one kind only (a bias line that has
  nothing but gates on it) starts at the end from which the way to another one is longest.
* **Device ends.** The contacts of ideal devices, of transistors drawn in the open every gate and every edge of a source or drain
  along a gate, and of resistors (metal that a marker of the technology cuts in two nets) the edge along the body. A gate is one end as a whole: what is inside the
  transistor is its model's. Of many ends those are taken that lie farthest apart (``MOST``).
* A net with one end or none is measured to the far end of its metal, or from end to end.

``measure_many`` always says something: a number and between what, or why there is none.
"""
from __future__ import division

import numpy as np

from probecore import fill, memory, progress, solver
from probecore.errors import ProbeError
from probecore.rnet import ACCURACY, RNetwork, _terminal_breaks, resolve_terminal
from probecore.solver import pair_resistance, solve_parts, solve_ports
from probecore.spatial import GridIndex, components, unique_sorted

MOST = 24                       # device ends of one net that are looked at
EDGE = 0.01                     # um: as deep into a source or drain its end along the gate goes
TOL = 1e-6
WITHOUT_SCIPY = 120000          # cells of a net's mesh; the solver in numpy takes a second for this many, minutes for five times as many
CELL_BYTES = 1500.0             # memory it takes to solve, for every cell
ROOM = 64 * memory.MB           # that much is always there
NO_ROOM = 'needs more memory than this process may use (%d MB, RCPROBE_MEMORY_MB)'


class Ends(object):
    """The device ends of all nets of an index. ``of(comps)`` gives those of a net: ``[{'kind', 'at', 'cell', 'width', 'items'}]``; ``kind`` is ``gate``,
    ``diffusion``, ``resistor`` or ``device``, ``items`` what ``probecore.rnet`` wants of a terminal: ``(layer, box, 'box')``."""

    def __init__(self, ix):
        self.ix = ix
        self._transistors()
        self._resistors()
        self._devices()

    def _transistors(self):
        """Channel regions of transistors drawn in the open: which net's gate each is, and which nets' diffusions lie along it."""
        ix = self.ix
        ids = np.nonzero(ix.r_gate & ~ix.shape_ideal[ix.r_shape])[0]
        self.gate_box, self.gate_comp = np.zeros((0, 4)), np.zeros(0, dtype=np.int64)
        self.gate_layer, self.gate_shape = np.zeros((2, 0), dtype=np.int64)
        self.side_gate, self.side_comp, self.side_layer = np.zeros((3, 0), dtype=np.int64)
        if len(ids):
            # one channel may be several rectangles: pieces of one shape that touch
            a, b = GridIndex(ix.R[ids]).self_pairs(pad=TOL)
            same = ix.r_shape[ids[a]] == ix.r_shape[ids[b]]
            label = components(len(ids), a[same], b[same])
            order = np.argsort(label, kind='mergesort')
            first = np.nonzero(np.concatenate([[True], np.diff(label[order]) != 0]))[0]
            box = ix.R[ids[order]]
            self.gate_box = np.column_stack([f.reduceat(box[:, c], first) for f, c in ((np.minimum, 0), (np.minimum, 1), (np.maximum, 2), (np.maximum, 3))])
            one = ids[order[first]]
            self.gate_comp, self.gate_layer, self.gate_shape = ix.comp[one], ix.r_layer[one], ix.r_shape[one]
            found, grid = [], GridIndex(self.gate_box)
            for lid, layer in enumerate(ix.layers):
                rects = ix.layer_rects[lid] if layer.kind == 'diffusion' else []
                rects = rects[~ix.r_ideal[rects]] if len(rects) else rects
                if not len(rects):
                    continue
                q, g = grid.query_pairs(ix.R[rects], pad=TOL)
                r, c = ix.R[rects[q]], self.gate_box[g]
                deep = np.minimum(r[:, 2:], c[:, 2:]) - np.maximum(r[:, :2], c[:, :2])
                ok = (deep > -TOL).all(axis=1) & (deep > TOL).any(axis=1)
                found.append(unique_sorted((g[ok] * ix.n_comp + ix.comp[rects[q[ok]]]) * len(ix.layers) + lid))
            if found:
                code = np.concatenate(found)
                self.side_layer = code % len(ix.layers)
                self.side_gate, self.side_comp = np.divmod(code // len(ix.layers), ix.n_comp)
        self._gates_of = _by(self.gate_comp, ix.n_comp)
        self._sides_of = _by(self.side_comp, ix.n_comp)

    def _resistors(self):
        """Where metal ends at a marker that cuts it, when what goes on at the other side of the marker is another net: a slot is no resistor."""
        ix, raw = self.ix, self.ix.drawn
        rows = []
        for lid, cutters in ix.cut_by.items():
            by = raw.R[np.isin(raw.layer, [c for c in cutters if not ix.layers[c].is_conductor])]
            ids = ix.layer_rects[lid]
            ids = ids[~ix.r_ideal[ids]]
            if not len(by) or not len(ids):
                continue
            a, b = GridIndex(by).self_pairs(pad=TOL)
            body = components(len(by), a, b)
            q, i = GridIndex(ix.R[ids]).query_pairs(by, pad=TOL)
            low, high = np.maximum(ix.R[ids[i], :2], by[q, :2]), np.minimum(ix.R[ids[i], 2:], by[q, 2:])
            ok = (high - low > TOL).any(axis=1)                        # along an edge, not at a corner
            q, i, low, high = q[ok], i[ok], low[ok], high[ok]
            comp = ix.comp[ids[i]]
            pairs = np.unique(np.stack([body[q], comp], axis=1), axis=0)
            real = np.bincount(pairs[:, 0], minlength=len(by)) > 1
            rows += [(int(comp[k]), int(lid), int(body[q[k]]), int(ix.r_shape[ids[i[k]]]), np.minimum(low[k], high[k]), np.maximum(low[k], high[k])) for k in np.nonzero(real[body[q]])[0]]
        found = {}
        for comp, lid, body, shape, low, high in rows:
            found.setdefault((comp, lid, body), (shape, []))[1].append(np.concatenate([low - EDGE, high + EDGE]).tolist())
        self.bar = [(comp, lid, shape, boxes) for (comp, lid, _), (shape, boxes) in sorted(found.items())]
        self._bars_of = _by(np.array([b[0] for b in self.bar], dtype=np.int64), ix.n_comp)

    def _devices(self):
        """Metal of ideal device instances by net and instance."""
        ix = self.ix
        self.roots = list(ix.ideal_roots)
        number = dict((p, k) for k, p in enumerate(self.roots))
        paths, code = ix.layout.codes('path')
        memo = {}

        def root(path):
            if path not in memo:
                memo[path] = number[path] if path in number else root(path[:path.rfind('/')]) if '/' in path else -1
            return memo[path]
        of_path = np.array([root(p or '') for p in paths] or [-1], dtype=np.int64)
        ids = np.nonzero(ix.shape_ideal[ix.r_shape])[0] if self.roots else np.zeros(0, dtype=np.int64)
        own = of_path[code[ix.r_shape[ids]]] if len(ids) else ids
        ids, own = ids[own >= 0], own[own >= 0]
        key = ix.comp[ids] * max(len(self.roots), 1) + own
        order = np.argsort(key, kind='mergesort')
        self.dev_rects, key = ids[order], key[order]
        self.dev_first = np.nonzero(np.concatenate([[True], key[1:] != key[:-1]]))[0] if len(key) else np.zeros(0, dtype=np.int64)
        self.dev_end = np.append(self.dev_first[1:], len(key)).astype(np.int64)
        self.dev_comp, self.dev_root = np.divmod(key[self.dev_first], max(len(self.roots), 1)) if len(key) else (np.zeros(0, dtype=np.int64),) * 2
        self._devices_of = _by(self.dev_comp, ix.n_comp)

    def _cell(self, shape):
        path = self.ix.layout.shape_path[int(shape)] or ''
        top = self.ix.layout.cell
        return path[len(top) + 1:] if top and path.startswith(top + '/') else '' if path == top else path

    def of(self, comps):
        ix, out = self.ix, []
        comps = np.asarray(comps, dtype=np.int64)
        for k in _of(self._gates_of, comps).tolist():
            box = self.gate_box[k]
            out.append({'kind': 'gate', 'at': (0.5 * (box[0] + box[2]), 0.5 * (box[1] + box[3])), 'cell': self._cell(self.gate_shape[k]),
                        'width': float(max(box[2] - box[0], box[3] - box[1])), 'items': [(int(self.gate_layer[k]), box.tolist(), 'box')]})
        for k in _of(self._sides_of, comps).tolist():
            g = self.side_gate[k]
            box = self.gate_box[g]
            out.append({'kind': 'diffusion', 'at': (0.5 * (box[0] + box[2]), 0.5 * (box[1] + box[3])), 'cell': self._cell(self.gate_shape[g]),
                        'width': float(max(box[2] - box[0], box[3] - box[1])),
                        'items': [(int(self.side_layer[k]), (box + np.array([-EDGE, -EDGE, EDGE, EDGE])).tolist(), 'box')]})
        for k in _of(self._bars_of, comps).tolist():
            _, lid, shape, boxes = self.bar[k]
            box = np.array(boxes)
            at = (0.5 * float(box[:, 0].min() + box[:, 2].max()), 0.5 * float(box[:, 1].min() + box[:, 3].max()))
            out.append({'kind': 'resistor', 'at': at, 'cell': self._cell(shape), 'width': 0.0, 'items': [(lid, b, 'box') for b in boxes]})
        for k in _of(self._devices_of, comps).tolist():
            rects = self.dev_rects[self.dev_first[k]:self.dev_end[k]]
            metal = rects[np.array([ix.layers[int(l)].is_conductor for l in ix.r_layer[rects]], dtype=bool)]
            box = ix.R[metal if len(metal) else rects]
            low, high = box[:, :2].min(axis=0), box[:, 2:].max(axis=0)
            root = self.roots[int(self.dev_root[k])]
            top = ix.layout.cell
            out.append({'kind': 'device', 'at': (0.5 * float(low[0] + high[0]), 0.5 * float(low[1] + high[1])), 'device': root,
                        'cell': root[len(top) + 1:] if top and root.startswith(top + '/') else root, 'width': 0.0,
                        'items': [(l, b, 'box') for l, b in zip(ix.r_layer[metal].tolist(), ix.R[metal].tolist())], 'device_boxes': ix.R[rects]})
        return out


def _by(values, n):
    order = np.argsort(values, kind='mergesort')
    return order, np.searchsorted(values[order], np.arange(n + 1))


def _of(table, comps):
    order, start = table
    return np.concatenate([order[start[c]:start[c + 1]] for c in comps]) if len(comps) else np.zeros(0, dtype=np.int64)


def spread(points, count, start=None):
    """Numbers of ``count`` of the ``points`` that lie as far apart as possible, beginning far from ``start``."""
    at = np.asarray(points, dtype=float).reshape(-1, 2)
    if len(at) <= count:
        return list(range(len(at)))
    far = np.hypot(*(at - (np.asarray(start) if start is not None else at.mean(axis=0))).T)
    chosen = []
    for _ in range(count):
        k = int(np.argmax(far))
        chosen.append(k)
        far = np.minimum(far, np.hypot(*(at - at[k]).T))
    return chosen


def far_ends(ix, target, known):
    """The ends of a piece of metal: the two places farthest apart, or the one farthest from the first ``known`` place."""
    ids = target[np.array([layer.is_conductor for layer in ix.layers])[ix.r_layer[target]]]
    if not len(ids):
        return []
    r = ix.R[ids]
    # the short edges of every rectangle, a little inside: a wire of one rectangle has two ends as well
    w, h = r[:, 2] - r[:, 0], r[:, 3] - r[:, 1]
    cx, cy, inset = 0.5 * (r[:, 0] + r[:, 2]), 0.5 * (r[:, 1] + r[:, 3]), 0.25 * np.minimum(w, h)
    wide = w >= h
    at = np.concatenate([np.stack([np.where(wide, r[:, 0] + inset, cx), np.where(wide, cy, r[:, 1] + inset)], axis=1),
                         np.stack([np.where(wide, r[:, 2] - inset, cx), np.where(wide, cy, r[:, 3] - inset)], axis=1)])
    far = lambda p: int(np.argmax(np.hypot(*(at - np.asarray(p)).T)))
    found = [far(known[0])] if known else [far(at[far(at.mean(axis=0))])]
    if not known:
        found.append(far(at[found[0]]))
    names = ['far end'] if known else ['one end', 'other end']
    return [{'point': [float(at[k, 0]), float(at[k, 1])], 'layer': ix.layers[int(ix.r_layer[ids[k % len(ids)]])].name,
             'label': '%s (%s)' % (name, ix.layers[int(ix.r_layer[ids[k % len(ids)]])].name)} for name, k in zip(names, found)]


def metal_of(ix, comps):
    """What current can take in a net: its wiring, and the poly over the channels of transistors drawn in the open - from one of them to the next."""
    ids = ix.comp_rects(comps, include_ideal=True)
    return ids[~ix.r_ideal[ids] | ix.r_gate[ids] & ~ix.shape_ideal[ix.r_shape[ids]]]


def _named(ix, comps):
    """``(ports, labels)``: names in the top cell, and those of the cells below at the shallowest level; not what is inside devices. Each
    ``(name, (x, y), terminal)``."""
    from probecore.terminals import _root_finder
    inside, found = _root_finder(ix.ideal_roots), {}
    for c in comps:
        for pin in ix.pins_by_comp.get(int(c), []):
            path = pin.get('hierPath') or ''
            if inside(path) is None:
                b = pin['bbox']
                key = (ix.depth(path), pin['name'], path)
                found.setdefault(key, (pin['name'], (0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3])), {'pin': pin['name'], 'hierPath': path}))
    level = min((k[0] for k in found), default=None)
    at = [found[k] for k in sorted(found) if k[0] == level]
    return (at, []) if level == 0 else ([], at)


def choose(ix, ends, net, comps, most=MOST):
    """``(start, others, how many device ends there are)``: terminals (``{'label', 'kind', 'items', ...}`` or a specification for ``resolve_terminal``); ``start`` is
    ``None`` when any two of the others will do."""
    ports, labels = _named(ix, comps)
    every = ends.of(comps)

    def term(end):
        what = {'gate': 'gate', 'diffusion': 'source/drain', 'resistor': 'resistor', 'device': 'device'}[end['kind']]
        label = '%s %s' % (end['cell'], what) if end['kind'] != 'device' else end['cell']
        out = dict(end, label=('%s (%.2f, %.2f)' % ((label.strip(),) + end['at'])) if end['kind'] != 'device' else label)
        return out
    if ports:
        ports.sort(key=lambda p: (p[0] != net, p[0]))
        start, near, rest = ports[0], ports[0][1], every
        others = [p[2] for p in ports[1:1 + most // 4]]
    else:
        near, others, start, rest = None, [], None, every
        drains = [e for e in every if e['kind'] == 'diffusion']
        if drains and len(drains) < len(every):
            wide = {}
            for e in drains:
                wide[e['cell']] = wide.get(e['cell'], 0.0) + e['width']
            cell = min(wide, key=lambda c: (-round(wide[c], 6), c))
            mine = [e for e in drains if e['cell'] == cell]
            near = tuple(np.mean([e['at'] for e in mine], axis=0).tolist())
            start = (cell, near, {'kind': 'diffusion', 'items': [i for e in mine for i in e['items']], 'at': near, 'driver': True,
                                  'label': '%s source/drain%s' % (cell or ix.layout.cell, ' x%d' % len(mine) if len(mine) > 1 else '')})
            rest = [e for e in every if not (e['kind'] == 'diffusion' and e['cell'] == cell)]
        elif len(every) < 2:
            others = [p[2] for p in labels[:most // 4]]
    count = len(rest)
    others = others + [term(rest[k]) for k in spread([e['at'] for e in rest], most, near)]
    return start[2] if start is not None else None, others, count


class Plan(object):
    """What is going to be measured on one net: ``target`` metal, ``terms`` (terminals, the start first if there is one), ``notes`` so far; ``result`` when that is known
    without a mesh."""

    def __init__(self, ix, net, comps, ends, accuracy, most, pins=None):
        self.net, self.notes, self.of, self.terms, self.boxes, self.has_start = net, [], 0, [], [], False
        self.result = {'ohm': None, 'median': None, 'from': None, 'to': None, 'ends': 0, 'of': 0, 'note': None, 'estimate': False}
        self.comps = np.asarray(comps, dtype=np.int64)
        self.target = metal_of(ix, self.comps)
        self.most, self.ready = most, True
        if net == fill.NAME:
            return self._give_up('pieces of metal that nothing connects')
        if not len(self.target) or not any(ix.layers[int(l)].is_conductor for l in np.unique(ix.r_layer[self.target])):
            return self._give_up('no metal outside devices')
        if pins is not None:
            start, others = pins[0], list(pins[1:])
        else:
            start, others, self.of = choose(ix, ends, net, self.comps, most)
        if start is None and len(others) < 2 or start is not None and not others:
            known = [_at(ix, self.comps, t) for t in ([start] if start is not None else others)]
            tail = far_ends(ix, self.target, known)
            if not tail:
                return self._give_up('no metal to measure along')
            self.notes.append('no device end: to the far end of its metal' if start is not None else 'one end only: to the far end of its metal' if known else
                              'no label and no device end: from end to end of its metal')
            start, others = (start or others[0], tail) if known else (tail[0], tail[1:])
        spec = ACCURACY.get(accuracy, ACCURACY['coarse'])
        for k, one in enumerate(([start] if start is not None else []) + others):
            try:
                term = one if 'items' in one else resolve_terminal(ix, self.target, one)
                self.boxes.extend(_terminal_breaks(ix, self.target, term, spec) if len(term['items']) <= 64 else [])
            except ProbeError as error:
                if pins is not None:
                    return self._give_up('%s: %s' % (error.code, error.message))
                continue                                   # drawn beside the metal: the others will do
            is_start = k == 0 and start is not None
            self.has_start = self.has_start or is_start
            self.terms.append(dict(term, spec=_spec(ix, one) if 'items' in one else one, start=is_start))
        if start is not None and not self.has_start:
            self.notes.append('its label is on none of its metal: between device ends')
        self.ready = False

    def _give_up(self, note):
        self.result['note'] = note

    def pick(self, ports, piece):
        """Of the ``ports`` (with numbers of the pieces of metal they are on) those to measure between, the reference last; ``None`` when there are not two."""
        if not ports:
            self.result['note'] = '; '.join(['no end point on its metal'] + self.notes[:2])
            return None
        has_start = ports[0]['start']
        where = piece[0] if has_start else np.bincount(piece).argmax()
        if has_start and len(ports) > 1 and (piece == where).sum() < 2:
            self.notes.append('the start is on a piece of metal of its own: between the ends of another one')
            where = np.bincount(piece[1:]).argmax()
        apart = int((piece != where).sum())
        if apart:
            self.notes.append('%d of %d ends are on other pieces of metal, joined by name only' % (apart, len(ports)))
        ports = [p for p, w in zip(ports, piece) if w == where]
        if len(ports) < 2:
            self.result['note'] = '; '.join(['its ends are the same metal' if len(self.terms) > 1 and not apart else 'one end only'] + self.notes[:2])
            return None
        self.has_start = ports[0]['start']
        return ports[1:] + ports[:1] if self.has_start else ports

    def conclude(self, ports, Z, estimate):
        matrix, out = pair_resistance(Z), self.result
        first = len(ports) - 1 if self.has_start else int(np.unravel_index(np.argmax(np.round(matrix, 9)), matrix.shape)[0])
        rest = np.array([k for k in range(len(ports)) if k != first])
        values = matrix[first]
        best = int(rest[np.argmax(np.round(values[rest], 9))])
        out.update({'ohm': float(values[best]), 'median': float(np.median(values[rest])), 'from': ports[first]['label'], 'to': ports[best]['label'], 'ends': len(rest),
                    'of': self.of, 'estimate': bool(estimate)})
        if self.of > self.most:
            self.notes.append('%d of %d device ends, those that lie farthest apart' % (min(self.most, len(rest)), self.of))
        if estimate:
            self.notes.append('coarse mesh')
        out['note'] = '; '.join(self.notes) or None
        return first, values


class Measured(object):
    """One mesh of the metal of many plans, and what their terminals are on it."""

    def __init__(self, ix, plans, accuracy, cancelled=None, report=None):
        self.ix, self.plans = ix, plans
        plan_of = np.full(ix.n_comp + 1, -1, dtype=np.int64)
        for k, p in enumerate(plans):
            plan_of[p.comps] = k
        self.mesh = mesh = RNetwork(ix, np.concatenate([p.target for p in plans]), accuracy=accuracy, cancelled=cancelled, report=report, nets=plan_of,
                                    terminals_boxes=[tuple(b) + (k,) for k, p in enumerate(plans) for b in p.boxes])
        self.cell_plan = mesh.cell_nets()
        self.terms = [(k, t) for k, p in enumerate(plans) for t in p.terms]
        self.owner = np.array([k for k, _ in self.terms], dtype=np.int64)
        node, term = self._nodes(plan_of)
        # terminals that share metal are one: the first of them
        order = np.lexsort((term, node))
        node, term = node[order], term[order]
        same = np.nonzero(node[1:] == node[:-1])[0]
        lab = components(len(self.terms), term[same], term[same + 1])
        first = np.full(len(self.terms), len(self.terms), dtype=np.int64)
        np.minimum.at(first, lab, np.arange(len(self.terms)))
        self.head = first[lab]                                             # of every terminal: the one it is part of
        self.port = np.full(mesh.n_nodes, -1, dtype=np.int64)
        self.port[node] = self.head[term]
        self.there = np.zeros(len(self.terms), dtype=bool)
        self.there[self.head[term]] = True
        # what is connected, when every terminal is one place
        self.piece = components(mesh.n_nodes + len(self.terms), np.concatenate([mesh.ei, node]), np.concatenate([mesh.ej, mesh.n_nodes + self.head[term]]))[mesh.n_nodes:]

    def _nodes(self, plan_of):
        """``(node, terminal)`` pairs."""
        mesh, node, term, wanted = self.mesh, [], [], {}
        by_plan = np.argsort(self.cell_plan, kind='mergesort')
        start = np.searchsorted(self.cell_plan[by_plan], np.arange(len(self.plans) + 1))
        points = lambda k: by_plan[start[k]:start[k + 1]]
        devices = []
        for t, (k, spec) in enumerate(self.terms):
            for lid, box, mode in spec['items']:
                if mode == 'point':
                    cells = self._cut_line(points(k), lid, box[0], box[1])
                    node.append(cells)
                    term.append(np.full(len(cells), t, dtype=np.int64))
                else:
                    small = [1e-3 if box[2 + c] - box[c] < 1e-9 else 0.0 for c in (0, 1)]
                    wanted.setdefault(lid, []).append((t, box[0] - small[0], box[1] - small[1], box[2] + small[0], box[3] + small[1]))
            if 'device_boxes' in spec:
                devices.append((t, spec['device_boxes']))
        for lid, rows in wanted.items():
            cells = np.nonzero(mesh.clayer == lid)[0] if lid is not None else np.arange(mesh.n_cells)
            rows = np.array(rows, dtype=float)
            if len(cells):
                rect = np.stack([mesh.cx0[cells], mesh.cy0[cells], mesh.cx1[cells], mesh.cy1[cells]], axis=1)
                q, i = GridIndex(rect).query_pairs(rows[:, 1:])
                deep = np.minimum(rect[i, 2:], rows[q, 3:]) - np.maximum(rect[i, :2], rows[q, 1:3])
                ok = (deep > 1e-9).all(axis=1) & (self.cell_plan[cells[i]] == self.owner[rows[q, 0].astype(np.int64)])
                node.append(cells[i[ok]])
                term.append(rows[q[ok], 0].astype(np.int64))
        if devices:
            # cuts of the net that land on the device's own metal
            loose = [gi for gi, g in enumerate(mesh.groups) if mesh.group_node[gi] >= 0 and g.get('dangling')]
            if loose:
                cuts, group = np.concatenate([mesh.groups[gi]['cutBoxes'] for gi in loose]), np.repeat(loose, [len(mesh.groups[gi]['cutBoxes']) for gi in loose])
                of = plan_of[self.ix.comp[np.array([mesh.groups[gi]['rects'][0] for gi in loose], dtype=np.int64)]][np.searchsorted(loose, group)]
                box, t = np.concatenate([b for _, b in devices]), np.repeat([t for t, _ in devices], [len(b) for _, b in devices])
                q, i = GridIndex(cuts).query_pairs(box)
                deep = np.minimum(cuts[i, 2:], box[q, 2:]) - np.maximum(cuts[i, :2], box[q, :2])
                ok = (deep > 1e-9).all(axis=1) & (of[i] == self.owner[t[q]])
                node.append(mesh.group_node[group[i[ok]]])
                term.append(t[q[ok]])
        node = np.concatenate(node + [np.zeros(0, dtype=np.int64)]).astype(np.int64)
        term = np.concatenate(term + [np.zeros(0, dtype=np.int64)]).astype(np.int64)
        code = unique_sorted(node * max(len(self.terms), 1) + term)
        return code // max(len(self.terms), 1), code % max(len(self.terms), 1)

    def _cut_line(self, own, lid, x, y):
        """Cells of the net that are a cross-section through the point."""
        mesh = self.mesh
        cells = own[mesh.clayer[own] == lid] if lid is not None else own
        if not len(cells):
            return cells
        away = np.hypot(np.maximum(np.maximum(mesh.cx0[cells] - x, x - mesh.cx1[cells]), 0), np.maximum(np.maximum(mesh.cy0[cells] - y, y - mesh.cy1[cells]), 0))
        c = int(cells[int(np.argmax(away <= 1e-9))] if (away <= 1e-9).any() else cells[int(np.argmin(away))])
        ids, xs, ys, _ = mesh.rect_cells[(int(mesh.clayer[c]), int(mesh.crect[c]))]
        w, h = xs[-1] - xs[0], ys[-1] - ys[0]
        if max(w, h) / max(min(w, h), 1e-9) < 2.0:
            return np.array([c])
        j, i = np.argwhere(ids == c)[0]
        return ids[:, i].ravel() if w >= h else ids[j, :].ravel()

    def ports(self):
        """``[(plan, its ports in order, their numbers) ...]`` for the plans that can be measured."""
        out = []
        at = np.searchsorted(self.owner, np.arange(len(self.plans) + 1))
        cells = np.bincount(self.cell_plan[self.cell_plan >= 0], minlength=len(self.plans))
        for k, plan in enumerate(self.plans):
            if cells[k] > WITHOUT_SCIPY and not solver.fast():
                plan.result['note'] = 'too large to be solved without scipy: a mesh of %d cells, %d are possible' % (cells[k], WITHOUT_SCIPY)
                continue
            if cells[k] * CELL_BYTES > ROOM and memory.used() + cells[k] * CELL_BYTES > memory.limit():
                plan.result['note'] = NO_ROOM % round(memory.limit() / memory.MB)
                continue
            mine = [t for t in range(at[k], at[k + 1]) if self.head[t] == t and self.there[t]]
            also = {}
            for t in range(at[k], at[k + 1]):
                if self.head[t] != t:
                    also.setdefault(self.head[t], []).append(self.terms[t][1]['label'])
            ports = plan.pick([dict(self.terms[t][1], number=t, also=also.get(t, [])) for t in mine], self.piece[mine])
            if ports is not None:
                out.append((plan, ports, [p['number'] for p in ports]))
        return out


def measure_many(ix, nets, ends, accuracy='coarse', cancelled=None, report=None, most=MOST, pins=None):
    """``{net: result}`` for ``[(net, components)]``; the numbers do not depend on which nets are measured together. ``result``: ``ohm`` from its start to the device end
    with the highest resistance, ``median`` over the ends, ``from``, ``to``, ``ends`` looked at ``of`` those there are, ``estimate`` (a coarse mesh), ``note``. ``ohm`` is
    ``None`` only with a ``note`` that says why. ``pins``: ``{net: terminals}`` to measure between instead."""
    plans = [Plan(ix, net, comps, ends, accuracy, most, None if pins is None else pins[net]) for net, comps in nets]
    todo = [p for p in plans if not p.ready]
    if todo:
        m = Measured(ix, todo, accuracy, cancelled, report)
        chosen = m.ports()
        if chosen:
            number = np.full(len(m.terms), -1, dtype=np.int64)
            group, last, count = [], [], 0
            for g, (_, _, ids) in enumerate(chosen):
                number[ids] = count + np.arange(len(ids))
                group.extend([g] * len(ids))
                count += len(ids)
                last.append(count - 1)
            port = np.where(m.port >= 0, number[m.port], -1)
            Z = solve_parts(m.mesh.n_nodes, m.mesh.ei, m.mesh.ej, m.mesh.eg, port, group, last, cancelled)
            for g, (plan, ports, _) in enumerate(chosen):
                plan.conclude(ports, Z[g], m.mesh.accuracy == 'quick')
    return dict((p.net, p.result) for p in plans)


def measure(ix, net, comps, ends, accuracy='coarse', cancelled=None, report=None, solving=None, most=MOST):
    """``(result, mesh, solution, ports, start, values)`` of one net, the last five ``None`` when there is no value: what a picture of the way needs."""
    plan = Plan(ix, net, comps, ends, accuracy, most)
    if plan.ready:
        return plan.result, None, None, None, None, None
    m = Measured(ix, [plan], accuracy, cancelled, report)
    chosen = m.ports()
    if not chosen:
        return plan.result, None, None, None, None, None
    _, ports, ids = chosen[0]
    progress.stage('solve', '%s unknowns' % format(m.mesh.n_nodes, ','))
    sol = solve_ports(m.mesh.n_nodes, m.mesh.ei, m.mesh.ej, m.mesh.eg, [np.nonzero(m.port == t)[0] for t in ids], cancelled=cancelled, report=solving)
    start, values = plan.conclude(ports, sol['Z'], m.mesh.accuracy == 'quick')
    return plan.result, m.mesh, sol, ports, start, values


def _at(ix, comps, term):
    if 'at' in term:
        return term['at']
    return next(((0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3])) for c in comps for p in ix.pins_by_comp.get(int(c), [])
                 if p['name'] == term.get('pin') for b in [p['bbox']]), (0.0, 0.0))


def _spec(ix, end):
    """The same end as a terminal of ``/r``."""
    if 'device' in end:
        return {'device': end['device']}
    lid, box, _ = end['items'][0]
    return {'box': [box[0] - EDGE, box[1] - EDGE, box[2] + EDGE, box[3] + EDGE] if end['kind'] == 'gate' else box, 'layer': ix.layers[lid].name}
