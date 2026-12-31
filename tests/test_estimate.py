"""The quick tier (rcprobe/estimate.py): exact for ordinary nets, a stable estimate for large ones, no waiting for edge tables."""
import copy
import os
import random
import shutil
import tempfile
import threading

import numpy as np

from probecore import rnet
from probecore.errors import ProbeError
from probecore.spatial import Coverage, close_pairs
from rcprobe import api, cap, estimate, table
from rcprobe.quick import QuickQueries
from tests import synth
from tests import edited as edits


class settings(object):
    """``with settings(module, NAME=value)``"""

    def __init__(self, module, **values):
        self.module, self.values = module, values

    def __enter__(self):
        self.before = dict((k, getattr(self.module, k)) for k in self.values)
        for k, v in self.values.items():
            setattr(self.module, k, v)

    def __exit__(self, *error):
        for k, v in self.before.items():
            setattr(self.module, k, v)


def _comb(extra=()):
    """A supply S of 40 straps under 12 crossing wires; N0 is much wider than the others."""
    rnd = random.Random(2)
    shapes = [synth.box('M1', 0, 5 * k, 200, 5 * k + 2, 'S') for k in range(40)] + [synth.box('M1', -2, 0, 0, 200, 'S')]
    shapes += [synth.box('M2', 5 + 16 * k, 0, 5 + 16 * k + (8 if k == 0 else rnd.choice([0.5, 1.0])), 200, 'N%d' % k) for k in range(12)]
    return synth.layout(shapes + list(extra))


def _quick(layout, session=None):
    s = session or api.open_layout(layout, tech=synth.tech())
    return s.feature('rcprobe.quick', QuickQueries)


def test_a_large_net_is_estimated_from_a_part_of_it():
    want = api.open_layout(_comb(), tech=synth.tech()).capacitance('S')
    with settings(estimate, EXACT=0, SAMPLES=800, TILES=600):
        got = _quick(_comb()).quick('S', parts=('c',))
        how = got['c']['sampling']
        assert got['estimate'] and got['tier'] == 'quick' and how['evaluated'] < 0.5 * how['samples']
        assert abs(got['c']['cTotalFF'] / want['C_total'] - 1) < 0.08
        assert got['c']['couplings'][0]['net'] == 'N0'
        s = api.open_layout(_comb(), tech=synth.tech())
        assert _quick(None, s).quick('S', parts=('c',))['estimate'] and _quick(None, s).quick('S', parts=('c',))['c']['cached']
        table._MEMORY.clear()                                   # not from what another test has worked out
        s.table('nets', wait=True)
        after = _quick(None, s).quick('S', parts=('c',))
        assert not after['estimate'] and abs(after['c']['cTotalFF'] / want['C_total'] - 1) < 1e-9, 'the extraction has it'
        full = _quick(_comb()).quick('S', parts=('c',), tier='full')
        assert not full['estimate'] and abs(full['c']['cTotalFF'] / want['C_total'] - 1) < 1e-9
    small = _quick(_comb()).quick('N3', parts=('c',))
    assert not small['estimate'] and small['c']['sampling']['evaluated'] == small['c']['sampling']['samples'] > 0


def test_an_edit_elsewhere_does_not_show_in_an_estimate():
    with settings(estimate, EXACT=0, SAMPLES=400, TILES=200):
        far = synth.box('M2', 400, 0, 401, 50, 'FAR')
        a, b = (_quick(_comb(extra)).quick('S', parts=('c',))['c'] for extra in ((), [far]))
        assert a['cTotalFF'] == b['cTotalFF'] and a['couplings'] == b['couplings']


