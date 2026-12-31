"""Moved to ``probecore.tech``; the old import path gives the same module object."""
import sys

from probecore import tech as _moved

sys.modules[__name__] = _moved
