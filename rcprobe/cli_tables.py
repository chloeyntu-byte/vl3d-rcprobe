"""CLI additions: rcprobe table | compare | neighbours | netlist."""
from __future__ import print_function

import argparse
import io
import json
import os
import sys

from probecore.cliutil import open_session
from probecore.errors import ProbeError
from probecore.jsonutil import plain
from . import compare as comparing
from .advice import remarks
from .session import Session
from .table import renamed


def add_parsers(sub, common):
    p = sub.add_parser('table', help='parasitics table of all nets or of net-to-net couplings',
                       epilog='Resistance: rMaxOhm goes from the port of a net (without one: from its driver) to the farthest device end, through contacts and '
                              'poly; rMedianOhm is the middle one of all ends. rPinToPinOhm is between two labels, mostly metal, and often many times lower: '
                              'the two cannot be compared.')
    common(p, net=False)
    p.add_argument('--kind', choices=('nets', 'couplings', 'both'), default='nets')
    p.add_argument('-o', '--output', metavar='DIR', help='folder for nets.csv and / or couplings.csv with every row (for --kind both; what "compare" reads)')
    p.add_argument('--search', help='substring or glob on net names')
    p.add_argument('--sort', help='column, prefix - for descending (default: -cTotalFF / -fF)')
    p.add_argument('--page', type=int, default=0)
    p.add_argument('--page-size', type=int, default=100)
    p.add_argument('--format', choices=('table', 'csv'), default='table')
    p.add_argument('--no-r', action='store_true', help='without the resistance columns')
    p = sub.add_parser('compare', help='two versions of a layout net by net: changes of C, R and couplings')
    common(p, net=False)
    p.add_argument('other', metavar='B', help='the version to compare with: a layout, or the folder a "table -o" wrote (so can the first be)')
    p.add_argument('--top', type=int, default=20, help='nets shown, the largest change of C first')
    p.add_argument('-o', '--output', metavar='FILE', help='all nets as .csv or .json')
    p = sub.add_parser('neighbours', help='strongest coupling neighbours of a net, with locations')
    common(p)
    p.add_argument('--top', type=int, default=8)
    p = sub.add_parser('netlist', help='experimental: R and C of all nets as DSPF')
    common(p, net=False)
    p.add_argument('--ground', help='ground net (default: the largest one with a ground name)')
    p.add_argument('-o', '--output', help='file (default: standard output)')


def _to_files(args, session, opts):
    """Both tables, or the one asked for, into a folder: ``nets.csv``, ``couplings.csv``. The capacitances are worked out once."""
    if not os.path.isdir(args.output):
        os.makedirs(args.output)
    for kind in ('nets', 'couplings') if args.kind == 'both' else (args.kind,):
        path = os.path.join(args.output, kind + '.csv')
        text = session.export(kind, 'csv', options=opts, names=session.schematic)
        with io.open(path, 'w', encoding='utf-8', newline='') as handle:
            handle.write(text)
        print('%s: %d rows' % (path, text.count('\n') - 1))


def _remarks(session):
    """What the user should know about the numbers, on stderr: where names come from, what was assumed about devices and technology."""
    for text in session.notes + remarks(session):
        print('note: ' + text, file=sys.stderr)


def compare_versions(args):
    """``rcprobe compare A B``."""
    results, called = [], comparing.titles(args.layout, args.other)
    for path, title in zip((args.layout, args.other), called):
        if os.path.isdir(path) or path.lower().endswith('.csv'):
            results.append(comparing.of_files(path, title))
            continue
        session = open_session(argparse.Namespace(**dict(vars(args), layout=path)), Session)
        if not results:
            _remarks(session)
        results.append(comparing.of_session(session, title, session.schematic, keep=path is args.other, options={'accuracy': args.accuracy}))
        if path is not args.other:
            session.close()
    got = comparing.compare(results[0], results[1], None if args.output or args.json else args.top)
    if args.output:
        comparing.dump(got, args.output)
        got['nets'] = got['nets'][:args.top]
    if args.json:
        json.dump(got, sys.stdout, indent=1)
        sys.stdout.write('\n')
    else:
        print(comparing.text(got))