def test_unknown_tables_are_drafts_until_they_are_solved():
    tmp = tempfile.mkdtemp(prefix='rcprobe-drafts-')
    had = os.environ.get('RCPROBE_CACHE_DIR')
    os.environ['RCPROBE_CACHE_DIR'] = tmp                                          # another file: nothing is known here
    try:
        with settings(estimate, SOLVED=0):
            s = api.open_layout(_comb(), tech=synth.tech())
            field = cap.model(s.net_ix).outlines.field
            pay, field.pay = field.pay, lambda busy=None: None
            rough = _quick(None, s).quick('N3', parts=('c',))
            assert rough['estimate'] and rough['c']['sampling']['drafts'] > 0 and not field.known
            field.pay = pay
            m = cap.model(s.net_ix)
            owed, solve = field.unsolved(), field._solve_missing
            # a solver that breaks: whoever waits is told, and the next one starts over
            field._solve_missing = lambda *args: 1 / 0
            estimate.settle(m).join()
            told = estimate.telling(m)
            assert told.wait(20) == 'error' and 'ZeroDivisionError' in told.error['message'] and not field.solving()
            field._solve_missing = solve
            _quick(None, s).quick('N3', parts=('c',))
            estimate.settle(m)
            told = estimate.telling(m)
            assert told.wait() == 'done' and told.to_dict()['done'] == told.to_dict()['total'] >= owed - field.handed > 0 and not field.unsolved()
            again = _quick(None, s).quick('N3', parts=('c',))
            assert not again['estimate'] and not again['c']['cached'], 'a rough answer is not kept'
            want = api.open_layout(_comb(), tech=synth.tech()).capacitance('N3')['C_total']
            assert abs(again['c']['cTotalFF'] / want - 1) < 1e-9 and abs(rough['c']['cTotalFF'] / want - 1) < 0.08
            assert _quick(None, s).quick('N3', parts=('c',))['c']['cached']
            assert os.listdir(tmp), 'kept for the next start'
    finally:
        os.environ.pop('RCPROBE_CACHE_DIR')
        if had is not None:
            os.environ['RCPROBE_CACHE_DIR'] = had
        shutil.rmtree(tmp, ignore_errors=True)


def test_a_new_technology_is_surveyed_in_the_background():
    tmp = tempfile.mkdtemp(prefix='rcprobe-survey-')
    had = os.environ.get('RCPROBE_CACHE_DIR')
    os.environ['RCPROBE_CACHE_DIR'] = tmp
    try:
        s = api.open_layout(_comb(), tech=synth.tech())
        _quick(None, s).prepare().join()
        field = cap.model(s.net_ix).outlines.field
        paying = field.paying
        if paying is not None:
            paying.join()
        assert field.known and not field.owed
        got = _quick(None, s).quick('N5', parts=('c',))
        assert not got['estimate']
    finally:
        os.environ.pop('RCPROBE_CACHE_DIR')
        if had is not None:
            os.environ['RCPROBE_CACHE_DIR'] = had
        shutil.rmtree(tmp, ignore_errors=True)


def test_a_coarse_mesh_for_large_nets():
    shapes = [synth.box('M1', 0, 4 * k, 60, 4 * k + 1, 'S') for k in range(8)] + [synth.box('M2', x, 0, x + 1.5, 29, 'S') for x in (0, 30, 58)]
    shapes += [synth.box('V1', x + 0.3, 4 * k + 0.3, x + 0.7, 4 * k + 0.7, 'S') for x in (0, 30, 58) for k in range(8)]
    lay = synth.layout(shapes, [synth.pin('S', 'M1', 0, 0, 0.5, 1), synth.pin('T', 'M1', 59.5, 28, 60, 29)])
    lay['pins'][1]['net'] = 'S'
    want = _quick(lay).quick('S', parts=('r',))
    with settings(rnet, LARGE=0):
        got = _quick(lay).quick('S', parts=('r',))
    assert got['estimate'] and not want['estimate']
    assert abs(got['r']['ohm'] / want['r']['ohm'] - 1) < 0.05 and got['r']['ohm'] != want['r']['ohm']


def test_unchanged_layers_are_taken_over_after_an_edit():
    rnd = random.Random(11)
    kept = 0
    for mode in ('ground', 'nets'):
        for _ in range(12):
            lay = edits._layout(rnd, 60)
            options = {'idealCells': ['dev'], 'deviceCoupling': mode}
            s = api.open_layout(copy.deepcopy(lay), tech=edits._tech(), options=options)
            _quick(None, s)
            cap.model(s.net_ix)
            now = s.reindex(edits._edit(rnd, lay, ('new', 'drop', 'replace')))
            if now.change is None:
                continue
            _quick(None, now)
            got = cap.model(now.net_ix).outlines
            want = cap.Evaluated(now.net_ix, 'coarse').outlines
            assert got.lids == want.lids
            for lid in got.lids:
                a, b = got.sheets[lid], want.sheets[lid]
                rows = lambda v: sorted(map(tuple, np.column_stack([v.rects, v.ideal, v.earth, v.comp, v.net]).tolist()))
                assert rows(a) == rows(b) and a.n_wires == b.n_wires, lid
                assert np.array_equal(a.comp, now.net_ix.comp[a.src])
                kept += got.wires[lid] is cap.model(s.net_ix).outlines.wires.get(lid)
                places = lambda v: sorted(map(tuple, np.column_stack([v.edges[lid][:, :6], v.sheets[lid].rects[v.edges[lid][:, 6].astype(int)]]).tolist()))
                assert places(got) == places(want), lid
    assert kept > 20


