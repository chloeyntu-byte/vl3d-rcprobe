"""RCprobe as a feature pack of the shared service (probecore/packs.py).

Routes under ``/rcprobe`` (and, for clients older than the shared service, at the root):

  POST   /r              {sessionId, net | indices, terminals, accuracy, freqHz, topN, maps, async}
  POST   /c              {sessionId, net | indices, to, accuracy, substrateNet, topN, maps, async}
  POST   /summary        {sessionId, net | indices, accuracy, async}
  POST   /table          {sessionId, kind: nets|couplings, page, pageSize, sort, filter, options, wait, resume, ...}
  GET    /export         ?sessionId=&kind=nets|couplings&format=csv|json
  POST   /export         {sessionId, kind, format, options, filter, async}: the table as it is configured on screen
  POST   /neighbours     {sessionId, net | indices, top, accuracy, async}
  POST   /net-of         {sessionId, indices} -> the nets these shapes belong to
  POST   /quick          {sessionId, net | indices, names | instance (a coil), top, parts: ["c", "r"], tier: quick | full, accuracy, tech,
                          async}: one net, nothing else
  POST   /net-names      {sessionId, namesFrom?, prepare?: false} -> the nets of the layout by name, with the schematic's names (/aliases); ``namesFrom``: a file or
                          folder to take them from (probecore/netnames.py), null: none
  POST   /net-row        {sessionId, net, options, tech, async}: the row of the table for one net, without starting the table
  GET    /table-state    ?sessionId=: whether a full extraction ran or runs; starts nothing
  GET    /aliases        ?sessionId= -> {version, nets: {layout net: [schematic names]}} (probecore/aliases.py)
  POST   /aliases        {sessionId, source, nets: [{net | shape, name | names}]}: replaces what ``source`` registered
  GET    /ui/...         RCprobe's window and its /ui-api helpers (rcprobe/ui.py)

With ``async`` a request is answered with a job (or with its result, if that is there within ``patience`` seconds): ``GET /jobs/<id>`` tells ``{state, stage?, done, total, etaS?}`` and
at last the result (docs/API.md, "Progress"). ``/export`` then only gets everything ready: the same request without it brings the file.

``/r``, ``/summary``, ``/table`` and ``/export`` (POST) take ``tech``, a ``vl3d.tech.v1`` document: the conductivities and
resistances the user edited in the viewer. They are laid over the session's technology for that request; the session and its
index stay as they are. A net may be named as in the layout or as in the schematic, once a pack has registered the pairs.
"""
import collections

from probecore.aliases import aliases
from probecore.packs import Reply
from .queries import RcQueries
from .quick import QuickQueries, net_names, net_of_coil, net_row, table_state
from .table import NetClassifier

def _selection(rc, body):
    net = body.get('net')
    return {'net': aliases(rc.session).resolve(net) if net is not None else None, 'indices': body.get('indices'), 'accuracy': body.get('accuracy') or 'coarse'}


def _rc(req):
    """The queries on the session, with the electrical values the request brings (``tech``: vl3d.tech.v1)."""
    return req.feature().with_electrical(req.body.get('tech') if req.method == 'POST' else None)


def _resistance(rc, body, cancelled=None):
    return rc.resistance(terminals=body.get('terminals'), freq_hz=body.get('freqHz'),
                         top_n=int(body.get('topN') or 8), maps=body.get('maps', True), cancelled=cancelled,
                         **_selection(rc, body))


def _capacitance(rc, body, cancelled=None):
    return rc.capacitance(to=body.get('to'), substrate_net=body.get('substrateNet'),
                          top_n=int(body.get('topN') or 8), maps=body.get('maps', True), cancelled=cancelled,
                          **_selection(rc, body))


def _summary(rc, body, cancelled=None):
    return rc.summary(cancelled=cancelled, **_selection(rc, body))


# The stages of a query with the part of the time each usually takes (probecore/progress.py).
C_STAGES = collections.OrderedDict([('fields', 9.0), ('sums', 1.0)])
R_STAGES = collections.OrderedDict([('mesh', 4.0), ('solve', 6.0)])


def _planned(job, *stages):
    plan = collections.OrderedDict()
    for part in stages:
        plan.update(part)
    job.task.plan(**plan)


def _query(kind, run):
    def handler(req):
        rc, body = _rc(req), req.body

        def work(job):
            _planned(job, *{'r': (R_STAGES,), 'c': (C_STAGES,)}.get(kind, (C_STAGES, R_STAGES)))
            return run(rc, body, cancelled=job.cancelled)
        if body.get('async'):
            return req.job(kind, work)
        return run(rc, body)
    return handler


def _by_either_name(rc, filt):
    """A search finds nets by the name in the layout and by the one in the schematic."""
    return dict(filt, names=aliases(rc.session).first()) if filt and filt.get('search') else filt


