"""Moved to ``probecore.layout``; the old import path gives the same module object."""
import sys

from probecore import layout as _moved

sys.modules[__name__] = _moved
