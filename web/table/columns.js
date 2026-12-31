// What the two parasitics tables contain, for kit.table: columns, groupings, row states, and the translation
// between the kit's page requests and POST /table. No DOM here; node tests drive every rule (tests/table.test.mjs).
import { capText } from './format.js';

const CLASS_BADGE = { ground: 'neutral', floating: 'neutral', power: 'warn' };

const NET_COLUMNS = [
  { key: 'net', title: 'Net', width: 170, fixed: true, grow: 2 },
  { key: 'netClass', title: 'Class', kind: 'badge', width: 76, value: (row) => (row.netClass ? { text: row.netClass, kind: CLASS_BADGE[row.netClass] || 'info' } : null) },
  { key: 'group', title: 'Module', width: 120, help: 'hierarchy prefix shared by every shape of the net' },
  { key: 'cTotalFF', title: 'C total', kind: 'cap', width: 92, pending: (row) => row.status === 'pending' },
  { key: 'cGroundFF', title: 'C → ground', kind: 'cap', width: 96, help: 'to nets of class "ground"; how C divides into ground, substrate and neighbours is less certain than C total', pending: (row) => row.status === 'pending' },
  { key: 'cSubstrateFF', title: 'C → sub', kind: 'cap', width: 86, help: 'to the substrate (an ideal plane); how C divides into ground, substrate and neighbours is less certain than C total', pending: (row) => row.status === 'pending' },
  { key: 'cCouplingFF', title: 'C coupling', kind: 'cap', width: 94, pending: (row) => row.status === 'pending',
    help: 'to every other net, seen from this net (the ground, substrate and coupling columns add up to C total)' },
  { key: 'cFloatingFF', title: 'C → fill', kind: 'cap', width: 86, hidden: true, help: 'part of C coupling: to floating metal (fill)', pending: (row) => row.status === 'pending' },
  { key: 'topAggressor', title: 'Top aggressor', width: 156, numeric: true, align: 'left', format: (value) => `${value.net} · ${capText(value.fF)}`,
    help: 'strongest non-ground neighbour, as in the Couplings table' },
  { key: 'rMaxOhm', title: 'R max', kind: 'ohm', width: 92, help: 'from the label (without one: from the driving transistors) to the device end that is hardest to reach, contacts and poly included; from where to where, or why there is none, is in the tooltip',
    pending: (row) => row.rStatus === 'pending', note: rNote },
  { key: 'rMedianOhm', title: 'R median', kind: 'ohm', width: 92, hidden: true, help: 'from the same start: the median over the device ends of the net', pending: (row) => row.rStatus === 'pending', note: rNote },
  { key: 'rPinToPinOhm', title: 'R pin–pin', kind: 'ohm', width: 100, hidden: true, help: 'between the two farthest pins / labels of the net, where it has two: mostly metal, not to be compared with R max',
    pending: (row) => row.rStatus === 'pending', note: rPinNote },
  { key: 'rToFarthestTerminalOhm', title: 'R label → far device', kind: 'ohm', width: 136, hidden: true, extra: true,
    help: 'from the net\'s label to the electrically farthest device contact on the net (computed while the column is shown)',
    pending: (row) => row.rFarthestStatus === 'pending', note: rFarNote },
  { key: 'shapeCount', title: 'Shapes', kind: 'count', width: 68 },
  { key: 'layerSet', title: 'Layers', width: 140 },
  { key: 'pins', title: 'Pins', kind: 'list', width: 120, hidden: true },
  { key: 'status', title: '', kind: 'status', help: 'row state' },
];

const COUPLING_COLUMNS = [
  { key: 'netA', title: 'Net A', width: 150, fixed: true, grow: true },
  { key: 'netB', title: 'Net B', width: 150, fixed: true, grow: true },
  { key: 'fF', title: 'C coupling', kind: 'cap', width: 96 },
  { key: 'minSpacingUm', title: 'Min spacing', kind: 'um', width: 108, help: 'smallest 3-D gap between the two conductors', pending: () => true },
  { key: 'layerPairs', title: 'Layer pairs', width: 220, grow: true, sortable: false, value: (row) => (row.layerPairs?.length ? row.layerPairs : null),
    format: (pairs) => pairs.slice(0, 3).map((pair) => `${pair.a}–${pair.b} ${capText(pair.fF)}`).join(' · ') },
  { key: 'status', title: '', kind: 'status', help: 'row state' },
];

