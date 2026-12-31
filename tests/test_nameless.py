"""Metal without a net name, through the service: every route that takes or lists it, for an opened, an edited and a described
layout, with final values and with a draft."""
import copy
import json
import os
import shutil
import tempfile
import threading
import time

from probecore import edits, layout as L
from rcprobe import cap, server, table
from rcprobe.session import Session
from tests.test_api import LAYOUT, TECH, _req
from tests.test_estimate import new_technology, settings


def _moved(shape, by, **more):
    out = copy.deepcopy(shape)
    out['points'] = [[x + by, y] for x, y in out['points']]
    out['bbox'] = dict((k, [x + by, y]) for k, (x, y) in shape['bbox'].items())
    return dict(out, **more)


def _versions():
    """The example, then a wire made longer, then nameless metal: as the first shape far away, and as the last one beside a net."""
    with open(LAYOUT) as handle:
        lay = json.load(handle)
    yield copy.deepcopy(lay)
    wire = [s for s in lay['shapes'] if s['net'] == 'OUT'][-1]
    end = wire['bbox']['max'][0]
    wire['points'] = [[x + 3 if x == end else x, y] for x, y in wire['points']]
    wire['bbox']['max'][0] = end + 3
    yield copy.deepcopy(lay)
    lay['shapes'].insert(0, _moved(wire, 200, net=''))
    beside = [s for s in lay['shapes'] if s['layer'] == 'M3'][-1]
    lay['shapes'].append(_moved(beside, beside['bbox']['max'][0] - beside['bbox']['min'][0] + 0.5, net=None, hierPath=None, purpose=None))
    yield lay


class _Http(object):
    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix='rcprobe-nameless-')
        self.path = os.path.join(self.tmp, 'demo.json')
        self.httpd = server.make_server('127.0.0.1', 0)
        self.base = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        thread = threading.Thread(target=self.httpd.serve_forever)
        thread.daemon = True
        thread.start()
        self.count = 0
        return self

    def __exit__(self, *error):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, lay):
        with open(self.path, 'w') as handle:
            json.dump(lay, handle)
        self.count += 1
        os.utime(self.path, (self.count, self.count))

    def post(self, path, **body):
        status, got = _req(self.base, 'POST', path, body)
        assert status == 200, (path, body, got)
        return got

    def session(self, **more):
        return self.post('/session', layoutPath=self.path, techPath=TECH, **more)

    def table(self, sid, **more):
        got = self.post('/table', sessionId=sid, pageSize=500, **more)
        while got.get('jobState') == 'running' or got.get('draft'):
            time.sleep(0.02)
            got = self.post('/table', sessionId=sid, pageSize=500, **more)
        return got


def _ask_everything(http, sid, first, last, want):
    """Both pieces of nameless metal through every route; ``want``: the total C of every net in a session made from nothing."""
    names = {}
    for shape, title in ((first, 'unnamed POLY in DEMO'), (last, 'unnamed M3 in DEMO')):
        found = http.post('/net-of', sessionId=sid, indices=[shape])['nets']
        name = names[shape] = found[0]['net']
        assert name == '_s%d' % shape and found[0]['wiring']
        for tier in ('quick', 'full'):
            for ask in (dict(indices=[shape]), dict(indices=[shape], names=['', None]), dict(net=name)):
                got = http.post('/quick', sessionId=sid, tier=tier, **ask)
                assert (got['net'], got['title'], got['shapeIndices']) == (name, title, [shape])
                assert got['r']['ohm'] > 0 and len(got['r']['paths']) == 1
                off = abs(got['c']['cTotalFF'] / want[name] - 1)
                assert off < (0.08 if got['c']['estimate'] else 1e-6), (off, got['c'])
        assert http.post('/net-row', sessionId=sid, net=name)['row']['net'] == name
    out = http.post('/quick', sessionId=sid, net='IN')                       # the last one is its neighbour
    assert names[last] in [r['net'] for r in out['c']['couplings']]
    assert not set(names.values()) & set(n['net'] for n in http.post('/net-names', sessionId=sid)['nets'])       # a list of names
    return names


def _tables(http, sid, names, want):
    for kind, keys in (('nets', ('net', 'cTotalFF', 'rPinToPinOhm', 'topAggressor', 'netClass', 'group', 'layerSet')),
                       ('couplings', ('netA', 'netB', 'fF', 'minSpacingUm'))):
        for groups in (None, 'netClass', 'module' if kind == 'nets' else 'layerPair'):
            for key in keys:
                for desc in (False, True):
                    got = http.table(sid, kind=kind, groupBy=groups, sort={'key': key, 'desc': desc})
        seen = set(r['net'] for r in got['rows']) if kind == 'nets' else set(r[k] for r in got['rows'] for k in ('netA', 'netB'))
        assert (names if kind == 'nets' else names - {'_s0'}) <= seen, (kind, seen)                 # the first one is far from everything
        if kind == 'nets':
            assert all(abs(r['cTotalFF'] / want[r['net']] - 1) < 1e-6 for r in got['rows'])


def _from_nothing(lay):
    s = Session(L.load_layout(copy.deepcopy(lay)), tech=TECH)
    return dict((n, s.capacitance(n)['C_total']) for n in s.net_ix.net_comps if cap.has_wiring(s.net_ix, s.net_ix.net_comps[n]))


def test_nameless_metal_in_an_edited_layout():
    versions = list(_versions())
    lay, want = versions[-1], _from_nothing(versions[-1])
    n = len(lay['shapes'])
    for way in ('opened', 'read again', 'described'):
        table._MEMORY.clear()
        with _Http() as http:
            if way == 'opened':
                http.write(lay)
                info = http.session()
            else:
                for step, version in enumerate(versions):
                    http.write(version)
                    more = {}
                    if way == 'described' and step:
                        before = L.load_layout(copy.deepcopy(versions[step - 1]))
                        more = dict(baseSessionId=info['sessionId'], changed=edits.between(before, json.dumps(version).encode()))
                    info = http.session(**more)
                    assert bool(step) == ('change' in info) and bool(more) == bool(info.get('fromChanges')), way
                    http.post('/quick', sessionId=info['sessionId'], net='OUT')      # something to take over
                    http.table(info['sessionId'])
            sid = info['sessionId']
            names = _ask_everything(http, sid, 0, n - 1, want)
            _tables(http, sid, set(names.values()), want)


def test_nameless_metal_with_a_technology_nobody_has_used():
    versions = list(_versions())
    lay, want = versions[-1], _from_nothing(versions[-1])
    table._MEMORY.clear()
    with new_technology(), settings(table, SOLVED=0), _Http() as http:
        for version in versions[1:]:
            http.write(version)
            info = http.session()
            draft = http.post('/table', sessionId=info['sessionId'], wait='draft', pageSize=500)
        assert draft['pendingNets'] == 0 and {'_s0', '_s%d' % (len(lay['shapes']) - 1)} <= set(r['net'] for r in draft['rows'])
        names = _ask_everything(http, info['sessionId'], 0, len(lay['shapes']) - 1, want)
        _tables(http, info['sessionId'], set(names.values()), want)
