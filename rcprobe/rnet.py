"""Old import path: the sheet network moved to ``probecore.rnet``, the resistance query to
``rcprobe.resistance``; every former name of this module is still importable from here."""
from probecore import rnet as _core

globals().update((k, v) for k, v in vars(_core).items() if not k.startswith('__'))

from probecore.solver import pair_resistance, solve_ports  # noqa: E402,F401
from .resistance import resistance, resistance_ac  # noqa: E402,F401
