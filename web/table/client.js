// Thin client of the RCprobe HTTP API. The transport hides where the backend lives:
//   RCprobe's window: same origin (`fetch('/table', …)`);
//   viewer mode:      the viewer's proxy (`api.backend.json('/table', …)`).
import { endTask, patchOf } from './progress.js';

export function httpTransport(base = '') {
  const prefix = base.replace(/\/$/, '');
  async function json(path, body) {
    const response = await fetch(prefix + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const payload = await response.json().catch(() => null);
    if (!response.ok) throw Object.assign(new Error(payload?.error?.message || `HTTP ${response.status}`), { code: payload?.error?.code || `HTTP-${response.status}` });
    return payload;
  }
  return { json, fetch: (path, init) => fetch(prefix + path, init) };
}

/** Transport over the viewer's extension API. */
export const viewerTransport = (api) => ({
  json: (path, body) => (body === undefined ? api.backend.json(path) : api.backend.json(path, body)).catch((error) => { throw backendError(error); }),
  fetch: (path, init) => api.backend.fetch(path, init),
});

/** An error answer with the backend's own code: the viewer puts its prefix before the codes it does not know. */
export function backendError(error) {
  const own = /^VL3D-(RCP-E\d+)$/.exec(error?.code || '');
  return own ? Object.assign(new Error(error.message, { cause: error }), { code: own[1] }) : error;
}

/** Waits, or until `signal` aborts: a cancelled job is told at once, not after the next poll. */
const pause = (ms, signal) => new Promise((resolve) => {
  const done = () => { clearTimeout(timer); signal?.removeEventListener('abort', done); resolve(); };
  const timer = setTimeout(done, ms);
  signal?.addEventListener('abort', done);
});

/** Seconds the service may take for an answer before it gives a job to ask about instead: most answers need no second request. */
const PATIENCE = 0.06;

const lostSession = (error) => error?.code === 'RCP-E4004' && /unknown session/.test(error.message || '');

/**
 * `reopen(lostId)` (optional) opens the session again when the service no longer has it - it was restarted, or
 * keeps newer layouts - and resolves to the new id; the request is then repeated once. `tasks` (optional): the task area.
 */
export function createClient(transport, { reopen = null, tasks = null } = {}) {
  async function post(path, body) {
    try {
      return await transport.json(path, body);
    } catch (error) {
      if (!reopen || !body?.sessionId || !lostSession(error)) throw error;
      return transport.json(path, { ...body, sessionId: await reopen(body.sessionId) });
    }
  }
  const cancel = (id) => transport.fetch(`/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' });
  /** Asks about a job until it has its result; `report(job)` hears every answer. Cancelled when `signal` aborts. */
  async function finish(start, { signal, interval, report }) {
    if (!start?.jobId) return start;
    let job = start;
    for (;;) {
      if (signal?.aborted) { await cancel(start.jobId).catch(() => {}); throw Object.assign(new Error('cancelled'), { code: 'RCP-E0499' }); }
      if (job.state === 'done') return job.result;
      if (job.state === 'error') throw Object.assign(new Error(job.error?.message || 'error'), { code: job.error?.code });
      if (job.state === 'cancelled') throw Object.assign(new Error('cancelled'), { code: 'RCP-E0499' });
      report?.(job);
      await pause(interval, signal);
      if (!signal?.aborted) job = await transport.json(`/jobs/${start.jobId}`);
    }
  }
  /**
   * A request that may take a while, as a background job: resolves with its result. `task`: what `tasks.start` takes; the wait is then shown
   * in the task area, with Cancel if `task.cancel` is given. `lost: false`: not to be repeated on another session.
   */
  async function runJob(path, body, { signal, interval = 150, task = null, report = null, lost = true } = {}) {
    const row = task && tasks ? tasks.start(task) : null;
    try {
      const start = await (lost ? post : transport.json)(path, { ...body, async: true, patience: PATIENCE });
      const result = await finish(start, { signal, interval, report: (job) => { row?.update(patchOf(job, task.stages)); report?.(job); } });
      row?.done();
      return result;
    } catch (error) { if (row) endTask(row, error); throw error; }
  }
  return {
    session: (body, options) => runJob('/session', body, { ...options, lost: false }),
    table: (body) => post('/table', body),
    job: (id) => transport.json(`/jobs/${encodeURIComponent(id)}`),
    cancel,
    neighbours: (body, options) => runJob('/neighbours', body, options),
    terminals: (body) => post('/terminals', body),
    netShapes: (body) => post('/net-shapes', body),
    netOf: (body) => post('/net-of', body),
    /** What belongs to a net in 3D: { shapeIndices, joint } with the coil it ends in. */
    netMetal: (body) => post('/quick', { ...body, parts: [] }),
    netNames: (body) => post('/net-names', body),
    netRow: (body, options) => runJob('/net-row', body, options),
    /** The table as configured (options, technology, filter) as a CSV or JSON download; waits for missing values. */
    async exportFile({ kind, format, ...body }) {
      const wanted = Object.fromEntries(Object.entries({ kind, format, ...body }).filter(([, value]) => value != null));
      const stop = new AbortController();
      try {
        await runJob('/export', wanted, { signal: stop.signal, interval: 300, task: { id: 'export', title: `Exporting ${kind} as ${format.toUpperCase()}`, cancel: () => stop.abort() } });
      } catch (error) { if (error.code === 'RCP-E0499') return; throw error; }
      const response = await transport.fetch('/export', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(wanted) });
      if (!response.ok) { const payload = await response.json().catch(() => null); throw Object.assign(new Error(payload?.error?.message || `export failed (HTTP ${response.status})`), { code: payload?.error?.code }); }
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = `rcprobe-${kind}.${format}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 2000);
    },
    runJob,
  };
}
