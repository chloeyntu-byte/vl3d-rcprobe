"""Experimental: the extracted parasitics as a netlist (DSPF, which is also a SPICE subcircuit of R and C).

Every net becomes a small RC network between the places where something is connected to it: its top-level pins and the
devices that touch it. The resistor mesh of the net is reduced exactly to those terminals. A capacitance record sits where
its field ends; it is shared among the terminals of the net in proportion to the voltage each of them has at that place (so
total, DC resistance and first moments - Elmore delays - are those of the full network). docs/PEX_MODEL.md has the model
and what is missing for a simulation of a whole circuit.
"""
from __future__ import division

import numpy as np

from probecore.errors import ProbeError
from probecore.rnet import RNetwork, _terminal_breaks, _terminal_nodes, resolve_terminal, ACCURACY
from probecore.solver import solve_ports
from probecore.spatial import GridIndex, components
from probecore.terminals import net_devices
from . import __version__, cap as capmod

MAX_TERMINALS = 60              # devices of a net; of more every n-th stands for its neighbours


class Reduced(object):
    """One net reduced to its terminals: ``names``, ``at``, conductances ``G`` between them, ``share(layer, x, y)``."""

    def __init__(self, rc, net, accuracy, limit, cancelled):
        ix = rc.ix
        self.net = net
        self.nodes, self.pins, self.at, self.G = [], [], [], np.zeros((0, 0))
        self._parts = []
        self.dropped = 0
        comps = ix.net_comps[net]
        target = ix.comp_rects(comps)
        specs = self._terminals(rc, net, limit)
        found = []
        for spec, pin in specs:
            try:
                found.append((resolve_terminal(ix, target, spec), spec, pin))
            except ProbeError:
                continue                                                   # drawn beside the metal
        for comp in comps:
            ids = ix.comp_rects([comp])
            if len(ids):
                self._piece(ix, ids, found, accuracy, cancelled)
        if not self.nodes:                                                  # nothing is connected: one node for its capacitance
            r = ix.R[target[0]]
            self._add('1', None, (0.5 * (r[0] + r[2]), 0.5 * (r[1] + r[3])))
            self.G = np.zeros((1, 1))

    def _terminals(self, rc, net, limit):
        ports, seen = [], set()
        for pin in rc.pins(net):
            if rc.ix.depth(pin.get('hierPath')) == 0 and pin['name'] not in seen:
                seen.add(pin['name'])
                ports.append(({'pin': pin['name']}, pin['name']))
        devices = net_devices(rc.session, net)
        self.dropped = max(0, len(devices) - limit)
        if self.dropped:
            devices = [devices[int(i)] for i in np.linspace(0, len(devices) - 1, limit)]
        return ports + [({'device': d['path']}, d['path']) for d in devices]

    def _add(self, name, pin, at):
        self.nodes.append(name)
        self.pins.append(pin)
        self.at.append(at)

    def _piece(self, ix, ids, found, accuracy, cancelled):
        """Mesh of one piece of metal, reduced to the terminals on it."""
        spec = ACCURACY.get(accuracy, ACCURACY['coarse'])
        boxes = [b for term, _, _ in found for b in _terminal_breaks(ix, ids, term, spec)]
        mesh = RNetwork(ix, ids, accuracy=accuracy, terminals_boxes=boxes, cancelled=cancelled)
        ends = []
        for term, spec_, pin in found:
            nodes = np.unique(np.asarray(_terminal_nodes(mesh, term), dtype=np.int64))
            taken = np.concatenate([e[0] for e in ends]) if ends else nodes[:0]
            nodes = np.setdiff1d(nodes, taken)
            if len(nodes):
                ends.append((nodes, spec_, pin))
        if ends:
            piece = components(mesh.n_nodes, mesh.ei, mesh.ej)
            ends = [e for e in ends if piece[e[0][0]] == piece[ends[0][0][0]]]
        first = len(self.nodes)
        for nodes, spec_, pin in ends:
            at = (float(np.mean(0.5 * (mesh.cx0[nodes] + mesh.cx1[nodes]))), float(np.mean(0.5 * (mesh.cy0[nodes] + mesh.cy1[nodes]))))
            self._add(str(len(self.nodes) + 1), ('pin' if 'pin' in spec_ else 'device', pin), at)
        n = len(ends)
        if n > 1:
            sol = solve_ports(mesh.n_nodes, mesh.ei, mesh.ej, mesh.eg, [e[0] for e in ends], cancelled=cancelled)
            Y = np.linalg.inv(sol['Z'])
            weight = np.nan_to_num(sol['potentials'].dot(Y))                 # voltage of every cell per volt on a terminal
            weight = np.column_stack([weight, 1.0 - weight.sum(axis=1)])
            full = np.zeros((n, n))
            full[:-1, :-1] = Y
            full[:-1, -1] = full[-1, :-1] = -Y.sum(axis=0)
        else:
            if not n:
                r = ix.R[ids[0]]
                self._add(str(first + 1), None, (0.5 * (r[0] + r[2]), 0.5 * (r[1] + r[3])))
                n = 1
            weight, full = np.ones((mesh.n_nodes, 1)), np.zeros((1, 1))
        G = np.zeros((first + n, first + n))
        G[:first, :first] = self.G
        G[first:, first:] = -full
        np.fill_diagonal(G, 0.0)
        self.G = np.maximum(G, 0.0)
        self._parts.append((set(np.unique(ix.comp[ids]).tolist()), mesh, first, np.clip(weight, 0.0, 1.0)))

    def shares(self, comp, lid, x, y):
        """Rows of weights over the net's nodes for places on its metal."""
        out = np.zeros((len(x), len(self.nodes)))
        rest = np.ones(len(x), dtype=bool)
        for comps, mesh, first, weight in self._parts:
            mine = np.isin(comp, list(comps))
            for l in np.unique(lid[mine]):
                cells = np.nonzero(mesh.clayer == l)[0]
                k = np.nonzero(mine & (lid == l))[0]
                if not len(cells):
                    continue
                box = np.stack([mesh.cx0[cells], mesh.cy0[cells], mesh.cx1[cells], mesh.cy1[cells]], axis=1)
                q, i = GridIndex(box).query_pairs(np.stack([x[k], y[k], x[k], y[k]], axis=1), pad=2e-3)
                q, one = np.unique(q, return_index=True)
                out[k[q], first:first + weight.shape[1]] = weight[cells[i[one]]]
                rest[k[q]] = False
        if rest.any():                                                      # a pin of a cut or a sliver: to all alike
            out[rest] = 1.0 / len(self.nodes)
        return out / np.maximum(out.sum(axis=1), 1e-30)[:, None]


