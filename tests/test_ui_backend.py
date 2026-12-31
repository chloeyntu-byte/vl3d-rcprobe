"""Backend additions for the rc-ui package: grouping, background spacing, terminal candidates,
label -> farthest device contact R, and the /ui static + /ui-api routes."""
import json
import os
import shutil
import tempfile
import threading
import time

from rcprobe import api
from tests import synth

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAYOUT = os.path.join(HERE, 'examples', 'demo-layout.json')
TECH = os.path.join(HERE, 'examples', 'generic.tech.json')
RS = 1.0 / (synth.SIGMA_CU * 0.2e-6)        # M1 sheet resistance of synth.tech() (0.2 um copper)


def _device_layout():
    """One M1 line, a label at its left end and two ideal 'devices' (instances of cell devx) on it."""
    shapes = [synth.box('M1', 0, 0, 40, 1, net='A')]
    for name, x0 in (('D1', 19.0), ('D2', 38.0)):
        s = synth.box('M1', x0, 0, x0 + 2, 1, net='A', path='TOP/' + name)
        shapes.append(s)
    shapes.append(synth.box('M1', 0, 3, 40, 4, net='B'))
    lay = synth.layout(shapes, pins=[synth.pin('A', 'M1', 0, 0, 1, 1)])
    lay['instances'] = [{'hierPath': 'TOP/D1', 'master': {'cell': 'devx'}, 'worldBBox': {'min': [19, 0], 'max': [21, 1]}},
                        {'hierPath': 'TOP/D2', 'master': {'cell': 'devx'}, 'worldBBox': {'min': [38, 0], 'max': [40, 1]}}]
    return lay


def test_group_by_module_class_layerset():
    s = api.open_layout(LAYOUT, tech=TECH)
    res = s.table('nets', wait=True, group_by='netClass', page_size=1000)
    keys = [g['key'] for g in res['groupList']]
    assert keys == sorted(keys, key=lambda k: {'ground': 0, 'power': 1, 'signal': 2}.get(k, 3))
    assert sum(g['count'] for g in res['groupList']) == res['total']
    for g in res['groupList']:
        rows = res['rows'][g['offset']:g['offset'] + g['count']]
        assert all(r['netClass'] == g['key'] for r in rows)
        assert abs(g['sums']['cTotalFF'] - sum(r['cTotalFF'] for r in rows)) < 1e-9
        vals = [r['cTotalFF'] for r in rows]
        assert vals == sorted(vals, reverse=True)          # default sort kept inside the group
    res = s.table('nets', group_by='layerSet', page_size=1000)
    assert all(g['key'] for g in res['groupList'])
    assert 'layerSet' in res['groups']
    res = s.table('couplings', group_by='layerPair', wait=True)
    assert res['groupList'] and sum(g['count'] for g in res['groupList']) == res['total']
    try:
        s.table('nets', group_by='bogus')
        raise AssertionError('bad groupBy accepted')
    except Exception as error:
        assert getattr(error, 'code', '') == 'RCP-E4001'


def test_coupling_spacing_filled_in_background():
    shapes = [synth.box('M1', 0, 3 * i, 50, 3 * i + 1, net='N%d' % i) for i in range(6)]
    s = api.open_layout(synth.layout(shapes), tech=synth.tech())
    first = s.table('couplings', wait=True, page_size=2, sort={'key': 'minSpacingUm', 'desc': False})
    assert all(r['minSpacingUm'] is not None for r in first['rows'])     # the page itself is computed now
    deadline = time.time() + 180          # background threads of earlier tests may still hold the GIL
    while time.time() < deadline:
        res = s.table('couplings', page_size=100, sort={'key': 'minSpacingUm', 'desc': False})
        if res['spacingPending'] == 0:
            break
        time.sleep(0.05)
    assert res['spacingPending'] == 0 and not res.get('sortIncomplete'), (res['spacingPending'], res.get('sortIncomplete'), [r['minSpacingUm'] for r in res['rows']], res.get('cache'), time.time() - deadline)
    vals = [r['minSpacingUm'] for r in res['rows']]
    assert vals == sorted(vals) and abs(vals[0] - 2.0) < 1e-9


