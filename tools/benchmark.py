#!/usr/bin/env python3
"""Compare RCprobe with reference extractions: one command for any number of designs.

    benchmark.py designs.json [--only NAME ...] [--out DIR] [--net PATTERN] [--skip-r] [--accuracy coarse]

``designs.json``: ``{"designs": [{"name", "layout", "tech", "dspf", "ground": "VSS", "labels", "options", ...}]}``; paths are
relative to the file. Optional per design:

* ``pins: true``       R from every port to the device contacts of its net (needs device interiors in the layout);
* ``skip: [glob]``     nets left out of the statistics, with the reason in ``skipReason`` (they are still printed);
* ``baseline``         an earlier ``<name>.json`` of this tool: errors before and after side by side.

Nets are matched by position: every reference node with coordinates votes for the conductor under it. The reference ground
node collects every net's capacitance to the substrate and to the ground wiring, so

* a signal net's "to ground" is ``C to the ground net + C to the substrate``,
* the ground net itself is compared as the **sum of these over all other nets** (its own outline is a different quantity).

For every net the tool prints both totals and writes, to ``DIR/<name>.json``, what the difference consists of: reference and
RCprobe value per other net, and RCprobe's split by mechanism and by layer pair. ``--net`` prints that split.
"""
from __future__ import division

import argparse
import collections
import fnmatch
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dspf import Dspf  # noqa: E402
from rcprobe import api, cap  # noqa: E402
from rcprobe.errors import RcProbeError  # noqa: E402


def stats(errs):
    e = np.abs(np.asarray(errs, float))
    if not len(e):
        return {'n': 0}
    return {'n': int(len(e)), 'median': float(np.median(e)), 'p90': float(np.percentile(e, 90)), 'max': float(e.max()),
            'within15': float((e <= 0.15).mean()), 'within20': float((e <= 0.2).mean()), 'mean': float(np.mean(errs))}


def show(name, s):
    if not s['n']:
        return '%-10s none' % name
    return '%-10s n=%3d  median %5.1f%%  P90 %5.1f%%  max %5.1f%%  within 15%%: %3.0f%%  mean %+5.1f%%' % (
        name, s['n'], 100 * s['median'], 100 * s['p90'], 100 * s['max'], 100 * s['within15'], 100 * s['mean'])


def match(ix, ref):
    """{reference net: net here}: most votes first, one to one."""
    votes = {}
    for net, nodes in ref.nodes_of().items():
        pts = [ref.node_xy[n] for n in nodes if n in ref.node_xy]
        count = collections.Counter()
        for hits in ix.comps_at(pts):
            for comp in set(c for c, _ in hits):
                count[ix.comp_name[comp]] += 1
        votes[net] = count
    out, taken = {}, set()
    for v, net, ours in sorted(((v, net, ours) for net, c in votes.items() for ours, v in c.items()), key=lambda t: (-t[0], t[1], t[2])):
        if net not in out and ours not in taken:
            out[net] = ours
            taken.add(ours)
    for net in votes:                                      # nodes without coordinates: the same name
        if net not in out and net in ix.net_comps and net not in taken:
            out[net] = net
    return out


def totals(ix, agg):
    """Per net of the layout: {'by': {net | 'substrate': fF}, 'mech', 'pairs'}."""
    out = {}
    for net, comps in ix.net_comps.items():
        by, mech, pairs = collections.defaultdict(float), collections.defaultdict(float), collections.defaultdict(float)
        for c in comps:
            for key, o in agg[c]['owners'].items():
                by['substrate' if key == 'substrate' else ix.comp_name[int(key)]] += o['fF']
                for k, v in o['mech'].items():
                    mech[k] += v
                for k, v in o['pairs'].items():
                    pairs[k] += v
        out[net] = {'by': dict(by), 'mech': dict(mech), 'pairs': dict(pairs)}
    return out


