"""Moved to ``probecore.errors``; the old import path gives the same module object."""
import sys

from probecore import errors as _moved

sys.modules[__name__] = _moved
