"""Moved to ``probecore.spatial``; the old import path gives the same module object."""
import sys

from probecore import spatial as _moved

sys.modules[__name__] = _moved
