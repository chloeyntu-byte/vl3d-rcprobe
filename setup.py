"""The metadata is in setup.cfg. The viewer plugin (manifest and web/) is installed under
<prefix>/share/vl3d/plugins/rcprobe, where "python -m probecore plugins" finds it."""
import io
import os
import re

from setuptools import setup

SHARE = 'share/vl3d/plugins/rcprobe'


def version():
    """From the package's text: importing it needs the core, which may not be there yet."""
    with io.open(os.path.join('rcprobe', '__init__.py'), encoding='utf-8') as handle:
        return re.search(r"^__version__ = '([^']+)'", handle.read(), re.M).group(1)


def plugin_files():
    out = [(SHARE, ['vl3d-extension.json'])]
    for base, dirs, files in os.walk('web'):
        dirs.sort()
        names = sorted(f for f in files if not f.startswith('.'))
        if names:
            out.append((SHARE + '/' + base.replace(os.sep, '/'), [os.path.join(base, f) for f in names]))
    return out


setup(version=version(), data_files=plugin_files())