/** A hierarchical name for a narrow column: its end tells one instance from another, so the beginning gives way. */
export function shortName(name, max = 20) {
  const text = String(name ?? '');
  if (text.length <= max) return text;
  const parts = text.split('/');
  let tail = parts.pop();
  while (parts.length && tail.length + parts.at(-1).length + 3 <= max) tail = `${parts.pop()}/${tail}`;
  return tail.length + 2 <= max ? `…/${tail}` : `…${tail.slice(1 - max)}`;
}

// What gives way first where the table is narrower than its columns (the highest number), see kit.table.
const PRIORITY = { shapeCount: 9, layerSet: 8, group: 7, netClass: 6, cSubstrateFF: 5, cGroundFF: 4, layerPairs: 4, cCouplingFF: 3, topAggressor: 2, minSpacingUm: 2 };
// Under the 3D view there is less room than in the window: what tells most comes first, the rest is optional.
const COMPACT = ['net', 'cTotalFF', 'rMaxOhm', 'cCouplingFF', 'topAggressor', 'cGroundFF', 'cSubstrateFF', 'netClass'];
/** Names as long as the column holds them; the tooltip has the whole name. */
const named = (max) => (given) => {
  const column = PRIORITY[given.key] ? { ...given, priority: PRIORITY[given.key] } : given;
  if (['net', 'netA', 'netB'].includes(column.key)) return { ...column, width: max * 7 + 18, format: (name) => shortName(name, max), note: (row) => row[column.key] };
  if (column.key !== 'topAggressor') return column;
  return { ...column, format: (value) => `${shortName(value.net, 13)} · ${capText(value.fF)}`, note: (row) => (row.topAggressor ? `${row.topAggressor.net} · ${capText(row.topAggressor.fF)}` : '') };
};
const COMPACT_COLUMNS = {
  nets: [...COMPACT.map((key) => NET_COLUMNS.find((column) => column.key === key)), ...NET_COLUMNS.filter((column) => !COMPACT.includes(column.key))
    .map((column) => (column.kind === 'status' ? column : { ...column, hidden: true }))].map(named(18)),
  couplings: COUPLING_COLUMNS.map(named(18)),
};

const WINDOW_COLUMNS = { nets: NET_COLUMNS.map(named(24)), couplings: COUPLING_COLUMNS.map(named(32)) };

/** Nets under the schematic's names where another plugin knows them; the tooltip has both. */
function renamed(column, names, max) {
  if (['net', 'netA', 'netB'].includes(column.key)) return { ...column, format: (name) => names.short(name, max), note: (row) => names.note(row[column.key]) };
  if (column.key !== 'topAggressor') return column;
  return { ...column, format: (value) => `${names.short(value.net, 13)} · ${capText(value.fF)}`, note: (row) => (row.topAggressor ? names.note(row.topAggressor.net) : '') };
}
export function columnsFor(kind, { compact = false, names = null } = {}) {
  const columns = (compact ? COMPACT_COLUMNS : WINDOW_COLUMNS)[kind];
  return names ? columns.map((column) => renamed(column, names, compact ? 18 : 24)) : columns;
}
export const GROUPINGS = {
  nets: [['module', 'Module'], ['netClass', 'Net class'], ['layerSet', 'Layer set']],
  couplings: [['layerPair', 'Dominant layer pair'], ['netClass', 'Class pair']],
};
export const DEFAULT_SORT = { nets: { key: 'cTotalFF', desc: true }, couplings: { key: 'fF', desc: true } };
export const rowKey = (row, kind) => (kind === 'couplings' ? `${row.netA}\u0000${row.netB}` : row.net);

