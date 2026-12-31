"""RCprobe's queries on a layout session: resistance, capacitance, summary, tables, neighbours."""
from __future__ import division

import threading
import time

import numpy as np

from probecore import geom
from probecore.errors import ProbeError
from probecore.jsonutil import plain
from probecore.rnet import APPROXIMATIONS
from probecore.session import Feature, content_key
from . import cap as capmod
from .ends import Ends
from .resistance import resistance

R_APPROX = APPROXIMATIONS
C_APPROX = [
    '2.5-D rule model: parallel plates to the vertically nearest conductor, and the cross-section at every edge (own width, '
    'neighbour, what is visible above and below) put together from 2-D field solutions of this layer stack',
    'dielectrics: horizontal layers with the permittivities of the technology; conformal shapes are ignored',
    'via/contact cut capacitance and 3-D corner effects are ignored',
    'substrate is an ideal ground plane at its top surface; device-internal capacitance is not included',
    'conductors in the silicon (diffusion) have no capacitance to the bulk or to each other through it: junctions and channels '
    'belong to the device model',
]


class RcQueries(Feature):
    """One per session (``session.feature('rcprobe', RcQueries)``); holds the table state."""

    def __init__(self, session):
        Feature.__init__(self, session)
        self.ix = session.net_ix       # nets as the circuit has them: a coil does not join its two ends
        self._tables, self._ends = {}, None
        self._earlier = ({}, None)     # tables of the session this one was derived from, and the change
        self._table_lock = threading.Lock()

    def adopt(self, earlier, change):
        self._earlier = (dict(earlier._tables), change)
        for table in earlier._tables.values():
            if table.refining is not None:
                table.refining.cancel()                 # nobody looks at that version any more
        if change.same_tech:
            capmod.adopt(self.ix, earlier.ix)

    def close(self):
        self._earlier = ({}, None)
        for table in list(self._tables.values()):
            table.stop()

    def ends(self):
        """The device ends of every net (``rcprobe.ends``)."""
        with self._table_lock:
            if self._ends is None or self._ends.ix is not self.ix:
                self._ends = Ends(self.ix)
            return self._ends

    def with_electrical(self, doc):
        """These queries with edited electrical values (``Session.with_electrical``); ``self`` when nothing changes."""
        view = self.session.with_electrical(doc)
        return self if view is self.session else view.feature('rcprobe', RcQueries)

    # ------------------------------------------------------------ queries
    def resistance(self, net=None, indices=None, terminals=None, accuracy='coarse', freq_hz=None,
                   top_n=8, maps=True, cancelled=None):
        t0 = time.time()
        terminals = list(terminals or [])
        if len(terminals) < 2 and net is not None and indices is None:
            pins = sorted(set(p['name'] for p in self.pins(net)))
            terminals = terminals + [{'pin': p} for p in pins if {'pin': p} not in terminals]
        if len(terminals) < 2:
            raise ProbeError('RCP-E2004', 'need at least two terminals (pins, shapes, points or boxes)')
        key = content_key(['R', net, sorted(indices) if indices else None, terminals, accuracy, freq_hz, top_n, maps])

        def run():
            tgt, sel = self.target(net, indices)
            body = resistance(self.ix, tgt, terminals, accuracy=accuracy, freq_hz=freq_hz,
                              top_n=top_n, cancelled=cancelled, want_maps=maps)
            return self.envelope('resistance', sel, body, R_APPROX, t0)
        return self.cached(key, run)

    def capacitance(self, net=None, indices=None, to=None, accuracy='coarse', substrate_net=None,
                    top_n=8, maps=True, cancelled=None):
        t0 = time.time()
        key = content_key(['C', net, sorted(indices) if indices else None, to, accuracy, substrate_net, top_n, maps])

        def run():
            tgt, sel = self.target(net, indices)
            body = capmod.capacitance(self.ix, tgt, to=to, accuracy=accuracy, top_n=top_n,
                                      substrate_net=substrate_net, cancelled=cancelled, want_maps=maps)
            return self.envelope('capacitance', sel, body, C_APPROX, t0)
        return self.cached(key, run) if accuracy != 'quick' else run()          # it may get better by itself

    def summary(self, net=None, indices=None, accuracy='coarse', cancelled=None):
        t0 = time.time()
        tgt, sel = self.target(net, indices)
        ix = self.ix
        per_layer = []
        for lid in sorted(set(int(l) for l in ix.r_layer[tgt])):
            ids = tgt[ix.r_layer[tgt] == lid]
            layer = ix.layers[lid]
            row = {'layer': layer.name, 'kind': layer.kind, 'rects': int(len(ids))}
            if layer.is_conductor:
                u = geom.union(ix.R[ids])
                row['areaUm2'] = geom.area(u)
            else:
                row['cuts'] = int(len(ids))
            per_layer.append(row)
        pins = self.pins(net) if net is not None and indices is None else []
        cres = self.capacitance(net=net, indices=indices, accuracy=accuracy, maps=False, cancelled=cancelled)
        body = {'layers': per_layer, 'pins': pins, 'C_total': cres['C_total'], 'byNet': cres['byNet'][:8],
                'byMechanism': cres['byMechanism']}
        names = sorted(set(p['name'] for p in pins))
        if len(names) >= 2:
            try:
                rres = self.resistance(net=net, terminals=[{'pin': n} for n in names[:6]], accuracy=accuracy,
                                       maps=False, cancelled=cancelled)
                body['R'] = {'terminals': [t['label'] for t in rres['terminals']], 'R_first_last': rres['R'],
                             'matrix': rres.get('matrix')}
            except ProbeError as error:
                body['R'] = {'error': error.to_dict()}
        return self.envelope('summary', sel, body, [], t0)

    def net_of(self, indices):
        """Names of the nets the shapes belong to, the one with most of them first. A viewer knows a piece of metal by the
        name drawn on it inside some cell; here it has the name of the net it is connected to."""
        ix = self.ix
        rects = np.nonzero(np.isin(ix.r_shape, np.asarray(sorted(set(int(i) for i in indices or [])), dtype=np.int64)))[0]
        comps, counts = np.unique(ix.comp[rects], return_counts=True)
        names = {}
        for c, n in zip(comps, counts):
            names[ix.comp_name[int(c)]] = names.get(ix.comp_name[int(c)], 0) + int(n)
        nets = [{'net': name, 'rects': n, 'wiring': capmod.has_wiring(ix, ix.net_comps[name])} for name, n in names.items()]
        nets.sort(key=lambda r: (not r['wiring'], -r['rects'], r['net']))
        return {'kind': 'net-of', 'nets': nets}

    # ------------------------------------------------------------ tables, neighbours
    def table_state(self, options=None):
        from .table import ParasiticTable
        key = content_key(options or {})
        with self._table_lock:
            if key not in self._tables:
                table = ParasiticTable(self, options)
                before, change = self._earlier
                if key in before:
                    table.adopt(before.pop(key), change)
                self._tables[key] = table
            return self._tables[key]

    def table(self, kind='nets', page=0, page_size=100, sort=None, filt=None, options=None, wait=False,
              group_by=None, extra=None, locate=None, resume=False, after=None):
        """Parasitics table (``rcprobe.table.v1``); electrical columns fill in from a background job.

        ``group_by`` re-orders rows by group and adds ``groupList``; ``extra`` names optional columns
        (``rToFarthestTerminalOhm``) whose background pass starts on request. A cancelled job stays cancelled
        until a call says ``resume``. ``wait``: return with every row (``'draft'``: rough ones will do, see ``rcprobe/table.py``).
        ``after``: only the rows completed since the reply whose ``next`` this is."""
        state, final = self.table_state(options), bool(wait) and wait != 'draft'
        res = state.query(kind, page, page_size, sort, filt, group_by, extra, locate, resume=bool(resume or wait), after=after, final=final)
        if wait and state.job is not None:
            state.wait(final)
            state.failed()
            if extra and state.rfar_job is not None:
                state.rfar_job.wait()
            res = state.query(kind, page, page_size, sort, filt, group_by, extra, locate, after=after)
        res['sessionId'] = self.id
        return plain(res)

    def export(self, kind='nets', fmt='csv', options=None, wait=True, filt=None, names=None):
        state = self.table_state(options)
        state.start(final=wait)
        if wait:
            state.wait()
            state.failed()
        return state.export(kind, fmt, filt, names)

    def netlist(self, nets=None, accuracy='coarse', ground=None, cancelled=None):
        """Experimental: the parasitics of all nets (or ``nets``) as DSPF text; see ``rcprobe/netlist.py``."""
        from .netlist import dspf
        return dspf(self, nets, accuracy=accuracy, ground=ground, cancelled=cancelled)

    def farthest_r(self, net, accuracy='coarse'):
        from .terminals import farthest_r
        return plain(farthest_r(self, net, accuracy=accuracy))

    def neighbours(self, net=None, indices=None, top=8, accuracy='coarse', cancelled=None):
        t0 = time.time()
        key = content_key(['N', net, sorted(indices) if indices else None, top, accuracy])

        def run():
            from .neighbours import neighbours as nb
            tgt, sel = self.target(net, indices)
            body = nb(self.ix, tgt, top=top, accuracy=accuracy, cancelled=cancelled)
            return self.envelope('neighbours', sel, body, C_APPROX, t0)
        return self.cached(key, run) if accuracy != 'quick' else run()
