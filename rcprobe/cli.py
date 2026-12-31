"""Command line: rcprobe {info,nets,r,c,summary,serve,tech,doctor}."""
from __future__ import print_function

import argparse
import json
import sys

from probecore.aliases import aliases
from probecore.cli import add_doctor_parser, add_tech_parsers, run_tech
from probecore.cliutil import emit as _out
from probecore.cliutil import (add_layout_arguments, default_port, open_session, parse_terminal, report_error,
                               shape_indices, watched)
from probecore.errors import ProbeError
from . import __version__


def _session(args):
    from .session import Session
    return open_session(args, Session)


def _print_r(res):
    print('R = %.6g ohm   (%s)' % (res['R'], ' -> '.join(t['label'] for t in res['terminals'])))
    if res.get('R_ac') is not None:
        print('R_ac(%.3g Hz) = %.6g ohm  [approximate]' % (res['acFrequencyHz'], res['R_ac']))
    for row in res['byLayer'][:6]:
        print('  layer %-8s %8.4f ohm  %5.1f%%' % (row['layer'], row['ohm'], 100 * row['share']))
    for row in res['byVia'][:6]:
        print('  via   %-8s %8.4f ohm  %5.1f%%  (%d arrays, %d cuts)' % (row['layer'], row['ohm'], 100 * row['share'],
                                                                         row['groups'], row['cuts']))
    print('  bottlenecks:')
    for h in res['bottlenecks'][:5]:
        bb = h['bbox']
        print('   %-5s %-6s %8.4f ohm %5.1f%%  at (%.2f,%.2f)-(%.2f,%.2f)' % (
            h['type'], h['layer'], h['ohm'], 100 * h['share'], bb[0], bb[1], bb[2], bb[3]))
    if res.get('matrix'):
        print('  resistance matrix (ohm):')
        for row in res['matrix']:
            print('   ' + ' '.join('%9.4f' % v for v in row))
    print('  mesh %d cells, solver %s, %.3f s' % (res['mesh']['cells'], res['mesh']['solver'],
                                                   res['timing']['totalSeconds']))


def _print_c(res):
    print('C_total = %.4f fF   (devices: %s; estimate, not sign-off)' % (res['C_total'], res['devices']['mode']))
    if res.get('to'):
        for p in res['toPairs']:
            print('C to %s = %.4f fF' % (p['net'], p['fF']))
    print('  sums to C_total:')
    for row in res['byNet'][:8]:
        print('  to %-24s %9.4f fF  %5.1f%%' % (row['net'], row['fF'], 100 * row['share']))
    print('  by layer pair / mechanism:')
    for row in res['byLayerPair'][:8]:
        print('   %-6s -> %-10s %-8s %9.4f fF' % (row['layer'], row['other'], row['mechanism'], row['fF']))
    print('  %.3f s' % res['timing']['totalSeconds'])


def main(argv=None):
    ap = argparse.ArgumentParser(prog='rcprobe', description='Lightweight RC estimation on layout JSON '
                                                            '(engineering estimate, not sign-off).')
    ap.add_argument('--version', action='version', version=__version__)
    sub = ap.add_subparsers(dest='cmd')

    def common(p, net=True):
        add_layout_arguments(p)
        if net:
            p.add_argument('net', nargs='?', help='net name (or use --indices)')
            p.add_argument('--indices', help='comma-separated shape indices forming the conductor')
        p.add_argument('--accuracy', choices=('coarse', 'fine'), default='coarse')
        p.add_argument('--json', action='store_true', help='machine-readable output')

    common(sub.add_parser('info', help='technology / index summary'), net=False)
    p = sub.add_parser('nets', help='list nets')
    common(p, net=False)
    p.add_argument('--named', action='store_true')
    p = sub.add_parser('r', help='resistance between terminals')
    common(p)
    p.add_argument('--from', dest='frm', help='terminal (pin:N, shape:I, point:X,Y[@L], box:..., device:X,Y)')
    p.add_argument('--to', dest='to', action='append', help='terminal (repeatable for a port matrix)')
    p.add_argument('--freq', type=float, help='frequency (Hz) for the skin-effect R_ac estimate')
    p = sub.add_parser('c', help='capacitance of a net')
    common(p)
    p.add_argument('--to', action='append', help='reference net(s), e.g. VSS or substrate')
    p.add_argument('--substrate-net', help='report substrate capacitance as this net (e.g. VSS)')
    p.add_argument('--merge-substrate', action='store_true',
                   help='merge substrate capacitance into the ground net (the first --to, else VSS/GND)')
    p = sub.add_parser('summary', help='net summary (geometry, C, R between pins)')
    common(p)
    from . import cli_tables
    cli_tables.add_parsers(sub, common)
    p = sub.add_parser('serve', help='HTTP service on loopback')
    p.add_argument('--port', type=int, default=default_port(),
                   help='TCP port (default RCPROBE_PORT or 5188; 0 = any free port, printed on start)')
    p.add_argument('--host', default='127.0.0.1')
    from . import ui as _ui
    _ui.add_parser(sub)
    add_tech_parsers(sub)
    add_doctor_parser(sub)
    args = ap.parse_args(argv)
    try:
        if args.cmd == 'tech':
            return run_tech(args, ap)
        if args.cmd == 'doctor':
            from .doctor import doctor, format_doctor
            rep = doctor(port=args.port, viewer=args.viewer)
            _out(args, rep, lambda r: print(format_doctor(r)))
            return 0 if rep['ok'] else 1
        if args.cmd == 'serve':
            from .server import serve
            serve(args.host, args.port)
            return 0
        if args.cmd == 'ui':
            return _ui.run(args)
        if args.cmd is None:
            ap.print_help()
            return 2
        with watched():
            return _ask(args)
    except ProbeError as error:
        return report_error(args, error)


def _ask(args):
    from . import cli_tables
    if args.cmd == 'compare':
        cli_tables.compare_versions(args)
        return 0
    s = _session(args)
    if s.schematic and getattr(args, 'net', None):
        args.net = aliases(s).resolve(args.net)
    if cli_tables.run(args, s, shape_indices):
        return 0
    if args.cmd == 'info':
        _out(args, s.info(), lambda r: print(json.dumps(r, indent=1, default=float)))
    elif args.cmd == 'nets':
        rows = s.nets(named_only=args.named)
        _out(args, {'nets': rows}, lambda r: [print('%-28s %6d shapes  pins=%s' % (
            x['name'], x['shapes'], ','.join(x['pins'][:6]))) for x in r['nets']])
    elif args.cmd == 'r':
        terms = []
        if args.frm:
            terms.append(parse_terminal(args.frm))
        for t in args.to or []:
            terms.append(parse_terminal(t))
        res = s.resistance(net=args.net, indices=shape_indices(args), terminals=terms, accuracy=args.accuracy,
                           freq_hz=args.freq, maps=args.json)
        _out(args, res, _print_r)
    elif args.cmd == 'c':
        to = args.to
        if args.merge_substrate and not args.substrate_net:
            names = [r['name'] for r in s.nets()]
            ground = (to or [None])[0] or next((n for n in names if n.upper() in ('VSS', 'GND', 'AVSS')), 'VSS')
            args.substrate_net = ground
        res = s.capacitance(net=args.net, indices=shape_indices(args), to=to, accuracy=args.accuracy,
                            substrate_net=args.substrate_net, maps=args.json)
        _out(args, res, _print_c)
    elif args.cmd == 'summary':
        res = s.summary(net=args.net, indices=shape_indices(args), accuracy=args.accuracy)
        _out(args, res, lambda r: print(json.dumps(r, indent=1, default=float)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
