"""Random layouts and random edits of them, for tests of an index that follows an edited layout."""
import copy

from tests import synth


def _tech():
    t = synth.tech()
    t['layers'] += [
        {'name': 'OD', 'kind': 'diffusion', 'zBottomUm': 0.0, 'zTopUm': 0.1, 'sheetResistanceOhmSq': 10.0, 'cutBy': ['PO']},
        {'name': 'PO', 'kind': 'poly', 'zBottomUm': 0.1, 'zTopUm': 0.3, 'sheetResistanceOhmSq': 10.0, 'cutBy': ['RES']},
        {'name': 'RES', 'kind': 'marker'},
        {'name': 'CO', 'kind': 'contact', 'lowerLayer': ['OD', 'PO'], 'upperLayer': 'M1', 'resistancePerCutOhm': 20.0,
         'zBottomUm': 0.3, 'zTopUm': 1.0}]
    return t


def _shape(rnd):
    """A random shape on a 20 x 20 um field; some are L-shaped polygons, some named, some inside a device cell."""
    layer = rnd.choice(['M1'] * 4 + ['M2'] * 4 + ['V1'] * 3 + ['CO'] * 2 + ['OD', 'PO', 'PO', 'RES'])
    x, y = rnd.randint(0, 190) / 10.0, rnd.randint(0, 190) / 10.0
    small = layer in ('V1', 'CO')
    w, h = (0.3, 0.3) if small else rnd.choice([(rnd.randint(5, 60) / 10.0, 0.4), (0.4, rnd.randint(5, 60) / 10.0), (2.0, 2.0)])
    path = rnd.choice(['TOP', 'TOP', 'TOP', 'TOP/D1', 'TOP/D1/X', 'TOP/B2'])
    net = rnd.choice(['', '', '', '', 'A', 'B'])
    if not small and rnd.random() < 0.15:
        s = synth.poly(layer, [(x, y), (x + 3, y), (x + 3, y + 1), (x + 1, y + 1), (x + 1, y + 3), (x, y + 3)], net)
        s['hierPath'] = path
        return s
    return synth.box(layer, x, y, x + w, y + h, net, path=path)


def _layout(rnd, n):
    lay = synth.layout([_shape(rnd) for _ in range(n)], [synth.pin('P', 'M2', 3, 3, 5, 5), synth.pin('Q', 'M1', 10, 10, 14, 14)])
    for k, s in enumerate(lay['shapes']):
        s['id'] = k
    lay['instances'] = [{'hierPath': 'TOP/D1', 'master': {'cell': 'dev'}}, {'hierPath': 'TOP/B2', 'master': {'cell': 'blk'}}]
    lay['deviceScopes'] = {'TOP/D1': {'kind': 'mos'}}
    return lay


def _edit(rnd, lay, kinds=('new', 'drop', 'replace', 'swap')):
    out = copy.deepcopy(lay)
    for _ in range(rnd.randint(1, 3)):
        k = rnd.randrange(len(out['shapes']))
        what = rnd.choice(kinds)
        if what == 'new':
            out['shapes'].insert(k, _shape(rnd))
        elif what == 'drop':
            del out['shapes'][k]
        elif what == 'replace':
            out['shapes'][k] = _shape(rnd)
        else:
            j = rnd.randrange(len(out['shapes']))
            out['shapes'][k], out['shapes'][j] = out['shapes'][j], out['shapes'][k]
    if out['pins'] and rnd.random() < 0.2:
        out['pins'].pop()
    if rnd.random() < 0.1:
        out['deviceScopes'] = {}
    for k, s in enumerate(out['shapes']):
        s['id'] = k
    return out
