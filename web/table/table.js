// The parasitics table (nets or couplings): kit.table over POST /table, with the background job behind it.
// Used with the viewer's kit in the parasitics mode and with the copy in web/kit in RCprobe's own window.
import { DEFAULT_SORT, GROUPINGS, columnsFor, draftOf, jobsOf, pageOf, progressText, rowKey, rowState, tableRequest } from './columns.js';

const NOUN = { nets: 'net', couplings: ['pair', 'pairs'] };

/** The service searches the layout's names: a schematic name in the search box is translated. */
function byLayoutName(request, names) {
  const net = request.search && !/[*?]/.test(request.search) && names?.find(request.search, 1)[0];
  return net && net.names?.some((name) => name.toUpperCase() === request.search.trim().toUpperCase()) ? { ...request, search: net.net } : request;
}

/**
 * @param {object} kit  api.ui.kit, or createKit() of web/kit
 * @param {HTMLElement} container
 * @param {object} o  { kind, client, sessionId(), options()?, tech()?, storage?, view?: { sort, groupBy, search },
 *                      compact?: columns for a narrow place, names?: createNames() of the modes, rowActions?, onSelect(row, kind), onActivate?(row, kind), onRowUpdate?(row, kind), onStatus?(state),
 *                      onJobs?({ table, draft, columns }): the ids of the jobs that run behind the table }
 * `onStatus` gets { total, pending, nets, missing, cancelled, job, error, text }.
 */
export function createParasiticsTable(kit, container, o) {
  const { kind, client } = o;
  const view = o.view || {};
  let last = { sort: view.sort || null, search: view.search || null, groupBy: view.groupBy || null };
  let answer = null;
  let job = null;
  let resume = true;              // the first request of a table starts the job even if it was cancelled before
  let wanted = 0;                 // counts what the user or a caller selects, so that an older search ends
  let gone = false;

  const settings = () => ({ options: o.options ? o.options() : null, tech: o.tech ? o.tech() : null });
  /** "draft" in the table's own bar, wherever the table is. */
  let badge = null;
  const mark = (draft) => {
    if (Boolean(draft) === Boolean(badge)) return;
    if (!draft) { badge.remove(); badge = null; return; }
    badge = kit.badge('draft', { kind: 'warn', title: 'Preliminary values: the tables of this technology are used for the first time and still being made. The final values replace these by themselves.' });
    badge.classList.add('rcp-draft');
    container.querySelector('.vl3d-kit-table-bar')?.append(badge);
  };
  const report = (error = null) => {
    if (gone || !o.onStatus) return;
    const page = answer ? pageOf(answer) : { total: 0, pending: 0 };
    const state = { total: page.total, pending: page.pending, nets: answer?.nets ?? page.total, missing: answer ? Math.max(answer.pendingNets || 0, answer.pendingR || 0) : 0,
      cancelled: answer?.jobState === 'cancelled' && (answer.pendingNets > 0 || answer.pendingR > 0), job: page.pending ? job : null, etaS: answer?.etaS, stage: answer?.stage, draft: draftOf(answer), memory: answer?.memory || null, error: error || (answer?.jobState === 'error' && answer.error) || null };
    mark(state.draft);
    o.onStatus({ ...state, text: progressText(state) });
  };

  const source = {
    async page(request) {
      const again = resume;
      resume = false;
      if (!request.locate) last = { sort: request.sort, search: request.search, groupBy: request.groupBy };
      const body = tableRequest({ sessionId: o.sessionId(), kind, request: byLayoutName(request, o.names), ...settings(), resume: again });
      let got;
      try { got = await client.table(body); } catch (error) { resume = again; throw error; }
      answer = got;
      job = got.draft && got.jobState === 'done' ? got.draft : got.progress || null;
      o.onJobs?.(jobsOf(got));
      return pageOf(got);
    },
  };
  const download = (format, label) => ({ label, run: ({ request }) => client.exportFile({ sessionId: o.sessionId(), kind, format, ...settings(), filter: request.search ? { search: request.search } : null }) });

  const table = kit.table(container, {
    noun: NOUN[kind], label: kind === 'couplings' ? 'Coupling capacitance between nets' : 'Parasitics per net',
    storage: o.storage, columns: columnsFor(kind, { compact: o.compact, names: o.names }), rowKey: (row) => rowKey(row, kind), source,
    sort: view.sort || DEFAULT_SORT[kind], groupings: GROUPINGS[kind], ...(view.groupBy ? { groupBy: view.groupBy } : {}),
    search: { placeholder: kind === 'couplings' ? 'Find net in pairs  (OUT*, *_N)' : 'Find net  (OUT*, *_N)', label: kind === 'couplings' ? 'Find couplings by net name' : 'Find net by name', value: view.search || '' },
    rowState: (row) => rowState(row, kind), rowActions: o.rowActions,
    exports: [download('csv', 'CSV (spreadsheet)'), download('json', 'JSON (rcprobe.table.v1)')],
    onSelect: (row) => { wanted += 1; o.onSelect?.(row, kind); }, onActivate: (row) => o.onActivate?.(row, kind), onRowUpdate: (row) => o.onRowUpdate?.(row, kind),
    onStatus: ({ error }) => report(error),
  });

  return {
    kind,
    element: table.element,
    selectedRow: table.selectedRow,
    /**
     * Selects a net ({ net }) or a pair ({ net, other }; without `other` the first pair of the net); resolves to
     * whether there is such a row. A pair gets its row only when one of its nets is computed: then wait, unless a row
     * is selected or looked for in the meantime.
     */
    async locate(target, options) {
      const mine = ++wanted;
      while (!gone && mine === wanted) {
        if (await table.locate(target, options)) return true;
        if (kind !== 'couplings' || !(answer?.pendingNets > 0) || answer.jobState === 'cancelled') return false;
        await new Promise((resolve) => { setTimeout(resolve, 400); });
      }
      return false;
    },
    setSearch: table.setSearch,
    clearSelection() { wanted += 1; table.clearSelection(); },
    focus: table.focus,
    /** Sort, search and grouping as they are now: hand it back as `view` to build the same table again. */
    view: () => ({ ...last }),
    /** Other options or technology: fetch everything again, keep the view and the selection. */
    reload() { resume = true; table.reload(); },
    async cancel() {
      const ids = [answer?.jobId, ...Object.values(answer?.columnJobs || {})].filter(Boolean);
      await Promise.all(ids.map((id) => client.cancel(id).catch(() => {})));
      table.refresh();
    },
    refresh: () => table.refresh(),
    resume() { resume = true; table.refresh(); },
    destroy() { gone = true; table.destroy(); },
  };
}
