"""What long work says about itself: stages, amounts, the time left."""
import io
import sys
import threading
import time

import numpy as np

from probecore import jobs, progress, solver
from probecore.cliutil import watched
from probecore.errors import ProbeError
from probecore.service import make_server
from rcprobe import api, cap
from rcprobe.effort import efforts
from rcprobe.table import Work
from tests.test_api import LAYOUT, TECH, _req


def _until(done, seconds=60.0):
    stop = time.time() + seconds
    while not done():
        assert time.time() < stop
        time.sleep(0.005)


def test_nobody_listens_or_a_job_does():
    progress.stage('x')
    progress.count(1, 2)
    assert progress.current() is None

    def work(job):
        progress.stage('first')
        progress.count(3, 4, 'three')
        first = job.to_dict()
        progress.stage('second')
        return first, job.to_dict()
    job = jobs.Job('x', work)
    job.wait()
    first, second = job.result
    assert (first['stage'], first['done'], first['total'], first['detail']) == ('first', 3, 4, 'three')
    assert (second['stage'], second['done'], second['total']) == ('second', 0, 0) and 'detail' not in second


def test_done_means_all_of_it():
    """The last count comes from between two steps; who sees the job done does not see something missing."""
    def work(job):
        job.progress(44, 52)
        return 'x'
    job = jobs.Job('x', work, reply_result=False)
    assert job.wait() == 'done'
    assert (job.to_dict()['done'], job.to_dict()['total']) == (52, 52) and 'etaS' not in job.to_dict()

    def fails(job):
        job.progress(44, 52)
        raise ProbeError('RCP-E5000', 'eight are missing')
    job = jobs.Job('x', fails)
    assert job.wait() == 'error' and job.to_dict()['done'] == 44
    job = jobs.Job('x', lambda job: (job.progress(44, 52), job.cancel()))
    assert job.wait() == 'cancelled' and job.to_dict()['done'] == 44


class _Terminal(io.StringIO):
    def isatty(self):
        return True


def test_a_command_line_says_what_it_is_doing():
    for out in (io.StringIO(), _Terminal()):
        stdout, results = sys.stdout, io.StringIO()
        sys.stdout = results
        try:
            with watched(out, quiet=0.02, line=0.02):
                progress.stage('nets')
                progress.count(45, 100, '3 of 7 nets')
                _until(lambda: '45 %' in out.getvalue())
                print('the result')
                said = out.getvalue()
                progress.count(90, 100)
                time.sleep(0.1)
                print('more of it')
        finally:
            sys.stdout = stdout
        assert results.getvalue() == 'the result\nmore of it\n' and out.getvalue() == said, 'nothing between the results'
        assert 'nets: 45 %, 3 of 7 nets' in said and said.endswith('\r' if out.isatty() else '\n')
    out = io.StringIO()
    with watched(out):                                  # what is done at once needs no words
        pass
    assert out.getvalue() == '' and sys.stdout is stdout


def test_time_left_only_when_there_is_something_to_go_by():
    assert progress.remaining(10.0, 5, 100) is None            # too little done
    assert progress.remaining(0.2, 50, 100) is None            # too short
    assert progress.remaining(10.0, 0, 0) is None              # nobody knows how much there is
    assert progress.remaining(10.0, 25, 100) == 30.0


def test_who_waits_for_somebody_elses_work_tells_what_that_one_does():
    mine, other = progress.Task(), progress.Task()
    other.enter('read')
    with progress.on(mine), progress.waiting(other):
        assert mine.to_dict()['stage'] == 'read'
    assert 'stage' not in mine.to_dict()


def test_a_plan_makes_one_share_of_all_stages():
    task = progress.Task()
    task.plan(fields=9.0, sums=1.0, mesh=4.0, solve=6.0)
    seen = []
    for stage, done, total in (('fields', 0, 0), ('fields', 0.99, 1.0), ('sums', 0, 0), ('mesh', 0, 0), ('mesh', 0, 0), ('fields', 0, 0), ('solve', 0, 0), ('solve', 0.5, 1.0)):
        if stage != task.stage:
            task.enter(stage)
        task.count(done, total)
        seen.append(task.to_dict().get('share') or 0.0)
    assert seen == sorted(seen) and seen[1] < 0.5 and abs(seen[-1] - 0.85) < 1e-9      # C alone is less than half of it
    assert task.eta() is None


def test_solvers_tell_how_far_they_are():
    n = 80
    ids = np.arange(n * n).reshape(n, n)
    i = np.concatenate([ids[:, :-1].ravel(), ids[:-1].ravel()])
    j = np.concatenate([ids[:, 1:].ravel(), ids[1:].ravel()])
    parts = []
    solver.solve_ports(n * n, i, j, np.ones(len(i)), [ids[0, :3], ids[-1, :3], ids[:3, -1]], backend='numpy-elimination', report=parts.append)
    assert len(parts) >= 2 and all(0.0 <= part <= 1.0 for part in parts) and parts == sorted(parts)