def run(args, session, indices):
    if args.cmd == 'table':
        opts = {'accuracy': args.accuracy, 'autoR': not args.no_r}
        _remarks(session)
        if args.output:
            _to_files(args, session, opts)
            return True
        if args.kind == 'both':
            raise ProbeError('RCP-E4001', 'both tables go into a folder: give one with -o')
        if args.format == 'csv':
            sys.stdout.write(session.export(args.kind, 'csv', options=opts, names=session.schematic))
            return True
        filt = {'search': args.search, 'names': session.schematic} if args.search else None
        sort = None
        if args.sort:
            sort = {'key': args.sort.lstrip('-'), 'desc': args.sort.startswith('-')}
        res = session.table(args.kind, args.page, args.page_size, sort, filt, options=opts, wait=True)
        if session.schematic:
            res['rows'] = [renamed(r, session.schematic) for r in res['rows']]
        if args.json:
            json.dump(res, sys.stdout, indent=1)
            sys.stdout.write('\n')
        elif args.kind == 'nets':
            print('%-28s %-8s %7s %10s %10s %10s %10s  %-20s %10s %10s  %s' % ('net', 'class', 'shapes', 'C_total', 'C_gnd', 'C_sub', 'C_coup', 'top aggressor', 'R_max', 'R_median',
                                                                             'R from -> to, or why there is none'))
            for r in res['rows']:
                ag = r.get('topAggressor') or {}
                print('%-28s %-8s %7d %10s %10s %10s %10s  %-20s %10s %10s  %s' % (
                    r['net'][-28:], r['netClass'], r['shapeCount'], _f(r['cTotalFF']), _f(r['cGroundFF']),
                    _f(r['cSubstrateFF']), _f(r['cCouplingFF']),
                    ('%s %.3g' % (ag['net'][-12:], ag['fF'])) if ag else '-', _f(r.get('rMaxOhm')), _f(r.get('rMedianOhm')),
                    '%s -> %s' % (r['rFrom'], r['rTo']) if r.get('rMaxOhm') is not None else r.get('rNote') or ''))
            print('%d nets (fF, ohm; estimate, not sign-off)' % res['total'])
        else:
            print('%-24s %-24s %10s %10s' % ('net A', 'net B', 'C (fF)', 'min gap'))
            for r in res['rows']:
                print('%-24s %-24s %10.4g %10s' % (r['netA'][-24:], r['netB'][-24:], r['fF'], _f(r['minSpacingUm'])))
            print('%d pairs' % res['total'])
        return True
    if args.cmd == 'neighbours':
        res = session.neighbours(net=args.net, indices=indices(args), top=args.top, accuracy=args.accuracy)
        if args.json:
            json.dump(plain(res), sys.stdout, indent=1)
            sys.stdout.write('\n')
        else:
            print('C_total = %.4f fF' % res['C_total'])
            for n in res['neighbours']:
                st = n['strongest']
                where = ''
                if st.get('b'):
                    where = 'shape %s (%s) <-> shape %s (%s) at (%.2f, %.2f): %.4g fF' % (
                        st['a']['shapeIndex'], st['a']['layer'], st['b']['shapeIndex'], st['b']['layer'],
                        st['a']['at']['x'], st['a']['at']['y'], st['fF'])
                print('  %-24s %9.4f fF  gap %s um  %s' % (n['net'][:24], n['fF'], _f(n['minSpacingUm']), where))
            print('%d of %d neighbours; shares and mechanisms: --json' % (len(res['neighbours']), res['neighbourCount']))
        return True
    if args.cmd == 'netlist':
        text = session.rc.netlist(accuracy=args.accuracy, ground=args.ground)
        if args.output:
            with open(args.output, 'w') as handle:
                handle.write(text)
        else:
            sys.stdout.write(text)
        return True
    return False


def _f(v):
    return '-' if v is None else '%.4g' % v
