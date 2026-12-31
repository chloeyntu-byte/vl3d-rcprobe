"""Phase 2: batch table path, couplings, neighbours, jobs."""
import math
import os
import shutil
import tempfile
import time

import numpy as np

from rcprobe import api, table
from rcprobe.session import Session
from rcprobe.table import ParasiticTable
from tests import synth

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAYOUT = os.path.join(HERE, 'examples', 'demo-layout.json')
TECH = os.path.join(HERE, 'examples', 'generic.tech.json')
RS = 1.0 / (synth.SIGMA_CU * 0.2e-6)


def test_batch_table_equals_per_net_path():
    s = api.open_layout(LAYOUT, tech=TECH)
    res = s.table('nets', wait=True, page_size=1000)
    assert res['pendingNets'] == 0
    for row in res['rows']:
        per_net = s.capacitance(row['net'])['C_total']
        assert abs(row['cTotalFF'] - per_net) <= 1e-9 * max(1.0, per_net), (row['net'], row['cTotalFF'], per_net)
        parts = row['cGroundFF'] + row['cSubstrateFF'] + row['cCouplingFF']
        assert abs(parts - row['cTotalFF']) < 1e-9 * max(1.0, row['cTotalFF'])


def test_coupling_symmetric_for_symmetric_geometry():
    shapes = [synth.box('M1', 0, 0, 50, 1, net='A'), synth.box('M1', 0, 1.5, 50, 2.5, net='B')]
    s = api.open_layout(synth.layout(shapes), tech=synth.tech())
    rows = s.table('couplings', wait=True)['rows']
    assert len(rows) == 1
    r = rows[0]
    assert abs(r['fFAtoB'] - r['fFBtoA']) < 1e-9 * r['fF']
    assert abs(r['minSpacingUm'] - 0.5) < 1e-9
    assert r['layerPairs'][0]['a'] == 'M1' and r['layerPairs'][0]['b'] == 'M1'


def test_neighbours_locate_the_strongest_pair():
    s = api.open_layout(LAYOUT, tech=TECH)
    n = s.neighbours('OUT', top=4)
    names = [x['net'] for x in n['neighbours']]
    assert 'VSS' in names and 'IN' in names
    vss = [x for x in n['neighbours'] if x['net'] == 'VSS'][0]
    st = vss['strongest']
    assert st['a']['shapeIndex'] in s.net_shapes('OUT') and st['b']['shapeIndex'] in s.net_shapes('VSS')
    assert 0 < st['fF'] <= vss['fF'] + 1e-12
    assert abs(vss['minSpacingUm'] - 0.4) < 1e-6          # demo: 0.6 um bars, 0.4 um meander gap
    total = sum(x['aToB'] for x in n['neighbours'])        # this net's own view (fF is the mean with bToA)
    assert abs(total - n['C_total']) < 1e-6 * n['C_total']


