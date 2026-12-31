"""Values edited in the viewer's Technology table: laid over a session per request, nothing is indexed or
extracted again that does not depend on them."""
import json
import os
import threading
from urllib.request import Request, urlopen

from probecore.errors import ProbeError
from probecore.tech import load_tech, with_electrical
from rcprobe import api, server
from rcprobe import table as tablemod
from tests import synth

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAYOUT = os.path.join(HERE, 'examples', 'demo-layout.json')
TECH = os.path.join(HERE, 'examples', 'generic.tech.json')


def _doc(**layers):
    return {'schema': 'vl3d.tech.v1', 'layers': [dict(v, name=k) for k, v in layers.items()]}


def _edited(session, name, factor):
    layer = session.tech.layer(name)
    return {'sheetResistanceOhmSq': layer.sheet_resistance() * factor, 'sources': {'sheetResistanceOhmSq': 'user'}}


def test_precedence_user_then_file_then_viewer_then_textbook():
    tech = load_tech({'schema': 'rcprobe.tech.v1', 'layers': [
        {'name': 'M1', 'kind': 'metal', 'zBottomUm': 1.0, 'zTopUm': 1.5, 'conductivitySPerM': 4.0e7},
        {'name': 'M2', 'kind': 'metal', 'zBottomUm': 2.0, 'zTopUm': 3.0},
        {'name': 'V1', 'kind': 'via', 'lowerLayer': 'M1', 'upperLayer': 'M2'},
        {'name': 'V2', 'kind': 'via', 'lowerLayer': 'M1', 'upperLayer': 'M2', 'resistancePerCutOhm': 1.5}]})
    assert tech.layer('M2').assumed == ['conductivity']
    viewer = {'conductivitySPerM': 3.5e7, 'material': 'Al', 'sources': {'conductivitySPerM': 'assumed', 'material': 'assumed'}}
    # a value the viewer read or assumed never replaces one of the file; it does replace a textbook default
    got = with_electrical(tech, _doc(M1=viewer, M2=viewer))
    assert got.layer('M1') is tech.layer('M1')
    assert got.layer('M2').sigma == 3.5e7 and got.layer('M2').assumed == ['conductivity (viewer technology, Al)']
    assert tech.layer('M2').sigma == 5.8e7                                  # the original is untouched
    # a user value replaces both, and is no assumption
    user = {'conductivitySPerM': 2.0e7, 'sheetResistanceOhmSq': 0.1, 'sources': {'conductivitySPerM': 'user', 'sheetResistanceOhmSq': 'derived'}}
    got = with_electrical(tech, _doc(M1=user, M2=user))
    assert got.layer('M1').sigma == 2.0e7 and got.layer('M2').assumed == []
    assert abs(got.layer('M1').sheet_resistance() - 1 / (2.0e7 * 0.5e-6)) < 1e-12
    # a table by width scales with the edited value; the value of the file typed in again changes nothing
    wide = load_tech({'schema': 'rcprobe.tech.v1', 'layers': [{'name': 'M1', 'kind': 'metal', 'zBottomUm': 1.0, 'zTopUm': 1.5,
                                                               'conductivitySPerM': 4.0e7, 'rhoVsWidth': [[0.1, 0.03], [1.0, 0.02]]}]})
    for sigma, factor in ((4.0e7, 1.0), (2.0e7, 2.0)):
        got = with_electrical(wide, _doc(M1={'conductivitySPerM': sigma, 'sources': {'conductivitySPerM': 'user'}}))
        for w in (0.1, 0.4, 5.0):
            assert abs(got.layer('M1').sheet_resistance(w) / wide.layer('M1').sheet_resistance(w) - factor) < 1e-12
    # a changed material brings the material's conductivity, whatever the file said
    got = with_electrical(tech, _doc(M1=dict(viewer, sources={'conductivitySPerM': 'assumed', 'material': 'user'})))
    assert got.layer('M1').sigma == 3.5e7
    # cuts
    cut = {'resistancePerCutOhm': 7.0, 'sources': {'resistancePerCutOhm': 'user'}}
    got = with_electrical(tech, _doc(V1=cut, V2=dict(cut, sources={'resistancePerCutOhm': 'default'})))
    assert got.layer('V1').r_cut == 7.0 and got.layer('V1').assumed == [] and got.layer('V2').r_cut == 1.5
    # nothing to change: the very same object
    assert with_electrical(tech, _doc(M1={'conductivitySPerM': 4.0e7, 'sources': {'conductivitySPerM': 'profile'}})) is tech


