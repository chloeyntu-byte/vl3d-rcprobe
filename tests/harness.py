"""Tiny test runner (no third-party dependency): python -m tests.harness [module ...]."""
from __future__ import print_function

import importlib.util
import os
import shutil
import sys
import tempfile
import time
import traceback

import probecore  # noqa: F401  first of all: it keeps numpy's linear algebra to one thread

HERE = os.path.dirname(os.path.abspath(__file__))
MODULES = ['tests.' + os.path.splitext(name)[0] for name in sorted(os.listdir(HERE))
           if name.startswith('test_') and name.endswith('.py')]


PACKS = ('rcprobe', 'iprobe')           # feature packs: tests that need one are left out where it is not installed


class Skip(Exception):
    pass


def _needs_pack(error):
    """The missing feature pack an import failed for, unless ``REQUIRE_PACKS=1`` says that all must be there."""
    name = (getattr(error, 'name', None) or '').split('.')[0]
    return name if isinstance(error, ImportError) and name in PACKS and os.environ.get('REQUIRE_PACKS') != '1' and \
        importlib.util.find_spec(name) is None else None


def main(argv):
    """Runs with a cache folder of its own, so that nothing left by an earlier run (or by the user) answers a test."""
    os.environ.pop('RCPROBE_CACHE_DIR', None)
    before = os.environ.get('XDG_CACHE_HOME')
    os.environ['XDG_CACHE_HOME'] = folder = tempfile.mkdtemp(prefix='rcprobe-tests-')
    try:
        return run(argv or MODULES)
    finally:
        os.environ.pop('XDG_CACHE_HOME')
        if before is not None:
            os.environ['XDG_CACHE_HOME'] = before
        shutil.rmtree(folder, ignore_errors=True)


def run(mods):
    failed, passed, skipped = [], 0, 0
    for name in mods:
        try:
            mod = importlib.import_module(name)
        except ImportError as error:
            if not _needs_pack(error):
                raise
            skipped += 1
            print('skip  %-48s needs %s' % (name.split('.')[-1], _needs_pack(error)))
            continue
        for attr in sorted(dir(mod)):
            if not attr.startswith('test_'):
                continue
            fn = getattr(mod, attr)
            t0 = time.time()
            try:
                fn()
                passed += 1
                print('ok    %-48s %.2fs' % (name.split('.')[-1] + '.' + attr, time.time() - t0))
            except Exception as error:
                if type(error).__name__ != 'Skip' and not _needs_pack(error):
                    failed.append(name + '.' + attr)
                    print('FAIL  %s' % (name + '.' + attr))
                    traceback.print_exc()
                    continue
                skipped += 1
                print('skip  %-48s %s' % (name.split('.')[-1] + '.' + attr, error))
            except BaseException:
                failed.append(name + '.' + attr)
                print('FAIL  %s' % (name + '.' + attr))
                traceback.print_exc()
    print('\n%d passed, %d skipped, %d failed' % (passed, skipped, len(failed)))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
