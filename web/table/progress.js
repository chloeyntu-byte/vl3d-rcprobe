// The waits of RCprobe in the task area: `api.ui.tasks` in the viewer, the copy of it (web/kit/task-area.js) in RCprobe's own
// window. What is shown is what GET /jobs/<id> says (docs/API.md, "Progress"); nothing is estimated here.
import { errorText } from './format.js';

/** Stages of the backend's jobs, with the part of the time each usually takes. */
export const INDEXING = [{ id: 'read', label: 'Reading the layout', weight: 8 }, { id: 'shapes', label: 'Shapes', weight: 1 }, { id: 'connect', label: 'Connections', weight: 1 }, { id: 'names', label: 'Net names', weight: 1 }];
const LABELS = { fields: 'Capacitance', sums: 'Capacitance: adding up', mesh: 'Resistance: mesh', solve: 'Resistance: solving', spacing: 'Spacings', prepare: 'Preparing', waiting: 'Waiting for the extraction', nets: 'Nets', tables: 'Edge tables of the technology',
  ...Object.fromEntries(INDEXING.map(({ id, label }) => [id, label])) };
export const stageLabel = (id) => LABELS[id] || id || '';
export const labelled = (...ids) => ids.map((id) => ({ id, label: stageLabel(id) }));

/** What a job says -> what its row in the task area gets: `etaS: null` when the backend cannot tell; the stage in words for a row that has no `stages`
 * (pure; tested). */
export function patchOf(job, stages = null) {
  const { stage, done, total, detail, share, etaS } = job || {};
  // `share`: of all the job does, where the backend knows its stages beforehand
  const amount = share != null ? { fraction: share } : total > 1 ? { done, total } : { fraction: total > 0 ? done / total : null };          // a share is no count
  const listed = stages?.some(({ id }) => id === stage);
  return { ...(listed ? { stage } : {}), ...amount, detail: [listed ? '' : stageLabel(stage), detail].filter(Boolean).join(' · '), etaS: etaS ?? null };
}
/** Jobs side by side in one row (pure; tested): it is as far as the one that is behind, and says what still runs. */
export function together(jobs) {
  const running = jobs.filter((job) => job && job.state !== 'done');
  const words = running.map((job) => [stageLabel(job.stage), job.detail].filter(Boolean).join(' · '));
  const known = running.every((job) => job.share != null);
  return { fraction: known ? Math.min(1, ...running.map((job) => job.share)) : null, etaS: null, detail: words.filter(Boolean).join(', ') };
}

/** The rows of a full extraction: the table with every net, then the final values where that was a draft; single columns. */
export const EXTRACTION = { id: 'full', title: 'Full extraction', stages: [{ id: 'index', label: 'Indexing', weight: 4 }, { id: 'prepare', label: 'Preparing', weight: 1 }, { id: 'nets', label: 'Extracting', weight: 6 }] };
/** The layout was indexed before: that is no part of the wait. */
export const INDEXED = EXTRACTION.stages.slice(1);
const FINAL = { id: 'final', title: 'Final values', stages: [{ id: 'tables', label: 'Edge tables of the technology', weight: 6 }, { id: 'nets', label: 'All nets again', weight: 4 }] };
/** The tables of a technology that is new here, prepared in the background while Quick already shows rough values. */
export const TABLES = { id: 'tables', title: 'Preparing tables of the technology' };
const COLUMNS = { minSpacingUm: 'Spacings of the pairs', rToFarthestTerminalOhm: 'R to the farthest device' };
/** Follows the jobs behind a table (`onJobs` of createParasiticsTable); `run` is what one extraction is: { row?, key }; `onEnd` when one is done. */
export function followTable(follow, { table, draft, columns }, run, onEnd = () => {}) {
  const row = run.row;
  run.row = null;
  const spec = { ...EXTRACTION, stages: INDEXED, kind: `full ${run.key}`, cancel: run.cancel };
  if (table) follow(table, spec, { task: row, next: FINAL, onEnd }); else row?.done();
  if (draft) follow(draft, FINAL, { onEnd });
  for (const [key, id] of Object.entries(columns)) follow(id, { id: `column ${key}`, title: COLUMNS[key] || key });
}

/** The net or the shapes that were asked for do not have it: that is an answer, which the panel shows, and no failure. */
const answered = (error) => /^RCP-E2/.test(error?.code || '');
export function endTask(task, error) {
  if (error.code === 'RCP-E0499' || answered(error)) task?.cancelled(answered(error) ? errorText(error) : ''); else task?.fail(errorText(error));
}

/**
 * Jobs that go on by themselves (the extraction, its final values, a column) are followed to their end, whatever is on screen meanwhile.
 * `follow(jobId, spec, { task?, onEnd? })`: `spec` starts the row unless `task` is one that is there already. A job is followed once.
 */
export function createFollower(tasks, client, { interval = 400, wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); }) } = {}) {
  const followed = new Set();
  return async function follow(jobId, spec, { task = null, onEnd = () => {}, next = null } = {}) {
    if (!jobId || followed.has(jobId)) return;
    followed.add(jobId);
    let row = task?.active ? task : null;
    let lost = 0;
    for (;;) {
      let job = null;
      try { job = await client.job(jobId); lost = 0; } catch (error) {
        lost += 1;
        if (error.code === 'RCP-E4004') { row?.fail('The analysis service was started again: this work is gone.'); return; }
        if (lost > 5) { row?.fail(errorText(error)); return; }
      }
      if (job) {
        row ||= job.state === 'running' ? tasks.start({ ...spec, elapsedS: job.elapsedSeconds }) : null;
        if (job.state !== 'running') {
          if (job.state === 'done') row?.done(job.next ? 'Preliminary values are there' : ''); else if (job.state === 'cancelled') row?.cancelled('Stopped'); else row?.fail(errorText(job.error || {}));
          onEnd(job);
          if (job.next && next) follow(job.next, next, { onEnd });
          return;
        }
        row.update(patchOf(job, spec.stages));
        if (!row.active) return;                              // the plugin was switched off, or a newer one has the row
      }
      await wait(interval);
    }
  };
}
