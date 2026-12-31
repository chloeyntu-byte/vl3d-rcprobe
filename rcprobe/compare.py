"""Two versions of a layout, net by net: what the change did to capacitance, resistance and couplings.

A result is a layout (extracted here) or the folder an earlier ``rcprobe table -o`` wrote. Nets are paired by name. A net without one, whose number says
nothing about it, is the one that lies in the same place: a few points of its largest shapes are looked up in the other layout.
"""
from __future__ import division

import collections
import csv
import json
import os

import numpy as np

from probecore.errors import ProbeError
from probecore.jsonutil import plain

LEAST = 0.005                       # fF: less is no change
NEAR = 0.5                          # um: a net without a name that was moved is looked for this far away
POINTS = 5                          # places per net that are looked up
FIELDS = ('cTotalFF', 'cGroundFF', 'cSubstrateFF', 'cCouplingFF', 'rMaxOhm', 'rMedianOhm')


class Result(object):
    """``nets[name] = row`` and ``couplings[(a, b)] = fF`` with a < b; ``places[name] = [(layer, x, y)]`` for nets without a name."""

    def __init__(self, title):
        self.title, self.nets, self.couplings, self.places, self.session = title, collections.OrderedDict(), {}, {}, None


def titles(a, b):
    """What tells two paths apart: ``v1/top.gds``, ``v2/top.gds`` -> ``v1``, ``v2``."""
    x, y = [os.path.abspath(p).split(os.sep) for p in (a, b)]
    while len(x) > 1 and len(y) > 1 and x[-1] == y[-1]:
        x, y = x[:-1], y[:-1]
    while len(x) > 1 and len(y) > 1 and x[0] == y[0]:
        x, y = x[1:], y[1:]
    return '/'.join(x), '/'.join(y)


def of_session(session, title, names=None, keep=False, options=None):
    """The result of a layout session. ``names``: layout net -> schematic name. ``keep``: it is going to be asked where nets lie."""
    out, ix = Result(title), session.net_ix
    state = session.table_state(options or {})
    state.start(final=True)
    state.wait()
    state.failed()
    called = lambda net: (names or {}).get(net, net)
    for row in state.net_rows():
        out.nets[called(row['net'])] = dict(row, layoutNet=row['net'], named=bool(row['named'] or row['net'] in (names or {})))
        if not out.nets[called(row['net'])]['named']:
            ids = ix.comp_rects(ix.net_comps[row['net']])
            ids = ids[np.array([l.is_conductor for l in ix.layers])[ix.r_layer[ids]]]
            r = ix.R[ids]
            best = ids[np.argsort(-(r[:, 2] - r[:, 0]) * (r[:, 3] - r[:, 1]), kind='mergesort')[:POINTS]]
            out.places[row['net']] = [(ix.layers[int(ix.r_layer[k])].name, 0.5 * float(ix.R[k, 0] + ix.R[k, 2]), 0.5 * float(ix.R[k, 1] + ix.R[k, 3])) for k in best]
    for row in state.coupling_rows():
        a, b = sorted((called(row['netA']), called(row['netB'])))
        out.couplings[(a, b)] = row['fF']
    if keep:
        out.session = session
    return out


def of_files(path, title=None):
    """The result in a folder written by ``rcprobe table --kind both -o``, or in a ``nets.csv`` alone."""
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    nets = os.path.join(path, 'nets.csv') if os.path.isdir(path) else path
    if not os.path.isfile(nets):
        raise ProbeError('RCP-E1001', 'no nets.csv in %s' % os.path.basename(path.rstrip('/')))
    out, number = Result(title or os.path.basename(path.rstrip('/'))), lambda v: float(v) if v not in (None, '') else None
    with open(nets, newline='') as handle:
        for row in csv.DictReader(handle):
            name = row['net']
            out.nets[name] = dict(row, named=not name.startswith('_s'), **dict((k, number(row.get(k))) for k in FIELDS))
    pairs = os.path.join(folder, 'couplings.csv')
    if os.path.isfile(pairs):
        with open(pairs, newline='') as handle:
            for row in csv.DictReader(handle):
                out.couplings[tuple(sorted((row['netA'], row['netB'])))] = float(row['fF'])
    return out


def pair(a, b):
    """``{net of a: net of b}``: by name, those without one by where they lie."""
    upper = dict((n.upper(), n) for n, r in b.nets.items() if r['named'])
    out = dict((n, upper[n.upper()]) for n, r in a.nets.items() if r['named'] and n.upper() in upper)
    open_ = [n for n in a.nets if n not in out and n in a.places]
    if b.session is None or not open_:
        taken = set(out.values())
        out.update((n, n) for n in a.nets if n not in out and n in b.nets and n not in taken and (b.session is not None or not a.places))
        return out
    ix = b.session.net_ix
    back = dict((r['layoutNet'], n) for n, r in b.nets.items())
    taken = set(out.values())
    for tol in (1e-3, NEAR):                                 # in the same place, then: what has been moved a little
        spots = [(n, p) for n in open_ if n not in out for p in a.places[n]]
        votes = collections.defaultdict(collections.Counter)
        for (net, (layer, _, _)), hits in zip(spots, ix.comps_at([p[1:] for _, p in spots], tol=tol) if spots else ()):
            for name in set(back.get(ix.comp_name[comp]) for comp, name in hits if name == layer) - taken - {None}:
                votes[net][name] += 1
        for net in sorted(votes, key=lambda n: (-max(votes[n].values()), n)):
            for name, _ in votes[net].most_common():
                if name not in taken:
                    out[net] = name
                    taken.add(name)
                    break
    return out


