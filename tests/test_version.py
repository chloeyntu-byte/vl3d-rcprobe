"""One version number per package; every other place that shows it must agree."""
import contextlib
import io
import json
import os
import re

import probecore
import rcprobe
from probecore import paths
from rcprobe import api, cli, server

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    with io.open(name, encoding='utf-8') as handle:
        return handle.read()


def test_the_plugin_has_the_version_of_its_package():
    assert re.match(r'^\d+\.\d+\.\d+$', rcprobe.__version__)
    folder = paths.plugin_dir('rcprobe')
    assert json.loads(_read(os.path.join(folder, 'vl3d-extension.json')))['version'] == rcprobe.__version__


def test_cli_and_http_report_the_package_version():
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            cli.main(['--version'])
    except SystemExit as stop:
        assert not stop.code
    assert out.getvalue().strip() == rcprobe.__version__
    import threading
    from urllib.request import urlopen
    from rcprobe import ui
    httpd = server.make_server('127.0.0.1', 0)
    th = threading.Thread(target=httpd.serve_forever)
    th.daemon = True
    th.start()
    try:
        with urlopen('http://127.0.0.1:%d/health' % httpd.server_address[1], timeout=30) as r:
            assert json.loads(r.read().decode())['version'] == probecore.__version__
    finally:
        httpd.shutdown()
        httpd.server_close()
    # the window's footer shows /ui-api/config's version, never a literal
    assert ui.__version__ == rcprobe.__version__
    web = os.path.join(paths.plugin_dir('rcprobe'), 'web', 'ui')
    page = _read(os.path.join(web, 'index.html'))
    assert 'appVersion' in page and rcprobe.__version__ not in page
    assert 'app.config.version' in _read(os.path.join(web, 'app.js'))


def test_session_info_carries_it():
    s = api.open_layout(os.path.join(HERE, 'examples', 'demo-layout.json'),
                        tech=os.path.join(HERE, 'examples', 'generic.tech.json'))
    assert s.info()['version'] == probecore.__version__
