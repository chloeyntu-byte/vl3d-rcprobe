"""RCprobe's own window: static UI under ``/ui/``, a few ``/ui-api/`` helpers and the link to
Layout 3D Viewer (VL3D).

* ``/ui/``            the result browser (``web/ui/index.html``); ``/ui/<path>`` serves ``web/<path>``.
* ``/ui-api/config``  CLI defaults (layout, technology, options) and whether the viewer link works.
* ``/ui-api/open``    open (or re-use) a session for a server-side layout path; remembered in *recent*.
* ``/ui-api/recent``  recently opened layouts.
* ``/ui-api/tech-check`` readable hints about a technology file instead of a hard error.
* ``/ui-api/viewer-link`` import the layout into the viewer (its own ``POST /api/streams/import``) and
  return a deep link ``?library=&cell=&view=&mode=rc-parasitics&rc-parasitics.net=…``.

The viewer is either an already running server (``--vl3d-url``, with the RCprobe plugin) or
a child process this module starts from a viewer checkout (``--vl3d-home``) with the same option, and stops
when rcprobe exits.
"""
from __future__ import print_function

import atexit
import json
import os
import re
import signal
import struct
import subprocess
import sys
import threading
import time

try:
    from urllib.parse import quote, urlencode
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError, URLError
except ImportError:  # pragma: no cover
    raise

from probecore.digest import layout_digest
from probecore.errors import ProbeError
from probecore.jsonutil import read_bytes
from probecore.layout import Layout, load_layout
from probecore.paths import plugin_dir, plugin_paths
from probecore.packs import Reply
from . import __version__


def _web_dir():
    """Browser assets: RCPROBE_WEB_DIR, else ``web/`` of the rcprobe plugin directory."""
    env = os.environ.get('RCPROBE_WEB_DIR')
    return env if env and os.path.isdir(env) else os.path.join(plugin_dir('rcprobe') or '', 'web')


WEB = _web_dir()
STATIC_TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
                '.mjs': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
                '.svg': 'image/svg+xml', '.json': 'application/json', '.png': 'image/png',
                '.woff2': 'font/woff2', '.ico': 'image/x-icon'}
MAX_RECENT = 12

_CFG = None
_LOCK = threading.Lock()
_OPENED = {}          # layout path -> session id, for "Open in Layout 3D Viewer"
_VIEWER = {'proc': None, 'url': None, 'error': None, 'imports': {}}


