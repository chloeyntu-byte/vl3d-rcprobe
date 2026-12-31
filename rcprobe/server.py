"""The loopback HTTP service with RCprobe alone (``python -m rcprobe serve``).

The service itself is ``probecore.service``; RCprobe's routes are in ``rcprobe/pack.py``. Old clients keep
their unprefixed paths (``/r``, ``/c``, ``/table``, ...).
"""
from __future__ import print_function

from probecore import service as _service
from probecore.service import Handler  # noqa: F401  (former home)

PACKS = ('rcprobe',)


def make_server(host='127.0.0.1', port=5188):
    return _service.make_server(host, port, PACKS, name='rcprobe')


def serve(host='127.0.0.1', port=5188):
    _service.serve(host, port, PACKS, name='rcprobe')