def dspf(rc, nets=None, accuracy='coarse', ground=None, least_ff=1e-4, limit=MAX_TERMINALS, cancelled=None):
    """DSPF text of the layout's nets (``nets``: only these, couplings to others then go to ground). ``ground``: the ground
    net; its own network is left out and every capacitance to it, to the substrate and to devices ends on it."""
    from .table import NetClassifier
    ix = rc.ix
    kind = NetClassifier()
    named = [n for n in ix.net_comps if capmod.has_wiring(ix, ix.net_comps[n])]
    if ground is None:
        grounds = [n for n in named if kind(n) == 'ground']
        ground = max(grounds, key=lambda n: len(ix.comp_rects(ix.net_comps[n]))) if grounds else '0'
    chosen = [n for n in named if n != ground and (nets is None or n in nets)]
    m = capmod.model(ix, accuracy)
    m.ensure(m.everything() if nets is None else m.around([c for n in chosen for c in ix.net_comps[n]]), cancelled)
    rec, ca, cb = m.records()
    number = dict((n, k) for k, n in enumerate(chosen))
    of = np.array([number.get(ix.comp_name[c], -1) for c in range(ix.n_comp)] + [-1], dtype=np.int64)
    na, nb = of[ca], of[cb]
    reduced = [Reduced(rc, n, accuracy, limit, cancelled) for n in chosen]
    start = np.concatenate([[0], np.cumsum([len(r.nodes) for r in reduced])]).astype(np.int64)
    ground_c = np.zeros(start[-1])
    pairs = {}
    order = np.lexsort((nb, na))
    a, b = na[order], nb[order]
    cut = np.nonzero(np.concatenate([[True], (a[1:] != a[:-1]) | (b[1:] != b[:-1])]))[0]
    side = lambda k, end: reduced[(na if end == 'a' else nb)[k[0]]].shares(
        (ca if end == 'a' else cb)[k], getattr(rec, end + '_lid')[k], getattr(rec, end + 'x')[k], getattr(rec, end + 'y')[k])
    for p, q in zip(cut, np.append(cut[1:], len(order))):
        k = order[p:q]
        i, j = na[k[0]], nb[k[0]]
        if i < 0 and j < 0 or i == j:
            continue
        c = rec.c[k] * 1e15
        if i < 0 or j < 0:
            net = max(i, j)
            ground_c[start[net]:start[net + 1]] += side(k, 'a' if j < 0 else 'b').T.dot(c)
        else:
            C = side(k, 'a').T.dot(c[:, None] * side(k, 'b'))
            C, key = (C, (i, j)) if i < j else (C.T, (j, i))
            pairs[key] = pairs.get(key, 0.0) + C
    return _write(rc, chosen, reduced, start, ground_c, pairs, ground, least_ff)