# ------------------------------------------------------------------ configuration
def default_state_dir():
    env = os.environ.get('RCPROBE_STATE_DIR')
    if env:
        return env
    base = os.environ.get('XDG_STATE_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'state')
    return os.path.join(base, 'rcprobe')


def configure(cfg):
    """Set (or clear with ``None``) the UI configuration used by the routes."""
    global _CFG
    if cfg is None:
        stop_viewer()
        _CFG = None
        return
    c = dict(cfg)
    for k in ('layout', 'tech', 'profile', 'labels'):
        if c.get(k):
            c[k] = os.path.abspath(os.path.expanduser(str(c[k])))
    if not c.get('tech') and c.get('profile'):
        c['tech'] = c['profile']                 # a VL3D layer profile is a valid technology input
    c.setdefault('stateDir', default_state_dir())
    c.setdefault('options', {})
    c.setdefault('tableOptions', {})
    _CFG = c


def config():
    return _CFG or {}


def viewer_status():
    c = config()
    if c.get('vl3dUrl'):
        return {'available': True, 'mode': 'url', 'url': c['vl3dUrl'].rstrip('/')}
    if c.get('vl3dHome'):
        home = c['vl3dHome']
        if not os.path.isfile(os.path.join(home, 'tools', 'server.mjs')):
            return {'available': False, 'mode': 'home',
                    'reason': '--vl3d-home %s is not a Layout 3D Viewer checkout (tools/server.mjs missing)' % home}
        st = {'available': True, 'mode': 'home', 'home': home}
        if _VIEWER['url']:
            st['url'] = _VIEWER['url']
        if _VIEWER['error']:
            st['lastError'] = _VIEWER['error']
        return st
    return {'available': False, 'mode': None,
            'reason': 'No viewer configured. Start rcprobe ui with --vl3d-url http://127.0.0.1:PORT (a viewer started '
                      'with the RCprobe plugin) or --vl3d-home <viewer checkout> (rcprobe starts it), or set '
                      'the viewer address in Settings.'}


# ------------------------------------------------------------------ recent list
def _recent_path():
    return os.path.join(config().get('stateDir') or default_state_dir(), 'recent.json')


def recent():
    try:
        with open(_recent_path()) as handle:
            data = json.load(handle)
        return [r for r in data.get('recent', []) if isinstance(r, dict) and r.get('layout')]
    except (OSError, ValueError):
        return []


def remember(entry):
    rows = [r for r in recent() if r.get('layout') != entry.get('layout')]
    rows.insert(0, dict(entry, openedAt=time.strftime('%Y-%m-%dT%H:%M:%S')))
    path = _recent_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w') as handle:
            json.dump({'schema': 'rcprobe.recent.v1', 'recent': rows[:MAX_RECENT]}, handle, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass
    return rows[:MAX_RECENT]


# ------------------------------------------------------------------ technology hints
def tech_check(tech, layout=None, layer_map=None):
    """Readable hints about a technology file: the findings of ``rcprobe tech check`` (missing values and
    the assumption that replaces each, implausible units, layout layers the technology does not describe)
    as ``[{level, text, fix?, code?, layer?}]``. Never raises for user data problems."""
    hints = []
    out = {'ok': True, 'tech': tech, 'hints': hints, 'assumed': [], 'layers': [], 'summary': None}
    if tech and not os.path.isfile(str(tech)):
        out['ok'] = False
        hints.append({'level': 'error', 'text': 'technology file not found: %s' % tech,
                      'fix': 'give a readable rcprobe.tech.v1 JSON or a VL3D layer profile (Settings > Convert '
                             'process files for EMX / ITF / ICT / Calibre xRC sources)'})
        return out
    if layer_map and not isinstance(layer_map, dict) and not os.path.isfile(str(layer_map)):
        hints.append({'level': 'error', 'text': 'layer map not found: %s' % layer_map, 'fix': 'fix the path in Settings'})
        layer_map = None
    lay = layout if isinstance(layout, Layout) else None
    try:
        if lay is None and layout and os.path.isfile(str(layout)):
            lay = load_layout(layout)
    except (ProbeError, OSError, ValueError) as error:
        hints.append({'level': 'warn', 'text': 'layout not read for the layer comparison: %s' % error})
    try:
        if tech:
            from probecore.techio.check import check
            rep = check(tech, lay, layer_map=layer_map)
            out['summary'] = rep['summary']
            out['layers'] = rep['layers']
            out['name'] = rep['technology']
            for f in rep['findings']:
                level = {'warning': 'warn'}.get(f['level'], f['level'])
                h = {'level': level, 'text': ('%s: ' % f['layer'] if f.get('layer') else '') + f['message'],
                     'code': f.get('code')}
                if f.get('assumption'):
                    h['fix'] = f['assumption']
                hints.append(h)
            out['assumed'] = [r['name'] + ': ' + ', '.join(r['assumed']) for r in rep['layers'] if r.get('assumed')]
            out['ok'] = rep['summary']['errors'] == 0
        else:
            from probecore.tech import load_tech
            t = load_tech(None, lay.layers_info if lay is not None else None)
            out['name'] = t.name
            out['assumed'] = list(t.assumed)
            hints.append({'level': 'warn', 'text': 'no technology file: textbook defaults (copper, SiO2) are used',
                          'fix': 'pass --tech or --profile, or convert your process files in Settings'})
    except ProbeError as error:
        out['ok'] = False
        hints.append({'level': 'error', 'text': '%s: %s' % (error.code, error.message),
                      'fix': 'fix the technology file; the layout can still be browsed with textbook defaults'})
    except (OSError, ValueError, KeyError) as error:
        out['ok'] = False
        hints.append({'level': 'error', 'text': 'cannot read technology: %s' % error})
    return out


def _state_path(*parts):
    d = os.path.join(config().get('stateDir') or default_state_dir(), *parts[:-1])
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, parts[-1])


def _safe_name(text, default):
    name = re.sub(r'[^A-Za-z0-9._-]+', '_', str(text or '')).strip('._')
    return name[:80] or default


def suggest_layer_map(body):
    """``tech suggest-map`` for the UI: suggestions with confidence and the map file they would give."""
    from probecore.techio.mapping import map_file, read_stream_map, suggest_map
    layout = body.get('layout') or config().get('layout')
    tech = body.get('tech') or config().get('tech')
    if not layout or not tech:
        raise ProbeError('RCP-E4001', 'a layout and a technology file are needed to suggest a layer map')
    names = read_stream_map(body['streamMap']) if body.get('streamMap') else None
    sug = suggest_map(load_layout(layout), tech, stream_map=names)
    rows = []
    for lname, s in sug['layers'].items():
        rows.append({'layout': lname, 'tech': s.get('tech'), 'role': s.get('role'), 'confidence': s.get('confidence'),
                     'reasons': s.get('reasons') or [], 'shapes': s.get('shapes'), 'create': bool(s.get('create'))})
    rows.sort(key=lambda r: (-(r['confidence'] or 0), r['layout']))
    return {'rows': rows, 'unmapped': sug.get('unmapped') or [], 'techUnused': sug.get('techUnused') or [],
            'textLayers': sug.get('textLayers') or {},
            'map': map_file(sug, float(body.get('minConfidence') or 0.0))}


def save_layer_map(body):
    """Write a confirmed layer map under the state directory; return its path (for ``layerMap``)."""
    from probecore.jsonutil import write_json_file
    lmap = body.get('map')
    if not isinstance(lmap, dict) or not lmap:
        raise ProbeError('RCP-E4001', 'map must be a non-empty object {layout layer: {tech, role}}')
    path = _state_path('layer-maps', _safe_name(body.get('name'), 'layer-map') + '.json')
    write_json_file(path, lmap)
    return {'path': path, 'layers': len(lmap)}


def convert_tech(body):
    """``tech convert`` for the UI: merge process files (first wins) into an rcprobe.tech.v1 file."""
    from probecore.jsonutil import write_json_file
    from probecore.techio import convert
    files = [str(f).strip() for f in (body.get('files') or []) if str(f).strip()]
    if not files:
        raise ProbeError('RCP-E4001', 'give at least one process file (EMX .proc, ITF, ICT, Calibre xRC, VL3D profile)')
    for f in files:
        if not os.path.isfile(f):
            raise ProbeError('RCP-E1101', 'process file not found: %s' % f)
    fmt = body.get('format') or 'auto'
    opts = {'name': body.get('name') or None}
    doc = convert([(fmt, f) for f in files], opts)
    if body.get('layerMap'):
        from probecore.jsonutil import read_json_file
        doc['layerMap'] = read_json_file(body['layerMap'])
    path = _state_path('tech', _safe_name(body.get('name') or doc.get('name'), 'technology') + '.tech.json')
    write_json_file(path, doc)
    notes = []
    for imp in doc.get('importedFrom') or []:
        if isinstance(imp, dict) and imp.get('format') in ('itf', 'ict'):
            notes.append('%s import: not yet validated against real files' % imp['format'].upper())
    return {'path': path, 'name': doc.get('name'), 'layers': len(doc.get('layers') or []),
            'dielectrics': len(doc.get('dielectrics') or []), 'assumed': doc.get('assumed') or [], 'notes': notes,
            'check': tech_check(path, config().get('layout'))}


def environment():
    from .doctor import doctor
    rep = doctor(viewer=config().get('vl3dHome'))
    st = viewer_status()
    item = {'check': 'viewer link', 'status': 'ok' if st['available'] else 'warn',
            'found': ('%s (%s)' % (st.get('url') or st.get('home'), st['mode'])) if st['available'] else 'not configured',
            'impact': '' if st['available'] else st.get('reason', '')}
    rep['items'].append(item)
    return rep


# ------------------------------------------------------------------ viewer link
def _http_json(url, body=None, method=None, timeout=30.0, headers=None):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = Request(url, data=data, method=method or ('POST' if data is not None else 'GET'))
    req.add_header('Accept', 'application/json')
    if data is not None:
        req.add_header('Content-Type', 'application/json')
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        resp = urlopen(req, timeout=timeout)
        raw = resp.read()
        return resp.status, json.loads(raw.decode('utf-8') or '{}')
    except HTTPError as error:
        try:
            payload = json.loads(error.read().decode('utf-8') or '{}')
        except ValueError:
            payload = {}
        return error.code, payload


def start_viewer(timeout=60.0):
    """Start the configured viewer checkout as a child (idempotent); return its base URL."""
    c = config()
    with _LOCK:
        proc = _VIEWER['proc']
        if proc is not None and proc.poll() is None and _VIEWER['url']:
            return _VIEWER['url']
        home = c['vl3dHome']
        node = c.get('node') or os.environ.get('NODE') or 'node'
        extra = list(c.get('vl3dArgs') or [])
        cmd = [node, os.path.join(home, 'tools', 'server.mjs'), '--root', home, '--host', '127.0.0.1',
               '--port', str(int(c.get('vl3dPort') or 0))] + plugin_mounts() + viewer_dirs(extra) + extra
        env = dict(os.environ)
        env.setdefault('VL3D_PYTHON', sys.executable)       # the rcprobe backend inside the viewer
        if c.get('profile'):
            env.setdefault('VL3D_PDK_PROFILE', c['profile'])
        if c.get('cacheDir'):
            env.setdefault('RCPROBE_CACHE_DIR', c['cacheDir'])
        log_path = os.path.join(c.get('stateDir') or default_state_dir(), 'vl3d-child.log')
        try:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            log = open(log_path, 'a')
        except OSError:
            log = open(os.devnull, 'w')
        try:
            proc = subprocess.Popen(cmd, cwd=home, env=env, stdout=subprocess.PIPE, stderr=log,
                                    universal_newlines=True, start_new_session=True)
        except OSError as error:
            _VIEWER['error'] = 'cannot start the viewer (%s): %s' % (node, error)
            raise ProbeError('RCP-E4009', _VIEWER['error'])
        _VIEWER['proc'] = proc
        t0 = time.time()
        url = None
        while time.time() - t0 < timeout:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    break
                continue
            log.write(line)
            if line.startswith('VL3D_READY '):
                info = json.loads(line[len('VL3D_READY '):])
                url = 'http://127.0.0.1:%d' % int(info['port'])
                break
        if url is None:
            _VIEWER['error'] = 'the viewer did not start (see %s)' % log_path
            stop_viewer()
            raise ProbeError('RCP-E4009', _VIEWER['error'])

        def drain(stream, sink):
            for line in stream:
                try:
                    sink.write(line)
                    sink.flush()
                except (OSError, ValueError):
                    pass
        th = threading.Thread(target=drain, args=(proc.stdout, log))
        th.daemon = True
        th.start()
        _VIEWER['url'] = url
        _VIEWER['error'] = None
        atexit.register(stop_viewer)
        return url


def plugin_mounts():
    """``--plugins`` arguments that mount every probe plugin of this installation."""
    return [arg for path in plugin_paths() for arg in ('--plugins', path)]


def viewer_dirs(extra_args):
    """``--data-dir`` / ``--state-dir`` for a viewer started by rcprobe: under rcprobe's state directory
    (``RCPROBE_VL3D_DATA_DIR`` / ``--vl3d-data-dir`` override), so imports never land in the viewer
    checkout's own data directory. Arguments given with ``--vl3d-arg`` win."""
    c = config()
    base = c.get('vl3dDataDir') or os.environ.get('RCPROBE_VL3D_DATA_DIR') or \
        os.path.join(c.get('stateDir') or default_state_dir(), 'vl3d')
    out = []
    flat = ' '.join(str(a) for a in extra_args)
    for flag, sub in (('--data-dir', 'data'), ('--state-dir', 'state')):
        if flag not in flat:
            d = os.path.join(base, sub)
            try:
                os.makedirs(d, exist_ok=True)
            except OSError:
                pass
            out += [flag, d]
    return out


def stop_viewer():
    proc = _VIEWER.get('proc')
    _VIEWER['proc'] = None
    _VIEWER['url'] = None
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            proc.terminate()
        try:
            proc.wait(10)
        except Exception:  # pragma: no cover
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass


def viewer_base():
    st = viewer_status()
    if not st['available']:
        raise ProbeError('RCP-E4009', st['reason'])
    if st['mode'] == 'url':
        return st['url']
    return start_viewer()


def _viewer_has_plugin(base):
    code, payload = _http_json(base + '/api/extensions', timeout=10)
    if code != 200:
        return False, 'the viewer at %s has no plugin support (HTTP %s); it needs version 1.3 or later' % (base, code)
    own = next((e for e in payload.get('extensions', []) if e.get('id') == 'rcprobe'), None)
    if own is None:
        return False, 'the viewer at %s runs without RCprobe; restart it with %s' % (base, ' '.join(plugin_mounts()))
    if own.get('enabled') is False:
        return False, 'RCprobe is switched off in the viewer at %s: switch it on under Analysis > Manage plugins' % base
    return True, ''


def _raw_size(path):
    """Size of a file, uncompressed; of a ``.gz`` from its trailer (good below 4 GiB)."""
    if not path.endswith('.gz'):
        return os.path.getsize(path)
    with open(path, 'rb') as handle:
        handle.seek(-4, os.SEEK_END)
        return struct.unpack('<I', handle.read(4))[0]


def _same_layout(path, other, parsed=None):
    """True when two layout files hold the same layout: the same file, the same bytes (compressed or not), or the
    same shapes, pins, labels, instances and layer table (``parsed``: the first one, already read)."""
    path, other = os.path.realpath(path), os.path.realpath(other)
    if path == other:
        return True
    try:
        if _raw_size(path) == _raw_size(other) and read_bytes(path) == read_bytes(other):
            return True
        if parsed is None:
            return False
        twin = load_layout(other)
        return twin.n_shapes == parsed.n_shapes and layout_digest(twin) == layout_digest(parsed) and \
            twin.layers_info == parsed.layers_info
    except (OSError, EOFError, ValueError, struct.error, ProbeError):
        return False


def find_in_viewer(base, layout, parsed=None):
    """``{library, cell, view}`` of the layout in the viewer's catalog when it already serves it, else ``None``."""
    code, cat = _http_json(base + '/api/layouts/catalog', timeout=30)
    known = []
    for entry in (cat.get('layouts') or [] if code == 200 else [])[:500]:
        if not entry.get('key'):
            continue
        code, src = _http_json(base + '/api/layouts/source?key=' + quote(entry['key'], safe=''), timeout=10)
        if code == 200 and src.get('path'):
            known.append((entry, src['path']))
    plain = lambda path: re.sub(r'\.gz$', '', os.path.realpath(path))
    # the likely ones first; others are compared only when the cell has the same name (reading them takes time)
    known.sort(key=lambda item: plain(item[1]) != plain(layout))
    for entry, path in known:
        near = plain(path) == plain(layout) or (parsed is not None and entry.get('cell') == parsed.cell)
        if near and _same_layout(layout, path, parsed):
            return {'library': entry.get('library'), 'cell': entry.get('cell'), 'view': entry.get('view') or 'layout'}
    return None


def import_layout(base, layout, parsed=None):
    """Make ``layout`` (a server-side path) available in the viewer; return {library, cell, view}. ``parsed`` is the
    layout as this window has read it, to recognise it under another path."""
    real = os.path.realpath(layout)
    st = os.stat(real)
    key = (base, real, st.st_size, st.st_mtime)
    hit = _VIEWER['imports'].get(key) or find_in_viewer(base, real, parsed)
    if hit:
        _VIEWER['imports'][key] = hit
        return hit
    code, op = _http_json(base + '/api/streams/import', {'path': real}, timeout=60,
                          headers={'Prefer': 'respond-async'})
    if code == 202 and op.get('operationId'):
        t0 = time.time()
        while time.time() - t0 < 1800:
            time.sleep(0.25)
            code, op = _http_json(base + '/api/operations/' + op['operationId'], timeout=30)
            if op.get('state') in ('succeeded', 'done', 'completed', 'failed', 'cancelled', 'error'):
                break
        result = op.get('result') or {}
        if op.get('state') not in ('succeeded', 'done', 'completed') or not result.get('entry'):
            err = op.get('error') or {}
            raise ProbeError('RCP-E4009', 'viewer import failed: %s' % (err.get('message') or op.get('state')))
    elif code in (200, 201):
        result = op
    else:
        err = (op or {}).get('error') or {}
        raise ProbeError('RCP-E4009', 'viewer import failed (HTTP %s): %s' % (code, err.get('message') or op))
    entry = result['entry']
    ident = {'library': entry.get('library'), 'cell': entry.get('cell'), 'view': entry.get('view') or 'layout'}
    _VIEWER['imports'][key] = ident
    return ident


def deep_link(base, ident, net=None, view=None, group=None, extra=None, mode='rc-parasitics'):
    q = [('library', ident['library']), ('cell', ident['cell']), ('view', ident.get('view') or 'layout'),
         ('mode', mode)]
    for k, v in (('net', net), ('view', view), ('group', group)):
        if v:
            q.append((mode + '.' + k, v))
    for k, v in (extra or {}).items():
        if v not in (None, ''):
            q.append((mode + '.' + k, v if isinstance(v, str) else json.dumps(v, separators=(',', ':'))))
    return base.rstrip('/') + '/public/?' + urlencode(q)


def viewer_link(body, parsed=None):
    c = config()
    layout = body.get('layout') or c.get('layout')
    if not layout:
        raise ProbeError('RCP-E4001', 'no layout to open')
    base = viewer_base()
    ok, why = _viewer_has_plugin(base)
    if not ok:
        raise ProbeError('RCP-E4009', why)
    ident = import_layout(base, layout, parsed)
    quick = bool(body.get('quick'))
    # after a full extraction the window has the values already
    extra = {'ui': c.get('uiUrl')} if quick else {'other': body.get('other'), 'run': '1', 'ui': c.get('uiUrl')}
    if body.get('tech') or c.get('tech'):
        extra['tech'] = body.get('tech') or c.get('tech')
    if body.get('options'):
        # what is the default anyway is left out: the viewer's plugins then ask for the very same session
        extra['opts'] = dict((k, v) for k, v in body['options'].items() if (k, v) != ('virtualConnect', True))
    return {'url': deep_link(base, ident, body.get('net'), body.get('view'), body.get('group'), extra,
                             'rc-quick' if quick else 'rc-parasitics'),
            'viewer': base, 'layout': ident}


# ------------------------------------------------------------------ routes (registered by rcprobe/pack.py)
def _static(rel):
    parts = [p for p in rel.split('/') if p]
    if any(p.startswith('.') for p in parts):
        raise ProbeError('RCP-E4003', 'hidden files are not served')
    path = os.path.realpath(os.path.join(WEB, *parts))
    web = os.path.realpath(WEB)
    if not (path == web or path.startswith(web + os.sep)):
        raise ProbeError('RCP-E4003', 'outside the web directory')
    ext = os.path.splitext(path)[1].lower()
    if not os.path.isfile(path) or ext not in STATIC_TYPES:
        raise ProbeError('RCP-E4004', 'no file %s' % rel)
    with open(path, 'rb') as handle:
        data = handle.read()
    return Reply(data, content_type=STATIC_TYPES[ext], headers={'Cache-Control': 'no-cache'})


def _window(req):
    if req.handler.path.split('?')[0].endswith('/'):
        return _static('ui/index.html')
    return Reply(b'', status=302, headers={'Location': '/ui/'})


def _config_route(req):
    c = config()
    return {'version': __version__, 'layout': c.get('layout'), 'tech': c.get('tech'), 'profile': c.get('profile'),
            'labels': c.get('labels'), 'options': c.get('options') or {}, 'tableOptions': c.get('tableOptions') or {},
            'cacheDir': c.get('cacheDir'), 'viewer': viewer_status(), 'uiUrl': c.get('uiUrl'), 'net': c.get('net')}


def _open_route(req):
    c, body = config(), req.body
    layout = body.get('layout') or c.get('layout')
    if not layout:
        raise ProbeError('RCP-E4001', 'give a layout path')
    layout = os.path.abspath(os.path.expanduser(str(layout)))
    if not os.path.isfile(layout):
        raise ProbeError('RCP-E1001', 'layout not found: %s' % layout)
    tech = body.get('tech') if 'tech' in body else c.get('tech')
    tech = os.path.abspath(os.path.expanduser(str(tech))) if tech else None
    ask = {'layoutPath': layout, 'options': dict(body.get('options') or {})}
    lmap = ask['options'].get('layerMap')
    if lmap and not isinstance(lmap, dict):
        lmap = os.path.abspath(os.path.expanduser(str(lmap)))
        if os.path.isfile(lmap):
            ask['options']['layerMap'] = lmap
        else:
            ask['options'].pop('layerMap')
    if tech and tech_check(tech, None, lmap)['ok']:
        ask['techPath'] = tech
    labels = body.get('labels') or (c.get('labels') if layout == c.get('layout') else None)
    if labels:
        ask['labelsPath'] = labels

    def run(job=None):
        s, reused = req.service.open_session(ask)
        _OPENED[layout] = s.id
        info = s.info()
        hints = tech_check(tech, s.layout, lmap)          # the layout is read once, by the session
        info.update({'reused': reused, 'hints': hints['hints'], 'techCheck': hints['summary'], 'layoutPath': layout,
                     'techPath': ask.get('techPath')})
        remember({'layout': layout, 'tech': tech, 'cell': info.get('cell')})
        return info
    return req.job('session', run) if body.get('async') else run()


def _viewer_link_route(req):
    path = req.body.get('layout') or config().get('layout')
    session = req.service.sessions.get(_OPENED.get(path))
    return viewer_link(req.body, session.layout if session else None)


def _viewer_config_route(req):
    url = (req.body.get('url') or '').strip() or None
    config()['vl3dUrl'] = url
    return {'viewer': viewer_status()}


def register(pack):
    """The window (``/ui/``) and its helpers; the page addresses them at the root."""
    def api(method, name, fn):
        pack.route(method, '/ui-api/' + name, fn, root=True)
    pack.route('GET', '/ui', _window, root=True)
    pack.route('GET', '/ui/*', lambda req: _static(req.tail), root=True)
    api('GET', 'config', _config_route)
    api('GET', 'recent', lambda req: {'recent': recent()})
    api('GET', 'doctor', lambda req: environment())
    api('POST', 'open', _open_route)
    api('POST', 'tech-check', lambda req: tech_check(req.body.get('tech'), req.body.get('layout'),
                                                     req.body.get('layerMap')))
    api('POST', 'suggest-map', lambda req: suggest_layer_map(req.body))
    api('POST', 'save-map', lambda req: save_layer_map(req.body))
    api('POST', 'convert', lambda req: convert_tech(req.body))
    api('POST', 'viewer-link', _viewer_link_route)
    api('POST', 'viewer-config', _viewer_config_route)


def run(args):
    """``rcprobe ui``: serve the API and the UI on loopback, print (and optionally open) the address."""
    from .server import make_server
    opts = {}
    if args.options:
        from probecore.cliutil import load_options
        opts = load_options(args.options)
    if getattr(args, 'device_mode', None):
        opts['deviceMode'] = args.device_mode
    if getattr(args, 'layer_map', None):
        opts['layerMap'] = os.path.abspath(args.layer_map)
    configure({'layout': args.layout, 'tech': args.tech, 'profile': args.profile, 'labels': args.labels,
               'options': opts, 'vl3dUrl': args.vl3d_url, 'vl3dHome': args.vl3d_home,
               'vl3dArgs': args.vl3d_arg or [], 'node': args.node, 'cacheDir': args.cache_dir,
               'stateDir': args.state_dir or default_state_dir(), 'net': args.net,
               'vl3dDataDir': args.vl3d_data_dir})
    # one table cache for this window and the viewer it starts (the child inherits the environment):
    # the viewer's copy of a layout has the same content key, so it reuses what the window computed
    if not args.cache_dir and not os.environ.get('RCPROBE_CACHE_DIR'):
        os.environ['RCPROBE_CACHE_DIR'] = os.path.join(_CFG['stateDir'], 'table-cache')
    elif args.cache_dir:
        os.environ['RCPROBE_CACHE_DIR'] = os.path.abspath(args.cache_dir)
    httpd = make_server('127.0.0.1', args.port)
    port = httpd.server_address[1]
    url = 'http://127.0.0.1:%d/ui/' % port
    if args.layout:
        url_open = url + '?' + urlencode([('layout', os.path.abspath(args.layout))] +
                                         ([('net', args.net)] if args.net else []))
    else:
        url_open = url
    _CFG['uiUrl'] = url
    print('rcprobe %s UI at %s' % (__version__, url_open), flush=True)
    print('RCPROBE_UI_READY ' + json.dumps({'port': port, 'url': url}), flush=True)
    if args.open:
        try:
            import webbrowser
            webbrowser.open(url_open)
        except Exception:  # pragma: no cover
            pass

    def bye(*_):
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, bye)
    except ValueError:  # pragma: no cover - not the main thread
        pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        stop_viewer()
    return 0