def run_c(session, ref, names, design, accuracy):
    ix = session.net_ix
    t = time.time()
    ours = totals(ix, cap.aggregate(ix, accuracy))
    seconds = time.time() - t
    ground = design.get('ground', 'VSS')
    mine = names.get(ground)
    back = dict((v, k) for k, v in names.items())
    tot, pair = ref.cap_summary()
    to_ground = lambda net: ours[net]['by'].get('substrate', 0.0) + (ours[net]['by'].get(mine, 0.0) if mine else 0.0)
    rows = []
    for net in ref.nets:
        row = {'net': net, 'ours': names.get(net), 'ref': tot.get(net, 0.0), 'refGround': pair[net].get(ground, 0.0)}
        rows.append(row)
        if row['ours'] is None:
            row['error'] = 'no conductor here under any node of this net'
            continue
        o = ours[row['ours']]
        if net == ground:
            row['kind'] = 'ground node'
            row['own'] = sum(o['by'].values())
            row['value'] = sum(to_ground(n) for n in ours if n != mine)
        else:
            row['value'] = sum(o['by'].values())
            row['ground'] = to_ground(row['ours'])
            if row['refGround']:
                row['errGround'] = row['ground'] / row['refGround'] - 1
        if row['ref']:
            row['err'] = row['value'] / row['ref'] - 1
        row['mechanisms'] = o['mech']
        row['layerPairs'] = sorted(o['pairs'].items(), key=lambda kv: -abs(kv[1]))[:12]
        there = dict((names.get(k, k) if k != ground else 'ground', v) for k, v in pair[net].items())
        here = collections.defaultdict(float)
        for k, v in o['by'].items():
            here['ground' if k in ('substrate', mine) else k] += v
        row['partners'] = sorted(([back.get(k, k), here.get(k, 0.0), there.get(k, 0.0)] for k in set(here) | set(there)),
                                 key=lambda r: -max(abs(r[1]), abs(r[2])))[:12]
        row['skip'] = any(fnmatch.fnmatchcase(net, p) for p in design.get('skip', []))
    return rows, seconds