def test_parts_with_a_speed_of_their_own():
    work = Work({'r': ('c', 10.0)}, c=100.0, r=5.0)
    assert work.left() is None
    now = [work.last]
    clock, time.time = time.time, lambda: now[0]
    try:
        for done in range(10, 60, 10):
            now[0] += 1.0
            work.at('c', done)
        # 0.1 s for a unit of c; one of r is taken for ten of them
        assert abs(work.expected() - (5.0 + 5.0)) < 0.2 and work.left() == round(work.expected(), 1)
        now[0] += 5.0
        work.at('c', 100.0)
        now[0] += 0.5
        work.at('r', 2.5)
        assert abs(work.expected() - 0.5) < 0.2                    # by now its own speed is known
        now[0] += 0.5
        work.at('r', 5.0)
        assert work.left() is None and work.share() == 1.0
    finally:
        time.time = clock


def test_work_in_pieces_gives_the_same_and_tells_how_far_it_is():
    s = api.open_layout(LAYOUT, tech=TECH)
    m = cap.model(s.net_ix)
    whole = m.weigh(m.everything())
    assert whole > 0 and abs(sum(v.sum() for v in efforts(m, m.everything()).values()) - whole) < 1e-6 * whole
    parts, size = [], cap.PIECE
    try:
        cap.PIECE = whole / 7.0
        m.ensure(m.everything(), progress=parts.append)
    finally:
        cap.PIECE = size
    assert len(parts) > 5 and parts == sorted(parts) and abs(parts[-1] - 1.0) < 1e-9
    assert m.weigh(m.everything()) == 0
    other = cap.Evaluated(s.net_ix, 'coarse')
    other.ensure(other.everything())
    a, b = cap.by_component(m), cap.by_component(other)
    assert all(abs(a[c]['total'] - b[c]['total']) <= 1e-12 * max(b[c]['total'], 1.0) for c in b)


def test_a_table_says_where_it_is():
    s = api.open_layout(LAYOUT, tech=TECH)
    state = s.table_state({})
    said = []
    state.start()
    job = state.job

    def look():
        said.append(job.to_dict())
        return job.state != 'running'
    _until(look)
    stages = [row.get('stage') for row in said if row['state'] == 'running']
    assert set(stages) <= {'prepare', 'nets', None} and stages == sorted(stages, key=[None, 'prepare', 'nets'].index)
    shares = [row['done'] for row in said if row.get('stage') == 'nets' and row['state'] == 'running']
    assert shares == sorted(shares)
    last = said[-1]
    assert last['state'] == 'done' and last['done'] == last['total'] and 'etaS' not in last
    if state.refining is not None:
        assert last['next'] == state.refining.id
        state.refining.wait()
        assert state.refining.to_dict()['state'] == 'done'
    answer = s.table('nets')
    assert 'progress' not in answer and answer['pendingNets'] == 0


def test_requests_as_jobs_over_http():
    httpd = make_server(port=0, packs=['rcprobe'])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = 'http://127.0.0.1:%d' % httpd.server_address[1]

    def ask(path, body):
        """The result, waited for as a client does."""
        st, got = _req(base, 'POST', path, dict(body, **{'async': True}))
        assert st == 202 and got['jobId']
        _until(lambda: _req(base, 'GET', '/jobs/' + got['jobId'])[1]['state'] != 'running')
        return _req(base, 'GET', '/jobs/' + got['jobId'])[1]
    try:
        opened = ask('/session', {'layoutPath': LAYOUT, 'techPath': TECH})['result']
        st, same = _req(base, 'POST', '/session', {'layoutPath': LAYOUT, 'techPath': TECH, 'async': True, 'patience': 1.0})
        assert st == 200 and same['sessionId'] == opened['sessionId'] and same['reused']
        sid = opened['sessionId']
        row = ask('/net-row', {'sessionId': sid, 'net': 'OUT', 'options': {'accuracy': 'fine'}})
        assert row['share'] == 1.0 and row['result']['row']['rPinToPinOhm'] > 0
        near = ask('/neighbours', {'sessionId': sid, 'net': 'OUT', 'top': 3})['result']
        assert near['neighbours'] == _req(base, 'POST', '/neighbours', {'sessionId': sid, 'net': 'OUT', 'top': 3})[1]['neighbours']
        assert ask('/net-row', {'sessionId': sid, 'net': 'OUT'})['result']['row']['cTotalFF'] > 0
        assert ask('/export', {'sessionId': sid, 'kind': 'couplings', 'format': 'csv'})['result']['bytes'] > 100
        wrong = ask('/net-row', {'sessionId': sid, 'net': 'NOPE'})
        assert wrong['state'] == 'error' and wrong['error']['code'] == 'RCP-E2001'
    finally:
        httpd.shutdown()
        httpd.server_close()
