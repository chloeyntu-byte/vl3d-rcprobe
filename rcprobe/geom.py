"""Moved to ``probecore.geom``; the old import path gives the same module object."""
import sys

from probecore import geom as _moved

sys.modules[__name__] = _moved