def _keep(C, least):
    """Drop what is too small to matter without losing its sum."""
    out = np.where(C >= least, C, 0.0)
    if out.sum() <= 0:
        out = np.zeros_like(C)
        out[np.unravel_index(int(np.argmax(C)), C.shape)] = 1.0
    return out * max(float(C.sum()), 0.0) / out.sum()


def _write(rc, chosen, reduced, start, ground_c, pairs, ground, least):
    clean = lambda name: ''.join(ch if ch.isalnum() or ch in '_<>[]#/.' else '_' for ch in str(name))
    node = lambda k, i: '%s:%s' % (clean(chosen[k]), reduced[k].nodes[i])
    total = np.zeros(len(chosen))
    lines_c = [[] for _ in chosen]
    count = 0
    for k in range(len(chosen)):
        for i, c in enumerate(_keep(ground_c[start[k]:start[k + 1]], least)):
            if c > 0:
                count += 1
                lines_c[k].append('Cg%d %s %s %.6gf' % (count, node(k, i), clean(ground), c))
                total[k] += c
    for (i, j), C in sorted(pairs.items()):
        C = _keep(C, least)
        for p, q in zip(*np.nonzero(C)):
            count += 1
            lines_c[i].append('Cc%d %s %s %.6gf' % (count, node(i, p), node(j, q), C[p, q]))
        total[i] += C.sum()
        total[j] += C.sum()
    ports = [clean(pin[1]) for r in reduced for pin in r.pins if pin and pin[0] == 'pin']
    cell = clean(rc.layout.cell or 'TOP')
    out = ['*|DSPF 1.5', '*|DESIGN "%s"' % cell, '*|PROGRAM "rcprobe"', '*|VERSION "%s"' % __version__, '*|DIVIDER /', '*|DELIMITER :',
           '* experimental: engineering estimate, not sign-off extraction; device terminals are named instance:net', '.SUBCKT %s' % cell]
    out.extend('+ %s' % p for p in ports + [clean(ground)])
    out.append('*|GROUND_NET %s' % clean(ground))
    count = 0
    for k, r in enumerate(reduced):
        out.append('*|NET %s %.6g' % (clean(chosen[k]), total[k] * 1e-15))
        if r.dropped:
            out.append('* %d of its device terminals are not represented' % r.dropped)
        ties = []
        for i, pin in enumerate(r.pins):
            x, y = r.at[i]
            if pin is None:
                out.append('*|S (%s %.4f %.4f)' % (node(k, i), x, y))
            elif pin[0] == 'pin':
                out.append('*|P (%s B 0 %.4f %.4f)' % (clean(pin[1]), x, y))
                out.append('*|S (%s %.4f %.4f)' % (node(k, i), x, y))
                ties.append((clean(pin[1]), node(k, i)))
            else:
                out.append('*|I (%s %s %s B 0 %.4f %.4f)' % (node(k, i), clean(pin[1]), clean(chosen[k]), x, y))
        for a, b in ties:
            count += 1
            out.append('R%d %s %s 1e-3' % (count, a, b))
        strongest = r.G.max() if r.G.size else 0.0
        for p, q in zip(*np.nonzero(np.triu(r.G) > 1e-6 * strongest)):
            count += 1
            out.append('R%d %s %s %.6g' % (count, node(k, p), node(k, q), 1.0 / r.G[p, q]))
        out.extend(lines_c[k])
    return '\n'.join(out + ['.ENDS', '']) 
