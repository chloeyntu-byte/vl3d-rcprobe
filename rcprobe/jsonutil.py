"""Moved to ``probecore.jsonutil``; the old import path gives the same module object."""
import sys

from probecore import jsonutil as _moved

sys.modules[__name__] = _moved