def test_terminals_and_farthest_device_r():
    s = api.open_layout(_device_layout(), tech=synth.tech(), options={'devicePatterns': ['devx']})
    t = s.terminals('A')
    assert [p['name'] for p in t['pins']] == ['A']
    assert sorted(d['path'] for d in t['devices']) == ['TOP/D1', 'TOP/D2']
    assert all(d['cell'] == 'devx' for d in t['devices'])
    far = s.farthest_r('A')
    assert far['to'] == 'TOP/D2' and far['from'] == 'A'
    # label box ends at x=1, device D2 starts at x=38: 37 squares of a 1 um wide M1 line
    assert abs(far['ohm'] - 37 * RS) / (37 * RS) < 0.05, (far['ohm'], 37 * RS)
    res = s.table('nets', wait=True, extra=['rToFarthestTerminalOhm'], page_size=10)
    row = [r for r in res['rows'] if r['net'] == 'A'][0]
    assert row['rPinToPinOhm'] is None and row['rMaxOhm'] > 0 and row['rFrom'] and row['rTo']
    assert abs(row['rToFarthestTerminalOhm'] - far['ohm']) < 1e-9
    assert row['rFarthest']['to'] == 'TOP/D2'
    rowb = [r for r in res['rows'] if r['net'] == 'B'][0]
    assert rowb['rToFarthestTerminalOhm'] is None and rowb['rFarthestNote']
    # without the column requested nothing is computed for it
    s2 = api.open_layout(_device_layout(), tech=synth.tech(), options={'devicePatterns': ['devx']})
    plain = s2.table('nets', wait=True)
    assert all('rToFarthestTerminalOhm' not in r for r in plain['rows'])
    # no devices in exclude mode: candidates list only the pin, with a note
    s3 = api.open_layout(_device_layout(), tech=synth.tech(), options={'deviceMode': 'exclude', 'devicePatterns': ['devx']})
    t3 = s3.terminals('A')
    assert t3['devices'] == [] and t3['notes']


def _http(port, method, path, body=None, raw=False):
    import http.client
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
    data = json.dumps(body).encode() if body is not None else None
    conn.request(method, path, body=data, headers={'Content-Type': 'application/json'} if data else {})
    r = conn.getresponse()
    payload = r.read()
    conn.close()
    if raw:
        return r.status, dict(r.getheaders()), payload
    return r.status, json.loads(payload.decode() or '{}')


