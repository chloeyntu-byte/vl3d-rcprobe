"""The command line from a layout to a table in the schematic's names, and from two layouts to what changed."""
import contextlib
import csv
import io
import json
import os
import shutil
import tempfile

from rcprobe import advice, cli, compare
from rcprobe.session import Session
from tests import synth
from tests.test_api import _req
from tests.test_nameless import _Http


def _run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        assert cli.main(list(args)) == 0, err.getvalue()
    return out.getvalue(), err.getvalue()


def _rows(*path):
    with open(os.path.join(*path), newline='') as handle:
        return list(csv.DictReader(handle))


class _Files(object):
    def __enter__(self):
        self.folder = tempfile.mkdtemp(prefix='rcprobe-compare-')
        return self

    def __exit__(self, *_):
        shutil.rmtree(self.folder, ignore_errors=True)

    def put(self, name, content):
        path = os.path.join(self.folder, name)
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with open(path, 'w') as handle:
            handle.write(content if isinstance(content, str) else json.dumps(content))
        return path


def test_one_command_gives_both_tables_in_the_names_of_the_schematic():
    with _Files() as f:
        lay, tech, cdl = f.put('a.json', synth.stages(True)), f.put('tech.json', synth.device_tech()), f.put('chain.cdl', synth.STAGES)
        out = os.path.join(f.folder, 'out')
        said, notes = _run('table', lay, '--tech', tech, '--names', cdl, '--kind', 'both', '-o', out)
        assert 'nets.csv' in said and 'couplings.csv' in said
        assert 'of their own, by the netlist: mom;' in notes and 'chain.cdl (connectivity)' in notes and 'no tables of what lines are like' in notes
        nets = dict((r['net'], r) for r in _rows(out, 'nets.csv'))
        assert set(('IN', 'MID', 'A1', 'CTL')) <= set(nets) and nets['MID']['layoutNet'] not in ('', 'MID')
        assert nets['MID']['rMaxOhm'] and nets['MID']['topAggressor'].split(':')[0] in nets
        pairs = _rows(out, 'couplings.csv')
        assert pairs and all(p['netA'] in nets and p['netB'] in nets and p['layoutNetA'] for p in pairs)
        text, _ = _run('table', lay, '--tech', tech, '--names', cdl)
        assert 'MID' in text and 'R_max' in text
        rows = json.loads(_run('table', lay, '--tech', tech, '--names', cdl, '--search', 'mid', '--json')[0])['rows']
        assert [r['net'] for r in rows] == ['MID'] and rows[0]['topAggressor']['net'] in nets
        alone = json.loads(_run('c', lay, 'MID', '--tech', tech, '--names', cdl, '--json')[0])
        assert abs(alone['C_total'] - float(nets['MID']['cTotalFF'])) < 1e-6
        assert cli.main(['table', lay, '--tech', tech, '--kind', 'both']) == 1             # both tables: only into a folder


def test_cells_to_leave_to_their_models():
    with _Files() as f:
        lay, tech = f.put('a.json', synth.stages(True)), f.put('tech.json', synth.device_tech())
        cells = f.put('xcell', '# layout source\nmom*  mom\n\nres_?  res\n')
        total = lambda *more: sum(float(r['cTotalFF']) for r in json.loads(_run('table', lay, '--tech', tech, '--json', '--no-r', *more)[0])['rows'])
        alone = total()
        assert total('--xcell', cells) == total('--ideal-cells', 'mom_17,other') < 0.8 * alone
        notes = _run('table', lay, '--tech', tech, '--no-r')[1]
        assert 'finger capacitors are counted as wiring: mom_17 (1)' in notes and '--xcell' in notes
        assert 'finger' not in _run('table', lay, '--tech', tech, '--no-r', '--xcell', cells)[1]


def test_a_dummy_of_one_net_is_no_capacitor():
    lay = synth.stages(True)
    lay['shapes'].append(synth.box('M1', 5.0, 0.6, 5.1, 5.2))             # joins the two combs
    assert advice.capacitor_cells(Session(lay, tech=synth.device_tech()).net_ix) == []