def test_an_edit_scales_r_and_leaves_c_and_the_index():
    tablemod._MEMORY.clear()
    with open(TECH) as handle:
        plain = json.load(handle)
    for layer in plain['layers']:
        layer.pop('rhoVsWidth', None)                                        # a table by width has no single factor
    s = api.open_layout(LAYOUT, tech=plain)
    s.table('nets', wait=True)
    r0 = s.resistance('OUT', terminals=[{'pin': 'OUT'}, {'pin': 'G'}])['R']
    names = [l.name for l in s.ix.layers]
    doc = _doc(**dict((n, _edited(s, n, 2.0) if s.tech.layer(n).is_conductor else
                       {'resistancePerCutOhm': s.tech.layer(n).r_cut * 2, 'sources': {'resistancePerCutOhm': 'user'}})
                      for n in names))
    q = s.rc.with_electrical(doc)
    assert q is s.rc.with_electrical(json.loads(json.dumps(doc)))            # one view per content
    assert abs(q.resistance('OUT', terminals=[{'pin': 'OUT'}, {'pin': 'G'}])['R'] / r0 - 2.0) < 1e-9
    assert abs(s.resistance('OUT', terminals=[{'pin': 'OUT'}, {'pin': 'G'}])['R'] / r0 - 1.0) < 1e-12
    calls = []
    real = tablemod.capmod.aggregate
    tablemod.capmod.aggregate = lambda *args, **more: calls.append(args) or real(*args, **more)
    try:
        rows = dict((r['net'], r) for r in q.table('nets', wait=True)['rows'])
    finally:
        tablemod.capmod.aggregate = real
    base = dict((r['net'], r) for r in s.table('nets', wait=True)['rows'])
    assert calls == []                                                       # every capacitance was there already
    for net, row in rows.items():
        assert row['cTotalFF'] == base[net]['cTotalFF']
        if row['rPinToPinOhm'] is not None:
            assert abs(row['rPinToPinOhm'] / base[net]['rPinToPinOhm'] - 2.0) < 1e-9
    assert s.rc.with_electrical(None) is s.rc