def compare(a, b, top=20, couplings=3, least_ff=0.1):
    """``{'nets', 'summary', 'onlyA', 'onlyB'}``: a row per pair of nets, the largest change of capacitance first."""
    same = pair(a, b)
    back = dict((v, k) for k, v in same.items())
    of_net = collections.defaultdict(dict)
    for (p, q), value in a.couplings.items():
        for x, y in ((p, q), (q, p)):
            if x in same:
                of_net[x].setdefault(same.get(y, y), [0.0, 0.0])[0] += value
    for (p, q), value in b.couplings.items():
        for x, y in ((p, q), (q, p)):
            if x in back:
                of_net[back[x]].setdefault(y, [0.0, 0.0])[1] += value
    rows = []
    for net, other in same.items():
        x, y = a.nets[net], b.nets[other]
        row = {'net': net, 'netB': other}
        for key in FIELDS:
            u, v = x.get(key), y.get(key)
            row[key] = {'a': u, 'b': v, 'delta': v - u if u is not None and v is not None else None, 'relative': v / u - 1.0 if u and v is not None else None}
        row['rEnds'] = {'a': [x.get('rFrom'), x.get('rTo')], 'b': [y.get('rFrom'), y.get('rTo')]}
        moved = sorted(((v - u, n, u, v) for n, (u, v) in of_net[net].items()), key=lambda m: (-abs(m[0]), m[1]))
        row['couplings'] = [{'net': n, 'a': u, 'b': v, 'delta': d} for d, n, u, v in moved[:couplings] if abs(d) >= LEAST]
        rows.append(row)
    rows.sort(key=lambda r: (-abs(r['cTotalFF']['delta'] or 0.0), r['net']))
    known = [r for r in rows if (r['cTotalFF']['a'] or 0.0) > least_ff and r['cTotalFF']['relative'] is not None]
    share = np.array([r['cTotalFF']['relative'] for r in known])
    ohms = np.array([r['rMaxOhm']['relative'] for r in rows if r['rMaxOhm']['relative'] is not None])
    middle = lambda v: float(np.median(v)) if len(v) else None
    summary = {'a': a.title, 'b': b.title, 'netsA': len(a.nets), 'netsB': len(b.nets), 'paired': len(rows), 'cMedian': middle(share), 'cMedianAbs': middle(np.abs(share)),
               'rMedian': middle(ohms), 'rMedianAbs': middle(np.abs(ohms)), 'withR': int(len(ohms)), 'cTotalA': float(sum(r['cTotalFF']['a'] or 0.0 for r in rows)),
               'cTotalB': float(sum(r['cTotalFF']['b'] or 0.0 for r in rows))}
    return plain({'schema': 'rcprobe.compare.v1', 'summary': summary, 'nets': rows if top is None else rows[:top], 'total': len(rows),
                  'onlyA': sorted(n for n in a.nets if n not in same), 'onlyB': sorted(n for n in b.nets if n not in back)})


def text(result):
    s, per = result['summary'], lambda v: '-' if v is None else '%+.1f%%' % (100.0 * v)
    out = ['A = %s, B = %s: %d nets in both (of %d and %d)' % (s['a'], s['b'], s['paired'], s['netsA'], s['netsB']),
           'C total: median change %s, median of the sizes %s; R max: %s, %s over %d nets' % (per(s['cMedian']), per(s['cMedianAbs']).lstrip('+'), per(s['rMedian']), per(s['rMedianAbs']).lstrip('+'), s['withR']),
           '%-30s %10s %10s %9s %8s   %9s %9s %8s   %s' % ('net', 'C A (fF)', 'C B (fF)', 'change', '', 'R A (ohm)', 'R B (ohm)', '', 'couplings that moved most (fF)')]
    f = lambda v: '-' if v is None else '%.4g' % v
    moved = lambda r: abs(r['cTotalFF']['delta'] or 0.0) >= LEAST or abs(r['rMaxOhm']['relative'] or 0.0) >= 1e-3 or r['couplings']
    shown = [r for r in result['nets'] if moved(r)]
    if not shown:
        out[2:] = ['no net has changed']
    for r in shown:
        c, o = r['cTotalFF'], r['rMaxOhm']
        out.append('%-30s %10s %10s %9s %8s   %9s %9s %8s   %s' % (r['net'][-30:], f(c['a']), f(c['b']), '-' if c['delta'] is None else '%+.3g' % c['delta'], per(c['relative']), f(o['a']), f(o['b']), per(o['relative']),
                                                               ', '.join('%s %+.3g' % (m['net'][-18:], m['delta']) for m in r['couplings'])))
    if result['total'] > len(result['nets']) and len(shown) == len(result['nets']):
        out.append('... %d more nets (--top, or -o FILE for all)' % (result['total'] - len(result['nets'])))
    for key, name in (('onlyA', 'A'), ('onlyB', 'B')):
        if result[key]:
            out.append('only in %s: %s%s' % (name, ', '.join(result[key][:8]), ' ... %d nets' % len(result[key]) if len(result[key]) > 8 else ''))
    return '\n'.join(out)


def write_csv(result, handle):
    w = csv.writer(handle)
    w.writerow(['net', 'netB'] + [n for k in FIELDS for n in (k + ' A', k + ' B', k + ' change')] + ['couplings'])
    cell = lambda v: '' if v is None else v
    for r in result['nets']:
        w.writerow([r['net'], r['netB']] + [cell(r[k][x]) for k in FIELDS for x in ('a', 'b', 'delta')] + [';'.join('%s:%+.6g' % (m['net'], m['delta']) for m in r['couplings'])])


def dump(result, path):
    """All of it as CSV, or as JSON when the file is called so."""
    with open(path, 'w', newline='') as handle:
        if str(path).endswith('.json'):
            json.dump(result, handle, indent=1)
        else:
            write_csv(result, handle)
