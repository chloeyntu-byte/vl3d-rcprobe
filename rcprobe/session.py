"""Session of the Python API and the CLI: the shared layout session plus RCprobe's queries as methods."""
from probecore import session as _core
from probecore.session import content_key as _key  # noqa: F401  (former name)
from .queries import C_APPROX, R_APPROX, RcQueries  # noqa: F401


class Session(_core.Session):
    """``probecore.session.Session`` with the methods of ``RcQueries`` (same object the service uses)."""

    @property
    def rc(self):
        return self.feature('rcprobe', RcQueries)


def _delegate(name):
    def method(self, *args, **kwargs):
        return getattr(self.rc, name)(*args, **kwargs)
    method.__name__ = name
    method.__doc__ = getattr(RcQueries, name).__doc__
    return method


for _name in ('resistance', 'capacitance', 'summary', 'table_state', 'table', 'export', 'farthest_r', 'neighbours'):
    setattr(Session, _name, _delegate(_name))


def open_layout(path, tech=None, labels=None, options=None, progress=None):
    return Session(path, tech=tech, labels=labels, options=options, progress=progress)