def test_an_edited_thickness_moves_the_stack_above_and_changes_r_and_c():
    plain = synth.tech(dielectrics=[{'name': 'D1', 'zBottomUm': 0.0, 'zTopUm': 1.2, 'epsilonR': 4.0}, {'name': 'D2', 'zBottomUm': 1.2, 'zTopUm': 6.0, 'epsilonR': 3.0}])
    plain['layers'][2]['sheetResistanceOhmSq'] = 0.05                        # M2: a sheet resistance, M1: a conductivity
    tech = load_tech(plain)
    user = lambda **v: dict(v, sources=dict((k, 'user') for k in v))
    got = with_electrical(tech, _doc(M1=user(thicknessUm=0.5)))
    z = lambda t, name: (t.layer(name).zb, t.layer(name).zt)
    # M1 grows upwards from 1.0; the via, M2 and the dielectrics move with its top, the gaps stay
    assert z(got, 'M1') == (1.0, 1.5) and z(got, 'V1') == (1.5, 2.3) and z(got, 'M2') == (2.3, 2.7)
    assert [d[:2] for d in got.dielectrics] == [(0.0, 1.5), (1.5, 6.3)] and z(tech, 'M2') == (2.0, 2.4)
    assert abs(got.layer('M1').sheet_resistance() / tech.layer('M1').sheet_resistance() - 0.4) < 1e-12
    assert got.layer('M2').sheet_resistance() == 0.05
    thick = with_electrical(tech, _doc(M2=user(thicknessUm=0.8)))
    assert abs(thick.layer('M2').sheet_resistance() - 0.025) < 1e-15 and thick.layer('M1') is tech.layer('M1')
    assert with_electrical(tech, _doc(M2=user(thicknessUm=0.8, sheetResistanceOhmSq=0.04))).layer('M2').sheet_resistance() == 0.04
    # an absolute height moves that layer only; a thickness that nobody edited is the viewer's drawing, not data
    assert z(with_electrical(tech, _doc(M2=user(zBottomUm=1.8, zTopUm=2.2))), 'M2') == (1.8, 2.2)
    assert with_electrical(tech, _doc(M1={'thicknessUm': 0.9, 'zBottomUm': 5.0, 'sources': {'thicknessUm': 'assumed'}})) is tech
    # through a session: R and C are those of a technology file with these heights, and the first session keeps its own
    lay = synth.layout([synth.box('M1', 0, 0, 40, 1, 'A'), synth.box('M1', 0, 1.5, 40, 2.5, 'B'), synth.box('M2', 0, -1, 40, 2, 'C')],
                       [synth.pin('P', 'M1', 0, 0, 1, 1), synth.pin('Q', 'M1', 39, 0, 40, 1)])
    for p in lay['pins']:
        p['net'] = 'A'
    s = api.open_layout(lay, tech=plain)
    values = lambda x: (x.resistance('A', terminals=[{'pin': 'P'}, {'pin': 'Q'}])['R'], x.capacitance('A')['C_total'], x.capacitance('A', to='B')['C_to'])
    r0, c0, k0 = values(s)
    r1, c1, k1 = values(s.rc.with_electrical(_doc(M1=user(thicknessUm=0.5))))
    assert abs(r1 / r0 - 0.4) < 1e-9 and k1 > 1.3 * k0 and c1 > 1.1 * c0
    assert values(s) == (r0, c0, k0)
    file = json.loads(json.dumps(plain))
    for layer, zb, zt in zip(file['layers'], (1.0, 1.5, 2.3), (1.5, 2.3, 2.7)):
        layer['zBottomUm'], layer['zTopUm'] = zb, zt
    for d, zb, zt in zip(file['dielectrics'], (0.0, 1.5), (1.5, 6.3)):
        d['zBottomUm'], d['zTopUm'] = zb, zt
    want = values(api.open_layout(lay, tech=file))
    assert all(abs(a / b - 1) < 1e-9 for a, b in zip((r1, c1, k1), want)), ((r1, c1, k1), want)
    rows = dict((r['net'], r) for r in s.rc.with_electrical(_doc(M1=user(thicknessUm=0.5))).table('nets', wait=True)['rows'])
    assert abs(rows['A']['cTotalFF'] / want[1] - 1) < 1e-9 and abs(s.table('nets', wait=True)['rows'][0]['cTotalFF']) > 0


def test_heights_of_a_document_that_says_what_moved_along():
    """What the viewer's Technology window exports: the final heights, with ``derived`` for a layer that was pushed along."""
    tech = load_tech(synth.tech(dielectrics=[{'zBottomUm': 0.0, 'zTopUm': 1.2, 'epsilonR': 4.0}, {'zBottomUm': 1.2, 'zTopUm': 2.4, 'epsilonR': 3.0},
                                             {'zBottomUm': 2.4, 'zTopUm': 6.0, 'epsilonR': 4.2}]))
    z = lambda t, name: (t.layer(name).zb, t.layer(name).zt)
    row = lambda zb, zt, **sources: {'zBottomUm': zb, 'zTopUm': zt, 'thicknessUm': round(zt - zb, 9), 'sources': sources}
    # M1 thicker by 0.3, the rest pushed up
    got = with_electrical(tech, _doc(M1=row(1.0, 1.5, thicknessUm='user', zBottomUm='profile'), V1=row(1.5, 2.3, zBottomUm='derived'),
                                     M2=row(2.3, 2.7, thicknessUm='profile', zBottomUm='derived')))
    assert z(got, 'M1') == (1.0, 1.5) and z(got, 'V1') == (1.5, 2.3) and z(got, 'M2') == (2.3, 2.7)
    assert [d[:2] for d in got.dielectrics] == [(0.0, 1.5), (1.5, 2.7), (2.7, 6.3)]
    # M2 raised by 0.4 (the space below it), nothing above; the slab it lies in follows its faces, the via fills the space
    got = with_electrical(tech, _doc(M1=row(1.0, 1.2, thicknessUm='profile', zBottomUm='profile'), V1=row(1.2, 2.4, zBottomUm='profile', thicknessUm='derived'),
                                     M2=row(2.4, 2.8, thicknessUm='profile', zBottomUm='user')))
    assert z(got, 'M1') == (1.0, 1.2) and z(got, 'M2') == (2.4, 2.8)
    assert [d[:2] for d in got.dielectrics] == [(0.0, 1.2), (1.2, 2.8), (2.8, 6.4)]
    # both faces of the lowest wire lower: what is under it is squeezed, the substrate stays
    got = with_electrical(tech, _doc(M1=row(0.5, 0.7, zBottomUm='user'), M2=row(1.5, 1.9, zBottomUm='derived')))
    assert z(got, 'M1') == (0.5, 0.7) and [d[0] for d in got.dielectrics] == [0.0, 0.7, 1.9]