def _many(n):
    import importlib.util
    spec = importlib.util.spec_from_file_location('mm', os.path.join(HERE, 'tools', 'make_many_nets.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build(n, 20.0)


def test_jobs_cancel_and_disk_cache():
    lay = _many(200)
    s = api.open_layout(lay, tech=synth.tech())
    tmp = tempfile.mkdtemp(prefix='rcprobe-cache-')
    try:
        t = ParasiticTable(s, {'cacheDir': tmp, 'autoR': False})
        job = t.start()
        job.cancel()
        assert job.wait(60) in ('cancelled', 'done')
        t2 = ParasiticTable(s, {'cacheDir': tmp, 'autoR': False, 'x': 1})
        j2 = t2.start()
        j2.wait(120)
        assert j2.state == 'done'
        from rcprobe import table as tablemod
        tablemod._MEMORY.clear()            # exercise the disk path (another process would see only the file)
        t3 = ParasiticTable(s, {'cacheDir': tmp, 'autoR': False, 'x': 1})
        q = t3.query('nets', page_size=5)
        assert q.get('cache') == 'disk' and q['pendingNets'] == 0 and q['jobId'] is None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_two_thousand_nets_paging_and_search_stay_fast():
    lay = _many(2000)
    s = api.open_layout(lay, tech=synth.tech())
    t0 = time.time()
    first = s.table('nets', page=0, page_size=50)            # geometry columns, job starts
    t1 = time.time()
    assert first['total'] == 2000 and len(first['rows']) == 50
    hit = s.table('nets', filt={'search': 'VSS1*'}, page_size=50)
    glob = s.table('nets', filt={'search': 'N19*'}, sort={'key': 'net'})
    cls = s.table('nets', filt={'netClass': 'ground'})
    t2 = time.time()
    assert hit['total'] >= 1 and all(r['net'].startswith('VSS1') for r in hit['rows'])
    assert cls['total'] == 125
    assert glob['total'] > 0
    assert t1 - t0 < 3.0 and (t2 - t1) / 3 < 1.0, (t1 - t0, t2 - t1)
    state = s.table_state()
    state.job.cancel()
    state.job.wait(60)


def test_http_phase2_routes():
    from rcprobe import table as tablemod
    tablemod._MEMORY.clear()                # a fresh process: the first /table starts a job
    import json as _json
    import threading
    from urllib.request import Request, urlopen
    from rcprobe import server
    httpd = server.make_server('127.0.0.1', 0)
    th = threading.Thread(target=httpd.serve_forever)
    th.daemon = True
    th.start()
    base = 'http://127.0.0.1:%d' % httpd.server_address[1]

    def req(method, path, body=None):
        data = _json.dumps(body).encode() if body is not None else None
        with urlopen(Request(base + path, data=data, method=method, headers={'Content-Type': 'application/json'}),
                     timeout=60) as r:
            raw = r.read().decode()
            return _json.loads(raw) if r.headers.get('Content-Type', '').startswith('application/json') else raw
    try:
        sid = req('POST', '/session', {'layoutPath': LAYOUT, 'techPath': TECH})['sessionId']
        t = req('POST', '/table', {'sessionId': sid, 'kind': 'nets'})
        assert t['schema'] == 'rcprobe.table.v1' and t['total'] == 3 and t['jobId']
        for _ in range(300):
            j = req('GET', '/jobs/' + t['jobId'])
            if j['state'] != 'running':
                break
            time.sleep(0.05)
        assert j['state'] == 'done' and j['done'] == j['total']
        t = req('POST', '/table', {'sessionId': sid, 'kind': 'nets', 'filter': {'search': 'OUT'}})
        assert t['rows'][0]['status'] == 'done' and t['rows'][0]['cTotalFF'] > 0
        c = req('POST', '/table', {'sessionId': sid, 'kind': 'couplings'})
        assert c['rows'] and c['rows'][0]['minSpacingUm'] is not None
        csv_text = req('GET', '/export?sessionId=%s&kind=nets&format=csv' % sid)
        assert csv_text.splitlines()[0].startswith('net,netClass')
        n = req('POST', '/neighbours', {'sessionId': sid, 'net': 'OUT', 'top': 3})
        assert n['neighbours'] and 'strongest' in n['neighbours'][0]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_net_of_shapes_goes_by_connection_not_by_the_name_drawn():
    lay = synth.layout([synth.box('M1', 0, 0, 20, 1, net='A'), synth.box('M1', 20, 0, 30, 1), synth.box('M1', 0, 5, 9, 6, net='B')])
    s = api.open_layout(lay, tech=synth.tech())
    assert [r['net'] for r in s.rc.net_of([1])['nets']] == ['A']                 # the unnamed piece touches A
    assert [r['net'] for r in s.rc.net_of([2, 1, 0])['nets']] == ['A', 'B']
    assert all(r['wiring'] for r in s.rc.net_of([0])['nets'])
    assert s.rc.net_of([]) == s.rc.net_of([99]) == {'kind': 'net-of', 'nets': []}


def test_small_nets_go_ahead_and_change_no_number():
    """The first rows of a large extraction are there early; every value is what one pass gives."""
    path = _many(300)
    s = api.open_layout(path, tech=TECH)
    table = s.table_state()
    portions = [comps for comps, _ in table._portions(list(range(s.net_ix.n_comp)), np.full(s.net_ix.n_comp, 1000))]
    assert sorted(sum(portions, [])) == list(range(s.net_ix.n_comp)) and len(portions[0]) <= 0.02 * s.net_ix.n_comp
    assert all(len(b) >= len(a) for a, b in zip(portions, portions[1:-1])) and len(portions) > 4
    table.start().wait()
    one = api.open_layout(path, tech=TECH)
    for row in table.net_rows():
        want = one.capacitance(row['net'])['C_total']
        assert abs(row['cTotalFF'] - want) <= 1e-9 * want, row['net']


def test_the_spacings_of_many_pairs_at_once_are_those_of_each():
    rng = np.random.RandomState(5)
    shapes = [synth.box(layer, x, y, x + w, y + h, net='N%d' % (k % 40)) for k, (layer, x, y, w, h) in enumerate(
        (('M1', 'M2', 'V1')[int(a)], 60 * b, 60 * c, 0.1 + 3 * d, 0.1 + 0.5 * e) for a, b, c, d, e in rng.rand(400, 5) * np.array([3, 1, 1, 1, 1]))]
    s = Session(synth.layout(shapes), tech=synth.tech())
    ix = s.net_ix
    names = sorted(n for n in ix.net_comps)
    pairs = [(a, b) for k, a in enumerate(names) for b in names[k + 1:]]
    each = dict((p, table.min_spacing(ix, *[ix.comp_rects(ix.net_comps[n]) for n in p])) for p in pairs)
    once = table.min_spacings(ix, pairs, chunk=37)
    assert once == dict((p, d) for p, d in each.items() if d is not None and d <= 1.5) and 20 < len(once) < len(pairs)
    state = s.table_state({})
    parts = []
    state.spacings(pairs, report=parts.append)
    assert [state.spacing_cache[p] for p in pairs] == [each[p] for p in pairs] and parts == sorted(parts) and abs(parts[-1] - 1) < 1e-9
