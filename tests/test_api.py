"""API / CLI / HTTP smoke tests on the synthetic demo layout."""
import json
import os
import subprocess
import sys
import threading
import time

try:
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
except ImportError:  # pragma: no cover
    raise

from rcprobe import api, server
from rcprobe.errors import RcProbeError

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAYOUT = os.path.join(HERE, 'examples', 'demo-layout.json')
TECH = os.path.join(HERE, 'examples', 'generic.tech.json')


def test_session_api_shapes_and_nets():
    s = api.open_layout(LAYOUT, tech=TECH)
    names = [r['name'] for r in s.nets()]
    assert {'OUT', 'VSS', 'IN'} <= set(names)
    r = s.resistance('OUT', terminals=[{'pin': 'OUT'}, {'pin': 'G'}])
    assert r['schema'] == 'rcprobe.result.v1' and r['unit'] == 'ohm' and r['R'] > 0
    assert r['bottlenecks'] and r['approximations']
    json.dumps(r)
    c = s.capacitance('OUT', to='VSS')
    assert c['C_total'] > c['C_to'] > 0
    json.dumps(c)
    again = s.capacitance('OUT', to='VSS')
    assert again['cached'] is True
    # shape-index selection (as produced by a physical trace)
    idx = [i for i, n in enumerate(s.layout.shape_net) if n == 'OUT']
    r2 = s.capacitance(indices=idx)
    assert abs(r2['C_total'] - c['C_total']) < 1e-9
    summ = s.summary('OUT')
    assert summ['R']['R_first_last'] > 0


def test_errors_are_coded():
    s = api.open_layout(LAYOUT, tech=TECH)
    for call in (lambda: s.capacitance('NOPE'),
                 lambda: s.resistance('OUT', terminals=[{'pin': 'OUT'}, {'point': [500, 500]}])):
        try:
            call()
        except RcProbeError as error:
            assert error.code.startswith('RCP-E')
        else:
            raise AssertionError('expected an error')


def test_cli_json():
    env = dict(os.environ, PYTHONPATH=HERE)
    out = subprocess.check_output([sys.executable, '-m', 'rcprobe', 'r', LAYOUT, 'OUT', '--tech', TECH,
                                   '--from', 'pin:OUT', '--to', 'pin:G', '--json'], env=env)
    res = json.loads(out.decode('utf-8'))
    assert res['kind'] == 'resistance' and res['R'] > 0
    out = subprocess.check_output([sys.executable, '-m', 'rcprobe', 'c', LAYOUT, 'OUT', '--tech', TECH,
                                   '--to', 'VSS', '--json'], env=env)
    assert json.loads(out.decode('utf-8'))['C_to'] > 0


def _req(base, method, path, body=None):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = Request(base + path, data=data, method=method, headers={'Content-Type': 'application/json'})
    try:
        with urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))
    except HTTPError as error:
        return error.code, json.loads(error.read().decode('utf-8'))


def test_http_service():
    httpd = server.make_server('127.0.0.1', 0)
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever)
    th.daemon = True
    th.start()
    base = 'http://127.0.0.1:%d' % port
    try:
        st, h = _req(base, 'GET', '/health')
        assert st == 200 and h['ok']
        st, sess = _req(base, 'POST', '/session', {'layoutPath': LAYOUT, 'techPath': TECH})
        assert st == 200 and sess['sessionId'] and sess['netList']
        sid = sess['sessionId']
        st, again = _req(base, 'POST', '/session', {'layoutPath': LAYOUT, 'techPath': TECH})
        assert again['sessionId'] == sid and again['reused']
        st, r = _req(base, 'POST', '/r', {'sessionId': sid, 'net': 'OUT',
                                          'terminals': [{'pin': 'OUT'}, {'pin': 'G'}]})
        assert st == 200 and r['R'] > 0
        st, c = _req(base, 'POST', '/c', {'sessionId': sid, 'net': 'OUT', 'to': 'VSS'})
        assert st == 200 and c['C_to'] > 0
        st, job = _req(base, 'POST', '/summary', {'sessionId': sid, 'net': 'OUT', 'async': True})
        assert st == 202
        for _ in range(200):
            st, j = _req(base, 'GET', '/jobs/' + job['jobId'])
            if j['status'] != 'running':
                break
            time.sleep(0.05)
        assert j['status'] == 'done' and j['result']['kind'] == 'summary'
        st, err = _req(base, 'POST', '/c', {'sessionId': sid, 'net': 'NOPE'})
        assert st == 400 and err['error']['code'] == 'RCP-E2001'
        st, err = _req(base, 'POST', '/c', {'sessionId': 'missing', 'net': 'OUT'})
        assert st == 404
        st, ns = _req(base, 'POST', '/net-shapes', {'sessionId': sid, 'net': 'OUT'})
        assert st == 200 and len(ns['indices']) > 10
        st, nets = _req(base, 'GET', '/nets?session=' + sid)
        assert any(n['name'] == 'OUT' for n in nets['nets'])
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_maps_cover_exactly_the_selection():
    # stable shape ids: map indices are layout `shapes` indices, one entry per shape of the net
    s = api.open_layout(LAYOUT, tech=TECH)
    net = set(s.net_shapes('OUT'))
    c = s.capacitance('OUT', to='VSS')
    idx = c['maps']['shapeIndices']
    assert len(idx) == len(set(idx)) and set(idx) == net
    assert all(0 <= i < s.layout.n_shapes for i in idx)
    assert len(c['maps']['capFF']) == len(idx) == len(c['maps']['capToFF'])
    assert abs(sum(c['maps']['capFF']) - c['C_total']) / c['C_total'] < 1e-6
    r = s.resistance('OUT', terminals=[{'pin': 'OUT'}, {'pin': 'G'}])
    ridx = r['maps']['shapeIndices']
    assert len(ridx) == len(set(ridx)) and set(ridx) <= net and all(0 <= i < s.layout.n_shapes for i in ridx)