def test_two_versions_net_by_net():
    def layout(gap, first=()):
        shapes = list(first) + [synth.box('M1', 0, 0, 40, 0.2), synth.box('M1', 0, 0.2 + gap, 40, 0.4 + gap), synth.box('M1', 0, 3, 40, 3.2), synth.box('M1', 0, 4, 40, 4.2)]
        return synth.layout(shapes, labels=[{'text': 'A', 'layer': 'M1', 'x': 1, 'y': 0.1, 'hierPath': 'TOP'}])
    with _Files() as f:
        tech = f.put('tech.json', synth.tech())
        one, two = f.put('v1/top.json', layout(0.4)), f.put('v2/top.json', layout(0.2, [synth.box('M1', 0, -9, 5, -8.8), synth.box('M1', 0, 90, 5, 90.2)]))
        got = json.loads(_run('compare', one, two, '--tech', tech, '--json')[0])
        assert got['summary']['paired'] == 4 and got['onlyA'] == [] and len(got['onlyB']) == 2, got['summary']
        a, = [r for r in got['nets'] if r['net'] == 'A']
        assert a['cTotalFF']['delta'] > 0.5 and a['couplings'][0]['delta'] > 0.5
        still = [r for r in got['nets'] if abs(r['cTotalFF']['delta']) < 1e-3]          # the lines at y = 3 and y = 4 have other numbers now
        assert len(still) == 2 and all(r['net'] != r['netB'] for r in still), still
        text, _ = _run('compare', one, two, '--tech', tech, '--top', '2')
        assert text.startswith('A = v1, B = v2: 4 nets in both') and '... 2 more nets' in text
        # results written before; a file with all nets
        for name, path in (('o1', one), ('o2', one), ('o3', two)):
            _run('table', path, '--tech', tech, '--kind', 'both', '-o', os.path.join(f.folder, name))
        o1, o2, o3 = [os.path.join(f.folder, n) for n in ('o1', 'o2', 'o3')]
        assert 'no net has changed' in _run('compare', o1, o2)[0]
        every = os.path.join(f.folder, 'all.csv')
        _run('compare', o1, o3, '-o', every)
        again, = [r for r in _rows(every) if r['net'] == 'A']
        assert abs(float(again['cTotalFF change']) - a['cTotalFF']['delta']) < 1e-6 * abs(a['cTotalFF']['delta'])
    assert compare.titles('/x/a/top.gds', '/x/b/top.gds') == ('a', 'b') and compare.titles('u.gds', 'v.gds') == ('u.gds', 'v.gds')


def test_the_same_names_through_the_service():
    with _Http() as http, _Files() as f:
        lay, cdl = synth.stages(), f.put('chain.cdl', synth.STAGES)
        http.write(lay)
        sid = http.post('/session', layoutPath=http.path, tech=synth.device_tech())['sessionId']
        got = http.post('/net-names', sessionId=sid, namesFrom=cdl)
        assert got['namesFrom'] == [{'file': 'chain.cdl', 'how': 'connectivity', 'nets': 3}]
        middle, = [n['net'] for n in got['nets'] if n['names'] == ['MID']]
        assert http.post('/quick', sessionId=sid, net='MID')['net'] == middle == http.post('/net-row', sessionId=sid, net='MID')['row']['net']
        http.table(sid)
        assert [r['net'] for r in http.table(sid, filter={'search': 'mid'})['rows']] == [middle]
        status, text = _req(http.base, 'GET', '/export?sessionId=%s&kind=nets&format=json' % sid)
        assert status == 200 and [r['net'] for r in text['rows'] if r['layoutNet'] == middle] == ['MID'], text
        # nobody asks for another file: the names stay; the layout changes: asked for again
        assert len([n for n in http.post('/net-names', sessionId=sid)['nets'] if n['names']]) == 2
        lay['shapes'].insert(0, synth.box('M1', 50, 50, 60, 50.2))
        http.write(lay)
        new = http.post('/session', layoutPath=http.path, tech=synth.device_tech())
        assert new['sessionId'] != sid
        names = http.post('/net-names', sessionId=new['sessionId'], namesFrom=cdl)['nets']
        assert [n['net'] for n in names if n['names'] == ['MID']] != [middle]
        status, error = _req(http.base, 'POST', '/net-names', {'sessionId': sid, 'namesFrom': '/none/x.cdl'})
        assert status >= 400 and error['error']['code'] == 'RCP-E1001', error
        assert not any(n['names'] for n in http.post('/net-names', sessionId=sid, namesFrom=None)['nets'])
