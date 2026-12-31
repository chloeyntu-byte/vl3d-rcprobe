"""``rcprobe doctor``: the environment check of ``probecore.doctor`` plus RCprobe's own items."""
from __future__ import print_function

import os
import time

from probecore import doctor as _core
from probecore.doctor import cache_dir, item, temp_dir  # noqa: F401


def items():
    """Capacitance tables can be kept between runs; R and C of a built-in strip."""
    out = []
    folder = cache_dir()
    try:
        os.makedirs(folder, exist_ok=True)
        kept = len([n for n in os.listdir(folder) if n.startswith('rcprobe-edges-') and n.endswith('.npz')])
        if not os.access(folder, os.W_OK):
            raise OSError('%s is not writable' % folder)
        out.append(item('capacitance tables', 'ok', 'kept for %d technolog%s in %s' % (kept, 'y' if kept == 1 else 'ies', folder)))
    except OSError as error:
        out.append(item('capacitance tables', 'warn', str(error), 'every session solves the layer stack again (some seconds); set '
                        'RCPROBE_CACHE_DIR to a writable folder'))
    t0 = time.time()
    try:
        _selftest()
        out.append(item('RC self-test', 'ok', 'R and C on a built-in strip in %.2f s' % (time.time() - t0)))
    except Exception as error:  # reported, not raised
        out.append(item('RC self-test', 'fail', '%s: %s' % (type(error).__name__, error)))
    return out


def _selftest():
    from .session import Session
    s = Session(_core.strip_layout())
    r = s.resistance('A', terminals=[{'box': [0, 0, 0, 1]}, {'box': [50, 0, 50, 1]}])
    c = s.capacitance('A', to='B')
    if not (r['R'] > 0 and c['C_total'] > 0):
        raise RuntimeError('unexpected self-test result')


def doctor(port=None, viewer=None):
    return _core.doctor(port=port, viewer=viewer, packs=('rcprobe',), schema='rcprobe.doctor.v1')


def format_doctor(rep):
    return _core.format_doctor(rep, 'rcprobe')
