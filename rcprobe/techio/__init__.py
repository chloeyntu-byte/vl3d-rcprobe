"""Moved to ``probecore.techio``; the old import paths give the same module objects."""
import importlib
import sys

_NEW = 'probecore.techio'
for _name in ('stack', 'emx', 'itf', 'ict', 'calibre', 'vl3d', 'check', 'mapping'):
    sys.modules[__name__ + '.' + _name] = importlib.import_module(_NEW + '.' + _name)
sys.modules[__name__] = importlib.import_module(_NEW)