def run_r(session, ref, names, design, accuracy, most):
    """Resistance from the ports to the device pins."""
    rows = []
    ix = session.net_ix
    gates = ix.R[np.nonzero(ix.r_gate & ~ix.shape_ideal[ix.r_shape])[0]]

    def channel(x, y):
        """The gate region whose edge the pin of a source or drain is on: all along it the current goes into the channel."""
        away = np.maximum(np.maximum(gates[:, 0] - x, x - gates[:, 2]), 0.0) + np.maximum(np.maximum(gates[:, 1] - y, y - gates[:, 3]), 0.0)
        return [float(v) for v in gates[int(np.argmin(away))] + np.array([-0.01, -0.01, 0.01, 0.01])] if len(gates) and away.min() < 0.05 else None
    for net, (px, py) in ref.ports.items():
        if names.get(net) is None or net == design.get('ground', 'VSS'):
            continue
        known = set(p['name'] for p in session.pins(names[net]))
        # not the bulk of a transistor: the well between it and its contact is no conductor of the layout
        pins = [p for p in ref.inst_pins.get(net, []) if p[0].rpartition(':')[2].lower() != 'b']
        for node, x, y in pins[:most]:
            row = {'net': net, 'to': node, 'ref': ref.resistance(net, net, node)}
            rows.append(row)
            starts = ([{'pin': net}] if net in known else []) + [{'point': [px, py], 'tolerance': 2.0}]
            # a transistor drawn in the open: its source and drain are points of the diffusion, its gate is inside it
            pin = node.rpartition(':')[2].lower()
            inside = [l.name for l in session.ix.layers if l.kind == 'diffusion'] if pin in ('s', 'd') else []
            along = channel(x, y) if inside else None
            ends = [{'device': [x, y]}] + [{'box': along, 'layer': name} for name in inside if along] + [{'point': [x, y], 'layer': name, 'tolerance': 1.5} for name in inside] + \
                ([] if pin == 'g' else [{'point': [x, y], 'tolerance': 1.5}])
            for a in starts:
                for b in ends:
                    if 'value' in row:
                        continue
                    try:
                        res = session.resistance(net=names[net], terminals=[a, b], accuracy=accuracy, maps=False)
                    except RcProbeError as error:
                        row['error'] = str(error)
                        continue
                    row.pop('error', None)
                    row['value'] = res['R']
                    row['shares'] = [(r['layer'], round(r['share'], 3)) for r in res['byLayer'][:3] + res['byVia'][:3]]
            if row.get('value') is not None and row['ref']:
                row['err'] = row['value'] / row['ref'] - 1
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('designs')
    ap.add_argument('--only', nargs='*')
    ap.add_argument('--out')
    ap.add_argument('--net', help='print the split of the nets matching this pattern')
    ap.add_argument('--skip-r', action='store_true')
    ap.add_argument('--skip-c', action='store_true')
    ap.add_argument('--accuracy', default='coarse')
    ap.add_argument('--max-pins', type=int, default=3)
    args = ap.parse_args()
    home = os.path.dirname(os.path.abspath(args.designs))
    here = lambda p: p if not isinstance(p, str) else os.path.join(home, p)
    overall = []
    for design in json.load(open(args.designs))['designs']:
        if args.only and design['name'] not in args.only:
            continue
        opts = design.get('options') or {}
        opts = json.load(open(here(opts))) if isinstance(opts, str) else opts
        t = time.time()
        s = api.open_layout(here(design['layout']), tech=here(design['tech']), labels=here(design.get('labels')), options=opts)
        opened = time.time() - t
        ref = Dspf(here(design['dspf']), ground=design.get('ground', 'VSS'))
        names = match(s.net_ix, ref)
        rows, seconds = ([], 0.0) if args.skip_c else run_c(s, ref, names, design, args.accuracy)
        print('\n=== %s: %d shapes, open %.1f s, all capacitances %.1f s' % (design['name'], s.layout.n_shapes, opened, seconds))
        before = {}
        if design.get('baseline') and os.path.isfile(here(design['baseline'])):
            before = dict((r['net'], r.get('err')) for r in json.load(open(here(design['baseline'])))['C'])
        for r in rows:
            if 'value' not in r:
                print('%-26s %s' % (r['net'], r['error']))
                continue
            old = before.get(r['net'])
            print('%-26s %-26s C %9.3f / %9.3f %+6.1f%%%s   ground %8.3f / %8.3f%s' % (
                r['net'], r['ours'][-26:], r['value'], r['ref'], 100 * r.get('err', 0), '' if old is None else ' (was %+.1f%%)' % (100 * old),
                r.get('ground', 0.0), r['refGround'], '  [not counted]' if r.get('skip') else '  [%s; own outline %.1f]' % (r['kind'], r['own']) if 'kind' in r else ''))
            if args.net and fnmatch.fnmatch(r['net'], args.net):
                print('    mechanisms  ' + '  '.join('%s %.3f' % kv for kv in r['mechanisms'].items()))
                print('    layers      ' + '  '.join('%s %.3f' % tuple(kv) for kv in r['layerPairs']))
                print('    partners    ' + '  '.join('%s %.3f/%.3f' % tuple(p) for p in r['partners']))
        rrows = [] if args.skip_r or not design.get('pins') else run_r(s, ref, names, design, args.accuracy, args.max_pins)
        for r in rrows:
            print('R %-14s %-30s %9.4f / %9s %s' % (r['net'], r['to'], r.get('value') or float('nan'), '-' if r['ref'] is None else '%.4f' % r['ref'],
                                                   r.get('error', '%+.1f%%' % (100 * r.get('err', 0)))))
        good = [r for r in rows if 'err' in r and not r.get('skip')]
        summary = {'C': stats([r['err'] for r in good]), 'Cground': stats([r['errGround'] for r in good if 'errGround' in r]),
                   'R': stats([r['err'] for r in rrows if 'err' in r]), 'openSeconds': opened, 'cSeconds': seconds}
        print(show('C total', summary['C']))
        print(show('C ground', summary['Cground']))
        print(show('R', summary['R']))
        overall.append((design['name'], summary))
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            with open(os.path.join(args.out, design['name'] + '.json'), 'w') as handle:
                json.dump({'design': design['name'], 'mapping': names, 'C': rows, 'R': rrows, 'summary': summary}, handle, indent=1)
    print('\n%-18s %28s   %28s' % ('', 'C total (median, <15%, max)', 'R (median, <15%, max)'))
    for name, s in overall:
        cell = lambda v: '%5.1f%% %4.0f%% %6.1f%%  n=%-3d' % (100 * v['median'], 100 * v['within15'], 100 * v['max'], v['n']) if v['n'] else '-'
        print('%-18s %28s   %28s' % (name, cell(s['C']), cell(s['R'])))


if __name__ == '__main__':
    main()