def test_which_boxes_are_near_and_which_cuts_are_close():
    rnd = np.random.RandomState(4)
    meets = lambda a, b, gap=0.0: max(a[0], b[0]) - min(a[2], b[2]) <= gap and max(a[1], b[1]) - min(a[3], b[3]) <= gap
    for _ in range(60):
        at = rnd.randint(0, 40, (rnd.randint(1, 40), 2)) / 10.0
        rects = np.concatenate([at, at + rnd.choice([0.1, 0.2, 0.5], at.shape)], axis=1)
        gap = float(rnd.choice([0.11, 0.25, 0.33]))
        got = [tuple(sorted(p)) for p in zip(*(v.tolist() for v in close_pairs(rects, gap)))]
        want = [(i, j) for j in range(len(rects)) for i in range(j) if meets(rects[i], rects[j], gap)]
        assert sorted(got) == sorted(want)
        q = rnd.uniform(-1, 6, (30, 2))
        boxes = np.concatenate([q, q + rnd.choice([0.0, 0.7], q.shape)], axis=1)
        near = Coverage(rects, cells=int(rnd.choice([5, 200]))).near(boxes)
        assert all(n or not any(meets(b, r) for r in rects) for n, b in zip(near, boxes))
    assert Coverage(rects).near(np.array([[50.0, 50.0, 51.0, 51.0]])).tolist() == [False]


def test_tiers_have_names():
    q = _quick(_comb())
    assert q.quick('N1', parts=('c',))['tier'] == 'quick' and q.quick('N1', parts=('c',), accuracy='fine')['tier'] == 'full'
    try:
        q.quick('N1', tier='best')
    except ProbeError as error:
        assert error.code == 'RCP-E4001'
    else:
        raise AssertionError('no error')


def test_the_general_edge_table_stands_in_for_any_stack():
    from rcprobe import edgefield as ef
    from rcprobe.tech import load_tech
    layers = [(0.0, 0.4, 3.9), (0.4, 0.7, 7.0), (0.7, 1.2, 2.9), (1.2, 1.3, 5.0), (1.3, 2.6, 2.9), (2.6, 4.0, 4.1)]
    tech = synth.tech(m1=(0.8, 1.1), m2=(1.5, 2.0), dielectrics=[
        {'name': 'D%d' % k, 'zBottomUm': a, 'zTopUm': b, 'epsilonR': e} for k, (a, b, e) in enumerate(layers)])
    diel = ef.Dielectric(load_tech(tech))
    off = []
    for zb, zt, below, above in ((0.8, 1.1, (ef.PLANE, 0.0), (ef.PLANE, 1.5)), (1.5, 2.0, (ef.PLANE, 1.1), (ef.OPEN, 0.0)),
                                 (1.5, 2.0, (ef.PLANE, 0.0), (ef.OPEN, 0.0)), (0.8, 1.1, (ef.MIRROR, 0.4), (ef.PLANE, 1.5)),
                                 (0.8, 1.1, (ef.PLANE, 0.0), (ef.MIRROR, 1.3))):
        table = ef.general_table(diel, zb, zt, below, above)
        i, j, k = (g.ravel() for g in np.meshgrid((0, 2, 4, 8), (0, 1, 3), (0, 1), indexing='ij'))
        one, t = np.ones(len(i)), zt - zb
        got = ef.solve(diel, zb * one, zt * one, ((below[0] * one).astype(int), below[1] * one),
                       ((above[0] * one).astype(int), (above[1] if above[0] != ef.OPEN else zt) * one), ef.WIDTHS[j] * t,
                       np.append(ef.SPACINGS, np.inf)[i] * t, ef.NEIGHBOUR_WIDTHS[k] * t)
        want = got['Fb'] + got['Fa'] + got['K']
        off.append(table[i, j, k].sum(axis=1) / want - 1)
    off = np.abs(np.concatenate(off))
    assert np.median(off) < 0.05 and off.max() < 0.2, (np.median(off), off.max())