def test_edited_dielectrics_substrate_and_width_tables():
    plain = synth.tech(dielectrics=[{'name': 'D1', 'zBottomUm': 0.0, 'zTopUm': 1.2, 'epsilonR': 4.0}, {'name': 'D2', 'zBottomUm': 1.2, 'zTopUm': 6.0, 'epsilonR': 3.0}])
    lay = synth.layout([synth.box('M1', 0, 0, 40, 1, 'A'), synth.box('M1', 0, 1.5, 40, 2.5, 'B'), synth.box('M2', 0, -1, 40, 2, 'C')])
    s = api.open_layout(lay, tech=plain)
    c = lambda x: dict([('total', x.capacitance('A')['C_total'])] + [(r['net'], r['fF']) for r in x.capacitance('A')['byNet']])
    c0 = c(s)
    slabs = lambda k, **more: dict({'schema': 'vl3d.tech.v1', 'layers': [], 'dielectricsSource': 'user',
                                    'dielectrics': [dict(d, epsilonR=k * d['epsilonR']) for d in plain['dielectrics']]}, **more)
    # every permittivity 1.5 times as high: every capacitance too (the air on top of the slabs is far away)
    c1 = c(s.rc.with_electrical(slabs(1.5, backgroundEpsilonR=1.5, epsilonSources={'backgroundEpsilonR': 'user'})))
    assert set(c1) == set(c0) and all(abs(c1[k] / c0[k] - 1.5) < 1e-3 for k in c0), (c0, c1)
    # only what lies between M1 and M2: the coupling to M2 follows, the one to the substrate hardly
    between = [plain['dielectrics'][0], {'zBottomUm': 1.2, 'zTopUm': 2.0, 'epsilonR': 6.0}, {'zBottomUm': 2.0, 'zTopUm': 6.0, 'epsilonR': 3.0}]
    c2 = c(s.rc.with_electrical(slabs(1.0, dielectrics=between)))
    assert 1.6 < c2['C'] / c0['C'] < 2.1 and 0.8 < c2['substrate'] / c0['substrate'] < 1.15
    want = c(api.open_layout(lay, tech=dict(plain, dielectrics=between)))
    assert all(abs(c2[k] / want[k] - 1) < 1e-9 for k in want)
    # not the user's: the file has the word
    assert s.rc.with_electrical(slabs(1.5, dielectricsSource='profile')) is s.rc
    assert s.rc.with_electrical(slabs(1.0)) is s.rc
    # no slabs at all: one permittivity everywhere
    bare = api.open_layout(lay, tech=dict((k, v) for k, v in synth.tech().items() if k != 'dielectrics'))
    doc = {'layers': [], 'defaultEpsilonR': 2 * 3.9, 'epsilonSources': {'defaultEpsilonR': 'user'}}
    a, b = c(bare), c(bare.rc.with_electrical(doc))
    assert all(abs(b[k] / a[k] - 2.0) < 2e-3 for k in a), (a, b)
    assert bare.rc.with_electrical(dict(doc, epsilonSources={})) is bare.rc
    try:
        bare.rc.with_electrical(dict(doc, defaultEpsilonR=0.5))
        raise AssertionError('less than vacuum')
    except ProbeError as error:
        assert error.code == 'RCP-E1101'
    # the top of the substrate
    up = c(s.rc.with_electrical({'layers': [], 'substrate': {'zTopUm': 0.5, 'grounded': True}, 'substrateSources': {'zTopUm': 'user'}}))
    assert up['substrate'] > 1.4 * c0['substrate']