def test_ui_static_and_api_routes():
    from rcprobe import ui
    from rcprobe.server import make_server
    tmp = tempfile.mkdtemp(prefix='rcp-ui-')
    try:
        ui.configure({'layout': LAYOUT, 'tech': TECH, 'stateDir': tmp, 'options': {'deviceMode': 'ideal'}})
        httpd = make_server('127.0.0.1', 0)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever)
        th.daemon = True
        th.start()
        try:
            st, hd, page = _http(port, 'GET', '/ui/', raw=True)
            assert st == 200 and b'<title>' in page and 'text/html' in hd.get('Content-Type', '')
            st, hd, js = _http(port, 'GET', '/ui/table/table.js', raw=True)
            assert st == 200 and 'javascript' in hd.get('Content-Type', '')
            st, _, _ = _http(port, 'GET', '/ui/../rcprobe/server.py', raw=True)
            assert st in (403, 404)
            st, cfg = _http(port, 'GET', '/ui-api/config')
            assert st == 200 and cfg['layout'] == os.path.abspath(LAYOUT) and cfg['tech'] == os.path.abspath(TECH)
            assert cfg['viewer']['available'] is False and cfg['viewer']['reason']
            st, chk = _http(port, 'POST', '/ui-api/tech-check', {'tech': TECH, 'layout': LAYOUT})
            assert st == 200 and 'hints' in chk
            st, chk = _http(port, 'POST', '/ui-api/tech-check', {'tech': os.path.join(tmp, 'missing.json')})
            assert st == 200 and chk['ok'] is False and chk['hints']
            st, opened = _http(port, 'POST', '/ui-api/open', {'layout': LAYOUT, 'tech': TECH})
            assert st == 200 and opened['sessionId']
            st, rec = _http(port, 'GET', '/ui-api/recent')
            assert rec['recent'][0]['layout'] == os.path.abspath(LAYOUT)
            st, link = _http(port, 'POST', '/ui-api/viewer-link', {'layout': LAYOUT, 'net': 'OUT'})
            assert st == 409 and link['error']['code'] == 'RCP-E4009'
            assert opened.get('techCheck') is not None
            st, sug = _http(port, 'POST', '/ui-api/suggest-map', {'layout': LAYOUT, 'tech': TECH})
            assert st == 200 and sug['rows'] and sug['map'].get('M1', {}).get('tech') == 'M1'
            st, saved = _http(port, 'POST', '/ui-api/save-map', {'map': sug['map'], 'name': '../evil name'})
            assert st == 200 and saved['path'].startswith(tmp) and os.path.isfile(saved['path'])
            st, chk = _http(port, 'POST', '/ui-api/tech-check', {'tech': TECH, 'layout': LAYOUT, 'layerMap': saved['path']})
            assert st == 200 and chk['summary'] is not None
            st, conv = _http(port, 'POST', '/ui-api/convert', {'files': [TECH], 'format': 'rcprobe', 'name': 'copy'})
            assert st == 200 and conv['path'].startswith(tmp) and conv['layers'] > 3 and 'hints' in conv['check']
            st, bad = _http(port, 'POST', '/ui-api/convert', {'files': [os.path.join(tmp, 'nope.itf')]})
            assert st == 400 and bad['error']['code'] == 'RCP-E1101'
            st, env = _http(port, 'GET', '/ui-api/doctor')
            assert st == 200 and env['schema'] == 'rcprobe.doctor.v1' and env['items'][-1]['check'] == 'viewer link'
            st, opened2 = _http(port, 'POST', '/ui-api/open', {'layout': LAYOUT, 'tech': TECH,
                                                              'options': {'layerMap': saved['path']}})
            assert st == 200 and opened2['sessionId'] != opened['sessionId']
            st, terms = _http(port, 'POST', '/terminals', {'sessionId': opened['sessionId'], 'net': 'OUT'})
            assert st == 200 and {p['name'] for p in terms['pins']} >= {'OUT', 'G'}
            st, tab = _http(port, 'POST', '/table', {'sessionId': opened['sessionId'], 'kind': 'nets', 'groupBy': 'module',
                                                    'wait': True})
            assert st == 200 and tab['groupList']
        finally:
            httpd.shutdown()
            httpd.server_close()
    finally:
        ui.configure(None)
        shutil.rmtree(tmp, ignore_errors=True)


def test_content_digest_and_shared_table_cache():
    import copy
    import gzip
    from rcprobe import table as tablemod
    from rcprobe.digest import layout_digest
    from rcprobe.layout import load_layout
    with open(LAYOUT) as handle:
        doc = json.load(handle)
    base = layout_digest(load_layout(LAYOUT))
    # the same content written differently (other path, gzip, key order, metadata, number spelling)
    tmp = tempfile.mkdtemp(prefix='rcp-digest-')
    try:
        other = copy.deepcopy(doc)
        other['description'] = 'imported copy'
        other['exportStatus'] = {'parser': 'x', 'at': time.time()}
        for sh in other['shapes']:
            if sh.get('points'):
                sh['points'] = [[float(x) + 0.0, float(y)] for x, y in sh['points']]
        path = os.path.join(tmp, 'copy.json.gz')
        with gzip.open(path, 'wt') as handle:
            json.dump(other, handle, sort_keys=True, indent=1)
        assert layout_digest(load_layout(path)) == base
        moved = copy.deepcopy(doc)
        pts = next(sh for sh in moved['shapes'] if sh.get('points'))['points']
        pts[0][0] = float(pts[0][0]) + 0.001
        assert layout_digest(load_layout(moved)) != base
        renamed = copy.deepcopy(doc)
        next(sh for sh in renamed['shapes'] if sh.get('net'))['net'] = 'OTHER'
        assert layout_digest(load_layout(renamed)) != base
        # a table computed once is found again by a session on the copy (same process, no cache dir)
        tablemod._MEMORY.clear()
        s1 = api.open_layout(LAYOUT, tech=TECH)
        s1.table('nets', wait=True)
        s2 = api.open_layout(path, tech=TECH)
        res = s2.table('nets', page_size=10)
        assert res.get('cache') == 'memory' and res['pendingNets'] == 0 and res['jobId'] is None
        # ... and across processes through the cache directory
        tablemod._MEMORY.clear()
        cdir = os.path.join(tmp, 'cache')
        api.open_layout(LAYOUT, tech=TECH).table('nets', wait=True, options={'cacheDir': cdir})
        tablemod._MEMORY.clear()
        res = api.open_layout(path, tech=TECH).table('nets', page_size=10, options={'cacheDir': cdir})
        assert res.get('cache') == 'disk' and res['pendingNets'] == 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_viewer_child_directories():
    from rcprobe import ui
    tmp = tempfile.mkdtemp(prefix='rcp-vdirs-')
    try:
        ui.configure({'stateDir': tmp})
        old = os.environ.pop('RCPROBE_VL3D_DATA_DIR', None)
        try:
            args = ui.viewer_dirs([])
            assert args == ['--data-dir', os.path.join(tmp, 'vl3d', 'data'), '--state-dir', os.path.join(tmp, 'vl3d', 'state')]
            assert os.path.isdir(os.path.join(tmp, 'vl3d', 'data'))
            assert ui.viewer_dirs(['--data-dir', '/elsewhere']) == ['--state-dir', os.path.join(tmp, 'vl3d', 'state')]
            os.environ['RCPROBE_VL3D_DATA_DIR'] = os.path.join(tmp, 'env')
            assert ui.viewer_dirs([])[1] == os.path.join(tmp, 'env', 'data')
        finally:
            os.environ.pop('RCPROBE_VL3D_DATA_DIR', None)
            if old is not None:
                os.environ['RCPROBE_VL3D_DATA_DIR'] = old
    finally:
        ui.configure(None)
        shutil.rmtree(tmp, ignore_errors=True)


