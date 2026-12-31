"""The "label -> electrically farthest device contact" resistance (optional table column
``rToFarthestTerminalOhm``). The terminal candidates themselves are in ``probecore.terminals``.
"""
from __future__ import division

import numpy as np

from probecore.errors import ProbeError
from probecore.terminals import _root_finder, net_devices, net_terminals  # noqa: F401  (former home)

MAX_DEVICE_TERMINALS = 24


def farthest_r(session, net, pins=None, accuracy='coarse', limit=MAX_DEVICE_TERMINALS):
    """R from the net's (first shallowest) label to its electrically farthest ideal-device contact.

    One port solve with the label and up to ``limit`` device contacts (the geometrically farthest ones)
    gives the pairwise resistance label -> each contact (others floating); the largest wins.
    Returns ``{ohm, from, to, note?, candidates}``; ``ohm`` is ``None`` with the reason in ``note``.
    """
    pins = list(pins if pins is not None else sorted(set(p['name'] for p in session.pins(net))))
    if not pins:
        return {'ohm': None, 'note': 'no pin or label on this net'}
    devices = net_devices(session, net)
    if not devices:
        return {'ohm': None, 'note': 'no ideal device contact on this net (device mode %s)' % session.ix.device_mode}
    src = pins[0]
    loc = [p for p in session.pins(net) if p['name'] == src]
    b = loc[0]['bbox'] if loc else [0, 0, 0, 0]
    px, py = 0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3])
    devices.sort(key=lambda d: -((d['at']['x'] - px) ** 2 + (d['at']['y'] - py) ** 2))
    cand = devices[:max(1, int(limit))]
    last_error = None
    while cand:
        terms = [{'pin': src}] + [{'device': d['path']} for d in cand]
        try:
            res = session.resistance(net, terminals=terms, accuracy=accuracy, maps=False)
        except ProbeError as error:
            last_error = error
            if error.code in ('RCP-E2002', 'RCP-E2004') and len(cand) > 1:
                cand = cand[:len(cand) // 2]       # an overlapping / unreachable contact: retry with fewer
                continue
            break
        row = res['matrix'][0][1:] if res.get('matrix') else [res['R']]
        k = int(np.argmax(row))
        out = {'ohm': float(row[k]), 'from': src, 'to': cand[k]['path'], 'candidates': len(cand)}
        if len(devices) > len(cand):
            out['note'] = 'searched the %d geometrically farthest of %d device contacts' % (len(cand), len(devices))
        return out
    msg = '%s: %s' % (last_error.code, last_error.message) if last_error is not None else 'not computed'
    return {'ohm': None, 'from': src, 'note': msg}
