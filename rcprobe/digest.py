"""Moved to ``probecore.digest``; the old import path gives the same module object."""
import sys

from probecore import digest as _moved

sys.modules[__name__] = _moved
