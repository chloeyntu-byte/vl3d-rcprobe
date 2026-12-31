#!/usr/bin/env python3
"""Timing benchmark: load, index, and per-net C / R queries.

    bench.py LAYOUT [--tech T] [--labels L] [--options O] [--nets A,B,...] [--accuracy coarse]
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rcprobe import api, solver  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('layout')
    ap.add_argument('--tech')
    ap.add_argument('--labels')
    ap.add_argument('--options')
    ap.add_argument('--nets')
    ap.add_argument('--accuracy', default='coarse')
    a = ap.parse_args()
    opts = json.load(open(a.options)) if a.options else {}
    t0 = time.time()
    s = api.open_layout(a.layout, tech=a.tech, labels=a.labels, options=opts)
    info = s.info()
    print(json.dumps({'python': sys.version.split()[0], 'scipy': solver._sp is not None,
                      'shapes': info['shapeCount'], 'rects': info['indexedRects'], 'timing': s.timing,
                      'stats': {k: info['stats'][k] for k in ('indexSeconds', 'connectSeconds', 'nameSeconds')},
                      'load': os.getloadavg()[0]}))
    nets = a.nets.split(',') if a.nets else [r['name'] for r in s.nets(named_only=True)]
    for net in nets:
        tgt, _ = s.target(net)
        t = time.time()
        c = s.capacitance(net, accuracy=a.accuracy, maps=True)
        tc = time.time() - t
        pins = sorted(set(p['name'] for p in s.pins(net)))
        rtxt = ''
        if len(pins) >= 2:
            t = time.time()
            r = s.resistance(net, terminals=[{'pin': pins[0]}, {'pin': pins[1]}], accuracy=a.accuracy, maps=True)
            rtxt = 'R %.3fs (%d cells, %s)' % (time.time() - t, r['mesh']['cells'], r['mesh']['solver'])
        print('%-14s rects %6d  C %.3fs  %s' % (net, len(tgt), tc, rtxt), flush=True)


if __name__ == '__main__':
    main()