/** Tooltip of the R cells: the end points of a value, or why there is none. */
export function rNote(row) {
  if (row.rMaxOhm != null) return `${row.rFrom} → ${row.rTo}${row.rNote ? `\n${row.rNote}` : ''}`;
  return row.rNote || (row.rStatus === 'pending' ? 'computing…' : 'not computed');
}
export function rPinNote(row) {
  if (row.rPinToPinOhm != null) return row.rPins ? row.rPins.join(' ↔ ') : '';
  return row.rPinNote || (row.rStatus === 'pending' ? 'computing…' : 'fewer than two labels');
}
export function rFarNote(row) {
  if (row.rToFarthestTerminalOhm != null) return row.rFarthest ? `${row.rFarthest.from} → ${row.rFarthest.to}` : '';
  return row.rFarthestNote || (row.rFarthestStatus === 'pending' ? 'computing…' : '');
}

export function rowState(row, kind) {
  if (row.status === 'error') return 'error';
  return row.status === 'pending' || row.status === 'partial' || (kind === 'nets' && row.rStatus === 'pending') ? 'pending' : 'done';
}

/** Body of POST /table for one page the kit asks for. `resume` takes a cancelled job up again. */
export function tableRequest({ sessionId, kind, request, options, tech, resume }) {
  const body = { sessionId, kind, page: request.page, pageSize: request.pageSize, sort: request.sort || DEFAULT_SORT[kind] };
  if (request.search) body.filter = { search: request.search };
  if (request.groupBy) body.groupBy = request.groupBy;
  const extra = columnsFor(kind).filter((column) => column.extra && request.columns.includes(column.key)).map((column) => column.key);
  if (extra.length) body.columns = extra;
  if (options && Object.keys(options).length) body.options = options;
  if (tech) body.tech = tech;
  if (request.locate) body.locate = { page: true, ...request.locate };
  if (resume) body.resume = true;
  return body;
}

/**
 * The values are preliminary (a technology used for the first time): null, or { running, done, total }. All of them come again when the job
 * behind it is done, long after the job of the table itself; `running: false` when it was stopped.
 */
export function draftOf(answer) {
  if (!answer?.draft) return null;
  const { state, done = 0, total = 0 } = answer.draft;
  return { running: state === 'running' && answer.jobState !== 'cancelled', done, total };
}

/** Ids of the jobs that still run behind the table: its own, the one with the final values of a draft, those of single columns. */
export const jobsOf = (answer) => ({ table: ['running', 'error'].includes(answer.jobState) ? answer.jobId : null, draft: draftOf(answer)?.running ? answer.draft.jobId ?? null : null, columns: answer.columnJobs || {} });

/** How many values the backend still computes for this table (0: nothing more will come by itself). */
export function pendingCount(answer) {
  const side = Object.keys(answer.columnJobs || {}).length;
  if (answer.jobState === 'cancelled') return side;
  const own = answer.kind === 'couplings' ? answer.pendingNets || answer.spacingPending || 0 : Math.max(answer.pendingNets || 0, answer.pendingR || 0);
  return own || side || (draftOf(answer)?.running ? answer.nets || 1 : 0);
}

/** Answer of /table -> page of kit.table. */
export const pageOf = (answer) => ({ total: answer.total, rows: answer.rows, groups: answer.groupList || null, pending: pendingCount(answer),
  located: answer.located, page: answer.page });

/** One line about the background job (the time left is in the task area, which knows when it can be trusted): what it does, or what became of it. */
export function progressText(state) {
  if (state.error) return 'the table could not be loaded';
  if (state.cancelled) return `stopped: ${state.missing} of ${state.nets} nets without values`;
  if (state.draft && !state.missing) return state.draft.running ? 'draft — refining…' : 'draft: refining was stopped';
  if (state.pending > 0) {
    if (state.stage === 'tables') return 'preparing tables of the technology';
    if (state.stage === 'prepare') return 'preparing the extraction';
    return `extracting ${Math.max(0, state.nets - state.missing)} of ${state.nets} nets`;
  }
  return 'all values computed';
}
