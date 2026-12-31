"""Moved to ``probecore.jobs``; the old import path gives the same module object."""
import sys

from probecore import jobs as _moved

sys.modules[__name__] = _moved
