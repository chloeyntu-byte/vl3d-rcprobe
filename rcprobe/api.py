"""Public Python API.

    from rcprobe import api
    s = api.open_layout('layout.json.gz', tech='my.tech.json')
    s.nets()
    s.resistance('VDD', terminals=[{'pin': 'VDD'}, {'point': [10.0, 2.5], 'layer': 'M1'}])
    s.capacitance('OUT', to='VSS')
    s.summary('OUT')

All results are JSON-serialisable dicts with ``schema: "rcprobe.result.v1"``,
units, the list of approximations in force and timings.
"""
from probecore.errors import RcProbeError  # noqa: F401
from probecore.tech import load_tech  # noqa: F401
from .session import Session, open_layout  # noqa: F401

__all__ = ['open_layout', 'Session', 'load_tech', 'RcProbeError']