def add_parser(sub):
    p = sub.add_parser('ui', help='result browser (Calibre-PEX-style tables) on a loopback port')
    p.add_argument('layout', nargs='?', help='schema-v2 layout JSON (.json/.json.gz) to open at start')
    p.add_argument('--tech', help='rcprobe.tech.v1 JSON or VL3D layer profile')
    p.add_argument('--profile', help='VL3D layer profile (technology when --tech is not given; also passed to a '
                                     'viewer started with --vl3d-home)')
    p.add_argument('--labels', help='labels sidecar JSON')
    p.add_argument('--options', help='session options JSON (file or inline); the UI settings can override them')
    p.add_argument('--device-mode', choices=('ideal', 'exclude', 'conductor'))
    p.add_argument('--layer-map', help='role-based layer map JSON (see rcprobe tech suggest-map)')
    p.add_argument('--net', help='net to select at start')
    p.add_argument('--port', type=int, default=0, help='port (default: a free one)')
    g = p.add_mutually_exclusive_group()
    g.add_argument('--vl3d-url', help='URL of a running Layout 3D Viewer (1.3 or later) that has the RCprobe plugin')
    g.add_argument('--vl3d-home', help='Layout 3D Viewer checkout: rcprobe starts it, with the plugins, on demand')
    p.add_argument('--vl3d-arg', action='append', help='extra argument for the viewer started with --vl3d-home '
                                                       '(repeatable, e.g. --vl3d-arg=--data-dir --vl3d-arg=DIR)')
    p.add_argument('--node', help='node executable for --vl3d-home (default: $NODE or node)')
    p.add_argument('--vl3d-data-dir', help='data/state directory of the viewer started with --vl3d-home (default: '
                                           'RCPROBE_VL3D_DATA_DIR or <state dir>/vl3d); --vl3d-arg=--data-dir wins')
    p.add_argument('--cache-dir', help='table cache directory (also RCPROBE_CACHE_DIR; default <state dir>/table-cache, '
                                       'shared with a viewer started by --vl3d-home)')
    p.add_argument('--state-dir', help='where the recent list and logs go (default: RCPROBE_STATE_DIR or '
                                       '~/.local/state/rcprobe)')
    p.add_argument('--open', action='store_true', help='open the page in the default browser')
    return p
