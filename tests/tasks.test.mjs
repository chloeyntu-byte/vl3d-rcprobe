// The task area: what the backend says about a job is what a row shows; rows start, go on and end with the work.
import assert from 'node:assert/strict';
import test from 'node:test';
import { createTaskBoard } from '../web/kit/task-model.js';
import { createClient } from '../web/table/client.js';
import { EXTRACTION, INDEXED, createFollower, followTable, patchOf, together } from '../web/table/progress.js';

const row = (board, id) => board.list().find((task) => task.id === id);

test('a job in a row: counts, shares and stages as they are; no time left is said, not guessed', () => {
  assert.deepEqual(patchOf({ stage: 'nets', done: 0.4, total: 1, detail: '3 of 9 nets', etaS: 5 }, INDEXED), { stage: 'nets', fraction: 0.4, detail: '3 of 9 nets', etaS: 5 });
  assert.deepEqual(patchOf({ stage: 'tables', done: 30, total: 90 }), { done: 30, total: 90, detail: 'Edge tables of the technology', etaS: null });
  assert.deepEqual(patchOf({ stage: 'mesh', done: 0, total: 0 }), { fraction: null, detail: 'Resistance: mesh', etaS: null });
  assert.deepEqual(patchOf({ stage: 'mesh', done: 3, total: 9, share: 0.2 }), { fraction: 0.2, detail: 'Resistance: mesh', etaS: null }, 'of the whole, where that is known');
  // C is as good as ready, R is not: the row is as far as R
  const [c, r] = [{ stage: 'fields', done: 0.99, total: 1, share: 0.99, etaS: 3 }, { stage: 'solve', done: 0, total: 0, share: 0.4, detail: '9,342 unknowns' }];
  assert.deepEqual(together([c, r]), { fraction: 0.4, etaS: null, detail: 'Capacitance, Resistance: solving · 9,342 unknowns' });
  assert.deepEqual(together([{ state: 'done' }, r]), { fraction: 0.4, etaS: null, detail: 'Resistance: solving · 9,342 unknowns' });
  assert.deepEqual(together([{}, c]), { fraction: null, etaS: null, detail: 'Capacitance' }, 'one has not said anything yet');
});

test('a request as a job: its row follows it, ends with it, stays when it failed', async () => {
  const board = createTaskBoard();
  const seen = [];
  const answers = { '/jobs/a': [{ jobId: 'a', state: 'running', stage: 'mesh', done: 0, total: 0 }, { jobId: 'a', state: 'done', result: { R: 1 } }],
    '/jobs/b': [{ jobId: 'b', state: 'error', error: { code: 'RCP-E5000', message: 'broken' } }], '/jobs/c': [{ jobId: 'c', state: 'error', error: { code: 'RCP-E2001', message: 'no metal' } }] };
  const transport = { json: async (path, body) => { if (body) return { jobId: body.net, state: 'running', done: 0, total: 0 }; seen.push(row(board, 'r')?.detail); return answers[path].shift(); }, fetch: async () => {} };
  const client = createClient(transport, { tasks: board });
  const ask = (net) => client.runJob('/r', { net }, { interval: 1, task: { id: 'r', title: net } });
  assert.deepEqual(await ask('a'), { R: 1 });
  assert.equal(row(board, 'r').state, 'done');
  assert.ok(seen.includes('Resistance: mesh'));
  await assert.rejects(ask('b'), /broken/);
  assert.deepEqual([row(board, 'r').state, row(board, 'r').message.includes('broken')], ['failed', true]);
  await assert.rejects(ask('c'), /no metal/);
  assert.equal(row(board, 'r').state, 'cancelled', 'an answer, not a failure');
  const at = await createClient({ json: async (path, body) => ({ R: body.patience }) }, { tasks: board }).runJob('/r', { net: 'x' });
  assert.ok(at.R > 0 && at.R < 1, 'an answer that is there at once needs no job');
});

test('an extraction: one row from the click to the last net, another one for the final values, each job once', async () => {
  let clock = 0;                                              // a second from one report to the next
  const board = createTaskBoard({ now: () => clock });
  const nets = (ready, etaS) => ({ state: 'running', stage: 'nets', done: ready / 8, total: 1, detail: `${ready} of 8 nets`, etaS });
  const steps = { t: [{ state: 'running', stage: 'prepare', done: 0, total: 0 }, nets(2, 9), nets(3, 8), nets(4, 7), { state: 'done', next: 'f' }],
    f: [{ state: 'running', stage: 'tables', done: 10, total: 100, etaS: 20 }, { state: 'done' }] };
  const log = [];
  let ended;
  const all = new Promise((resolve) => { ended = resolve; });
  const client = { job: async (id) => steps[id].shift() };
  const follow = createFollower(board, client, { wait: async () => {
    for (const task of board.list()) if (task.state === 'running') log.push([task.id, task.stage, task.fraction && Math.round(task.fraction * 100), task.detail, task.etaS && Math.round(task.etaS)]);
    clock += 1000;
    if (!steps.f.length) return;
    if (steps.f.length === 1) setTimeout(ended, 5);
  } });
  const run = { key: 'L', row: board.start({ ...EXTRACTION }) };
  run.row.update({ stage: 'index' });
  followTable(follow, { table: 't', draft: null, columns: {} }, run);
  followTable(follow, { table: 't', draft: null, columns: {} }, run);
  await all;
  assert.deepEqual(log, [['full', 'prepare', 36, '', null], ['full', 'nets', 59, '2 of 8 nets', null], ['full', 'nets', 66, '3 of 8 nets', null],
    ['full', 'nets', 73, '4 of 8 nets', 7], ['final', 'tables', 6, '', null]], 'every estimate is passed on; the task area shows the time left once they agree');
  assert.deepEqual([row(board, 'full').state, row(board, 'final').state], ['done', 'done']);
  const known = { key: 'L', row: board.start({ ...EXTRACTION }) };
  followTable(follow, { table: null, draft: null, columns: {} }, known);
  assert.equal(row(board, 'full').state, 'done', 'everything was known already');
});

test('a job that cannot be asked about any more, or that was stopped', async () => {
  const board = createTaskBoard();
  const wait = async () => {};
  const steps = [{ state: 'running', done: 0, total: 0 }, new Error('gone')];
  steps[1].code = 'RCP-E4004';
  await createFollower(board, { job: async () => { const next = steps.shift(); if (next instanceof Error) throw next; return next; } }, { wait })('x', { id: 'full', title: 'x' });
  assert.equal(row(board, 'full').state, 'failed');
  const other = [{ state: 'running', done: 0, total: 0 }, { state: 'cancelled' }];
  await createFollower(board, { job: async () => other.shift() }, { wait })('y', { id: 'full', title: 'y' });
  assert.equal(row(board, 'full').state, 'cancelled');
});