def test_an_edited_table_over_width_and_an_edited_contact():
    plain = synth.tech()
    plain['layers'][0].update(rhoVsWidth=[[0.1, 0.03], [1.0, 0.02]], rhoVsWidthSpacing={'widthsUm': [0.1, 1.0], 'spacingsUm': [0.1, 1.0], 'values': [0.036, 0.03, 0.02, 0.02]})
    plain['layers'][1]['resistancePerCutByLowerOhm'] = {'M1': 7.0}
    tech = load_tech(plain)
    assert tech.layer('V1').cut_resistance('M1') == 7.0 and tech.layer('V1').cut_resistance('M2') == 2.0
    got = with_electrical(tech, _doc(M1={'rhoVsWidth': [[0.1, 0.06], [1.0, 0.02]], 'sources': {'rhoVsWidth': 'user'}},
                                     V1={'resistancePerCutOhm': 3.0, 'sources': {'resistancePerCutOhm': 'user'}}))
    assert got.layer('M1').rho_table == [(0.1, 0.06), (1.0, 0.02)]
    assert abs(got.layer('M1').rho_ws.v - [[0.072, 0.06], [0.02, 0.02]]).max() < 1e-12              # a narrow space adds a fifth, as before
    assert got.layer('V1').cut_resistance('M1') == 3.0
    twice = with_electrical(tech, _doc(M1={'conductivitySPerM': 2.5e7, 'sources': {'conductivitySPerM': 'user'}}))        # 0.04 for wide lines
    factor = 0.04 / (1e6 / synth.SIGMA_CU)
    assert abs(twice.layer('M1').rho_ws.v[0, 0] / 0.036 - factor) < 1e-9


def test_http_table_with_tech_cancel_resume_and_export_as_shown():
    tablemod._MEMORY.clear()
    httpd = server.make_server('127.0.0.1', 0)
    th = threading.Thread(target=httpd.serve_forever)
    th.daemon = True
    th.start()

    def post(path, body):
        req = Request('http://127.0.0.1:%d%s' % (httpd.server_address[1], path), data=json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json'})
        with urlopen(req, timeout=60) as r:
            raw = r.read().decode()
            return json.loads(raw) if 'json' in r.headers['Content-Type'] else raw
    try:
        s = post('/session', {'layoutPath': LAYOUT, 'techPath': TECH})
        sid = s['sessionId']
        base = post('/table', {'sessionId': sid, 'wait': True})
        assert base['pendingR'] == 0 and base['pendingNets'] == 0
        tech = _doc(**dict((l['name'], {'sheetResistanceOhmSq': 3 * l['sheetResistanceOhmSq'], 'sources': {'sheetResistanceOhmSq': 'user'}})
                           for l in s['layers'] if l.get('sheetResistanceOhmSq')))
        more = post('/table', {'sessionId': sid, 'wait': True, 'tech': tech})
        pick = lambda t: next(r for r in t['rows'] if r['rPinToPinOhm'])
        assert pick(more)['rPinToPinOhm'] > pick(base)['rPinToPinOhm']
        # the export is the table on screen: options, filter and technology of the request
        csv = post('/export', {'sessionId': sid, 'kind': 'nets', 'format': 'csv', 'tech': tech, 'filter': {'search': 'OUT'},
                               'options': {'classes': {'power': ['OUT']}}})
        lines = csv.strip().splitlines()
        assert len(lines) == 2 and lines[1].startswith('OUT,power,')
        # a cancelled job is not started again by looking at the table, but by asking for it
        tablemod._MEMORY.clear()
        rc = httpd.service.session(sid).feature('rcprobe', None)
        state = rc.table_state({'accuracy': 'fine'})
        state.start().cancel()
        state.job.wait(60)
        state.comp_done.clear()
        halted = post('/table', {'sessionId': sid, 'options': {'accuracy': 'fine'}})
        assert halted['jobState'] == 'cancelled' and halted['pendingNets'] > 0
        assert post('/table', {'sessionId': sid, 'options': {'accuracy': 'fine'}})['jobState'] == 'cancelled'
        assert post('/table', {'sessionId': sid, 'options': {'accuracy': 'fine'}, 'resume': True})['jobState'] in ('running', 'done')
        state.job.wait(60)
        assert post('/table', {'sessionId': sid, 'options': {'accuracy': 'fine'}})['pendingNets'] == 0
    finally:
        httpd.shutdown()
        httpd.server_close()