class new_technology(object):
    """An empty folder for edge tables."""

    def __enter__(self):
        self.tmp, self.had = tempfile.mkdtemp(prefix='rcprobe-new-'), os.environ.get('RCPROBE_CACHE_DIR')
        os.environ['RCPROBE_CACHE_DIR'] = self.tmp
        return self.tmp

    def __exit__(self, *error):
        os.environ.pop('RCPROBE_CACHE_DIR')
        if self.had is not None:
            os.environ['RCPROBE_CACHE_DIR'] = self.had
        shutil.rmtree(self.tmp, ignore_errors=True)


def test_a_table_does_not_wait_for_a_new_technology():
    table._MEMORY.clear()
    with new_technology() as folder, settings(table, SOLVED=0):
        s = api.open_layout(_comb(), tech=synth.tech())
        field = cap.model(s.net_ix).outlines.field
        pay, field.pay = field.pay, lambda busy=None: None                    # nobody solves them yet
        gate = threading.Event()
        refine = table.ParasiticTable._refine
        with settings(table.ParasiticTable, _refine=lambda self, job, model: (gate.wait(20), refine(self, job, model))[1]):
            first = s.table('nets', wait='draft', page_size=100)
            assert first['draft']['state'] == 'running' and first['pendingNets'] == 0 and first['next'] == len(first['rows'])
            assert not [f for f in os.listdir(folder) if '-table-c-' in f], 'a draft is not kept'
            shared = api.open_layout(_comb(), tech=synth.tech()).table_state()
            assert not shared.comp_done, 'nor given to another session'
            field.pay = pay
            gate.set()
            last = s.table('nets', wait=True, page_size=100)
        assert 'draft' not in last and [f for f in os.listdir(folder) if '-table-c-' in f]
        again = s.table('nets', after=first['next'], page_size=100)['rows']
        assert len(again) == len(first['rows']), 'every row has been replaced'
        by = dict((r['net'], r['cTotalFF']) for r in last['rows'])
        for r in first['rows']:
            exact = api.open_layout(_comb(), tech=synth.tech()).capacitance(r['net'])['C_total'] if r['net'] in ('S', 'N3') else by[r['net']]
            assert abs(by[r['net']] / exact - 1) < 1e-9 and 0 < abs(r['cTotalFF'] / exact - 1) < 0.08


def test_rows_come_as_they_are_ready_small_nets_first():
    table._MEMORY.clear()
    s = api.open_layout(_comb(), tech=synth.tech())
    state, seen = s.table_state(), []
    real = table.capmod.by_component

    def watched(model, comps=None):
        seen.append(list(state.finished))
        return real(model, comps)
    with settings(table.capmod, by_component=watched):
        s.table('nets', wait=True)
    assert len(seen) > 3 and seen[0] == [] and 0 < len(seen[2]) < 13
    assert state.finished[-1] == 'S' and len(state.finished) == 13
    part = s.table('nets', after=10, page_size=100)
    assert sorted(r['net'] for r in part['rows']) == sorted(state.finished[10:]) and part['next'] == 13 and part['nets'] == 13
    assert s.table('nets', after=13)['rows'] == []


def test_a_draft_is_not_taken_over_after_an_edit():
    table._MEMORY.clear()
    with new_technology(), settings(table, SOLVED=0):
        s = api.open_layout(_comb(), tech=synth.tech())
        cap.model(s.net_ix).outlines.field.pay = lambda busy=None: None
        with settings(table.ParasiticTable, _refine=lambda self, job, model: job._cancel.wait(20)):
            assert s.table('nets', wait='draft')['draft']
            refining = s.table_state().refining
            now = s.reindex(_comb([synth.box('M2', 400, 0, 401, 50, 'FAR')]))
            state = now.table_state()
            assert not state.comp_done and refining.cancelled()
            refining.wait(5)
        got = now.table('nets', wait=True, page_size=100)
        want = api.open_layout(_comb([synth.box('M2', 400, 0, 401, 50, 'FAR')]), tech=synth.tech()).capacitance('S')['C_total']
        assert abs(dict((r['net'], r['cTotalFF']) for r in got['rows'])['S'] / want - 1) < 1e-9