def _table(req):
    b, rc = req.body, _rc(req)
    return rc.table(b.get('kind') or 'nets', b.get('page') or 0, b.get('pageSize') or 100, b.get('sort'),
                    _by_either_name(rc, b.get('filter')), b.get('options'), b.get('wait') or False, group_by=b.get('groupBy'),
                    extra=b.get('columns'), locate=b.get('locate'), resume=bool(b.get('resume')), after=b.get('after'))


def _export(req):
    args = dict(req.query, **(req.body if req.method == 'POST' else {}))
    kind, fmt, rc = args.get('kind') or 'nets', args.get('format') or 'csv', _rc(req)
    make = lambda: rc.export(kind, fmt, options=args.get('options'), filt=_by_either_name(rc, args.get('filter')), names=aliases(rc.session).first())
    if args.get('async'):
        return req.job('export', lambda job: {'bytes': len(make())})
    text = make()
    return Reply(text.encode('utf-8'),
                 content_type='text/csv; charset=utf-8' if fmt == 'csv' else 'application/json',
                 headers={'Content-Disposition': 'attachment; filename="rcprobe-%s.%s"' % (kind, fmt)})


def _neighbours(req):
    b = req.body
    rc = _rc(req)

    def run(job=None):
        if job is not None:
            _planned(job, C_STAGES)
        got, kind = rc.neighbours(top=int(b.get('top') or 8), cancelled=job.cancelled if job else None, **_selection(rc, b)), NetClassifier(b.get('classes'))
        return dict(got, neighbours=[dict(row, netClass=None if row['net'] == 'substrate' else kind(row['net'])) for row in got['neighbours']])
    return req.job('neighbours', run) if b.get('async') else run()


def _quick(req):
    b, session = req.body, req.session()
    names = aliases(session)
    net = names.resolve(b['net']) if b.get('net') is not None else None
    view = session.with_electrical(b.get('tech'))
    parts = b['parts'] if b.get('parts') is not None else ['c', 'r']
    indices = b.get('indices')
    if net is None and b.get('instance'):
        net = net_of_coil(session, b['instance'])

    def run(job=None):
        if job is not None:
            _planned(job, *[stages for part, stages in (('c', C_STAGES), ('r', R_STAGES)) if part in parts])
        got = view.feature('rcprobe.quick', QuickQueries).quick(
            net, indices, top=int(b.get('top') or 5), accuracy=b.get('accuracy') or 'coarse', parts=parts,
            classes=b.get('classes'), cancelled=job.cancelled if job else None, tier=b.get('tier') or 'quick',
            names=b.get('names') or ())
        return dict(got, aliases=names.table()['version'])
    return req.job('quick', run) if b.get('async') else run()


def _net_names(req):
    session = req.session()
    if req.body.get('prepare', True):                         # a net is about to be asked for; not when an extraction is: that has its own order
        session.feature('rcprobe.quick', QuickQueries).prepare()
    if 'namesFrom' not in req.body:
        return net_names(session)
    report = aliases(session).read(req.body['namesFrom'])
    return dict(net_names(session), namesFrom=report)


def _net_row(req):
    b, rc = req.body, _rc(req)
    net = aliases(req.session()).resolve(b.get('net'))

    def run(job=None):
        if job is not None:
            _planned(job, {'prepare': 1.0, 'waiting': 0.0}, C_STAGES, R_STAGES)
        return net_row(rc, net, b.get('options'))
    return req.job('net-row', run) if b.get('async') else run()


def register(pack):
    from . import doctor, ui
    pack.feature(RcQueries)
    pack.route('POST', '/r', _query('r', _resistance), root=True)
    pack.route('POST', '/c', _query('c', _capacitance), root=True)
    pack.route('POST', '/summary', _query('summary', _summary), root=True)
    pack.route('POST', '/table', _table, root=True)
    pack.route('GET', '/export', _export, root=True)
    pack.route('POST', '/export', _export, root=True)
    pack.route('POST', '/neighbours', _neighbours, root=True)
    pack.route('POST', '/net-of', lambda req: req.feature().net_of(req.body.get('indices')), root=True)
    pack.route('POST', '/quick', _quick, root=True)
    pack.route('POST', '/net-names', _net_names, root=True)
    pack.route('POST', '/net-row', _net_row, root=True)
    pack.route('GET', '/table-state', lambda req: table_state(req.feature()), root=True)
    pack.route('GET', '/aliases', lambda req: aliases(req.session()).table(), root=True)
    pack.route('POST', '/aliases', lambda req: aliases(req.session()).set(req.body.get('source'), req.body.get('nets')), root=True)
    ui.register(pack)
    pack.doctor(doctor.items)