def test_a_layout_the_viewer_already_serves_is_not_imported_again():
    import copy
    import gzip
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlparse
    from probecore.layout import load_layout
    from rcprobe import ui
    tmp = tempfile.mkdtemp(prefix='rcp-link-')
    with open(LAYOUT) as handle:
        doc = json.load(handle)
    text = json.dumps(doc)

    def write(name, content):
        path = os.path.join(tmp, name)
        opener = gzip.open if name.endswith('.gz') else open
        with opener(path, 'wt') as handle:
            handle.write(content)
        return path
    other = copy.deepcopy(doc)
    other['shapes'][0]['points'][0][0] += 0.5
    served = {'LIB/DEMO/other': write('other.json', json.dumps(other)), 'LIB/DEMO/layout': write('top.json', text)}
    imports = []

    class Viewer(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _reply(self, code, payload):
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == '/api/layouts/catalog':
                self._reply(200, {'layouts': [dict(zip(('library', 'cell', 'view'), k.split('/')), key=k) for k in served]})
            else:
                path = served.get(parse_qs(url.query).get('key', [''])[0])
                self._reply(200 if path else 404, {'path': path})

        def do_POST(self):
            imports.append(json.loads(self.rfile.read(int(self.headers['Content-Length'])).decode())['path'])
            self._reply(200, {'entry': {'library': 'NEW', 'cell': 'DEMO', 'view': 'layout'}})
    httpd = HTTPServer(('127.0.0.1', 0), Viewer)
    th = threading.Thread(target=httpd.serve_forever)
    th.daemon = True
    th.start()
    base = 'http://127.0.0.1:%d' % httpd.server_address[1]
    want = {'library': 'LIB', 'cell': 'DEMO', 'view': 'layout'}
    try:
        packed = write('top.json.gz', text)                                    # beside the served file
        elsewhere = write('copy_of_it.json.gz', text)                          # the same bytes under another name
        rewritten = write('again.json', json.dumps(dict(doc, exportedAt='later'), indent=1))
        for path in (served['LIB/DEMO/layout'], packed, elsewhere, rewritten):
            assert ui.import_layout(base, path, load_layout(path)) == want, path
        assert imports == []
        moved = copy.deepcopy(doc)
        moved['shapes'][1]['points'][0][0] += 0.25
        changed = write('changed.json', json.dumps(moved))
        assert ui.import_layout(base, changed, load_layout(changed))['library'] == 'NEW'
        # the packed twin of a served file that has other content is another layout, too
        stale = write('other.json.gz', json.dumps(moved))
        assert ui.import_layout(base, stale, load_layout(stale))['library'] == 'NEW'
        assert imports == [os.path.realpath(changed), os.path.realpath(stale)]
    finally:
        httpd.shutdown()
        httpd.server_close()
        shutil.rmtree(tmp, ignore_errors=True)
