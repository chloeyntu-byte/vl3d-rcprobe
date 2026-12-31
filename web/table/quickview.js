// One net in a small panel: the search box, C and R in large figures, the strongest couplings, the resistance paths. Used by the
// Quick mode in the viewer and by RCprobe's own window; neither the viewer nor a table is needed.
import { CATEGORICAL, capText, el, fmtCap, ohmText, pctText, umText } from './format.js';
import { shortPaths } from './detail.js';

/**
 * "−1.2 fF" / "+3.0 mΩ" against the version before, or '' when it is less than 0.1 %, or less than 3 % where one of the two is an
 * estimate: that much a sample may differ by itself (pure; tested).
 */
export function deltaText(now, before, text, estimate = false) {
  if (!Number.isFinite(now) || !Number.isFinite(before) || Math.abs(now - before) <= (estimate ? 0.03 : 1e-3) * Math.abs(before)) return '';
  return `${now > before ? '+' : '−'}${text(Math.abs(now - before))}`;
}

/** End points of the R rows in few words: device paths as short as they stay different (pure; tested). */
export function endLabels(r) {
  const ends = [...(r?.paths || []).map((path) => path.to), ...(r?.paths?.length ? [r.paths[0].from] : [])];
  const devices = [...new Set(ends.filter((end) => end.kind === 'device').map((end) => end.label))];
  const names = new Map(shortPaths(devices, 2).map((name, i) => [devices[i], name]));
  const inCell = (end) => { const parts = String(end.spec?.hierPath || '').split('/'); return parts.length > 1 ? `${parts.pop()}/${end.label}` : end.label; };      // a label inside a cell says in which
  return (end) => `${names.get(end.label) ?? inCell(end)}${end.also?.length ? ` +${end.also.length}` : ''}`;
}

/** What the numbers are: 'draft' (tables of the technology are still being made), 'estimate', 'full' or 'same' as the full extraction's (pure; tested). */
export function quality(shown) {
  if (shown?.c?.sampling?.drafts > 0) return 'draft';
  if (shown?.c?.estimate || shown?.r?.estimate) return 'estimate';
  return shown?.tier === 'full' ? 'full' : 'same';
}
const REDRAFT_MS = 4000;
/**
 * Asks `again()` while the answer is a draft, two minutes at most: as soon as the tables are solved (`follow(jobId, onEnd)` tells), and every
 * few seconds, for some of them may do. `answer()` gives the one on show, `live()` ends it (tested).
 */
export async function whileDraft(answer, again, live, { ms = REDRAFT_MS, tries = 30, follow = () => {} } = {}) {
  for (let i = 0; i < tries && live() && quality(answer()) === 'draft'; i += 1) {
    await new Promise((resolve) => { setTimeout(resolve, ms); if (answer().c.sampling.jobId) follow(answer().c.sampling.jobId, resolve); });
    if (live()) await again();
  }
}

const button = (cls, onClick) => { const node = el(onClick ? 'button' : 'div', cls); if (onClick) { node.type = 'button'; node.addEventListener('click', onClick); } return node; };

/**
 * createQuickView(kit, { names, open, onChoose(net), onGo?, onCoupling?(row), onPath?(path), isPathOn?(path), onExact?(), onWait?(text), onNone?(text), basis?(), emptyText, couplingHint?, pathHint? })
 * `names`: createNames() of the modes; `open()` resolves to whether they are loaded. Returns { search, body, render(shown, before), list(), searching() };
 * `shown` is { net, c, r, through, errors } with the parts of /quick that are there, `before` the values of the layout version before.
 */
export function createQuickView(kit, { names, open, onChoose, onGo, onCoupling, onPath, isPathOn = () => false, onExact, onWait, onNone, basis = null, emptyText, couplingHint = '', pathHint = '' }) {
  const search = el('div', 'rcp-q-search');
  const input = el('input');
  Object.assign(input, { type: 'search', placeholder: 'Find net', autocomplete: 'off', spellcheck: false });
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-label', 'Find net');
  input.setAttribute('aria-expanded', 'false');
  const list = el('div', 'rcp-q-list');
  list.setAttribute('role', 'listbox');
  list.hidden = true;
  search.append(input, list);
  const body = el('div', 'rcp-q-body');
  let hits = [];
  let active = -1;
  function closeList() { list.hidden = true; active = -1; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); }
  function drawList() {
    hits = names.find(input.value, 12);
    list.replaceChildren(...hits.map((row, i) => {
      const item = el('div', 'rcp-q-hit');
      item.id = `rcp-q-hit${i}`;
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', String(i === active));
      item.title = names.note(row.net);
      const typed = input.value.trim().toUpperCase();
      const pin = (row.pins || []).find((name) => name.toUpperCase() === typed && name !== row.net);
      item.append(el('span', 'rcp-q-name', names.short(row.net, 30)), el('span', 'rcp-fine', `${pin ? `also ${pin} · ` : ''}${row.shapes.toLocaleString('en-US')} shapes`));
      item.addEventListener('mousedown', (event) => { event.preventDefault(); choose(row); });
      return item;
    }));
    if (!hits.length) list.append(el('div', 'rcp-q-none', input.value ? `No net matches “${input.value}”.` : 'No named net.'));
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    if (active >= 0) input.setAttribute('aria-activedescendant', `rcp-q-hit${active}`); else input.removeAttribute('aria-activedescendant');
  }
  /** Enter before the names are there: the net is looked up as soon as they are, unless something else was typed or chosen meanwhile. */
  let queued = null;
  async function queue(text) {
    queued = text;
    const ready = open();
    onWait?.(text);
    const ok = await ready;
    if (!ok || queued !== text) return;
    queued = null;
    const [row] = names.find(text, 1);
    if (row) choose(row); else onNone?.(text);
  }
  async function openList() { if (await open() && document.activeElement === input) drawList(); }
  function choose(row) { closeList(); input.value = ''; input.blur(); onChoose(row.net); }
  input.addEventListener('focus', openList);
  input.addEventListener('input', () => { queued = null; active = -1; openList(); });
  input.addEventListener('blur', closeList);
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { if (!list.hidden) { event.stopPropagation(); closeList(); } return; }
    if (event.key === 'Enter') { event.preventDefault(); const row = hits[Math.max(0, active)]; if (!list.hidden) { if (row) choose(row); } else if (input.value.trim()) queue(input.value.trim()); return; }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    if (list.hidden) { openList(); return; }
    active = (active + (event.key === 'ArrowDown' ? 1 : -1) + hits.length) % Math.max(1, hits.length);
    drawList();
  });

  // ---------------------------------------------------------------- the net
  const value = (text, unit) => { const box = el('div', 'rcp-q-num'); box.append(el('b', '', text), el('span', '', unit)); return box; };
  function big(title, content, note, delta, hint) {
    const box = el('div', 'rcp-q-big');
    box.append(el('span', 'rcp-q-label', title), content, el('span', 'rcp-fine', note));
    if (hint) box.append(hint);
    if (delta) { const node = el('span', 'rcp-q-delta', delta); node.title = 'compared with the values before the last change'; box.append(node); }
    return box;
  }
  const section = (title, note = '') => { const head = el('h4', 'rcp-q-h', title); if (note) head.append(el('span', 'rcp-fine', note)); return head; };

  function render(shown, before = null) {
    if (!shown) { showEmpty(); return; }
    const { net, c, r, through, errors } = shown;
    const old = before?.net === net ? before : null;
    const head = el('div', 'rcp-q-head');
    const title = el('strong', '', names.shown(net));
    title.title = names.note(net);
    head.append(title);
    if (onGo) head.append(kit.button('Go to', { icon: 'target', quiet: true, title: 'Show this net in the middle of the view', onClick: onGo }));
    if (names.shown(net) !== net) head.append(el('span', 'rcp-fine rcp-q-sub', `in the layout: ${net}`));
    const label = endLabels(r);

    const numbers = el('div', 'rcp-q-bigs');
    const waiting = () => el('span', 'rcp-q-wait', 'computing…');
    const cap = c && fmtCap(c.cTotalFF);
    const rests = basis?.() || {};                      // what the numbers rest on where the technology has no real value
    numbers.append(big('C total', c ? value(cap.num, cap.unit) : errors.c ? el('span', 'rcp-fine', '—') : waiting(), c ? `${capText(c.cGroundFF + c.cSubstrateFF)} to ground and substrate` : '', c && deltaText(c.cTotalFF, old?.cTotalFF, capText, c.estimate || old?.cEstimate), c && rests.c));
    const coil = through?.find((row) => row.ohm != null);
    const [ohm, unit] = r?.ohm != null ? ohmText(r.ohm).split(' ') : ['—', ''];
    numbers.append(big('R, highest', r ? value(ohm, unit) : errors.r ? el('span', 'rcp-fine', '—') : waiting(), r ? (r.ohm != null ? `${label(r.paths[0].from)} → ${label(r.paths[0].to)}` : r.note || '') : '', r && deltaText(r.ohm, old?.ohm, ohmText, r.estimate || old?.rEstimate), r?.ohm != null && rests.r));
    const parts = [head, numbers];
    const state = quality(shown);
    if (c || r) {                                       // what kind of numbers these are, always
      const [name, kind, text] = { draft: ['preliminary', 'warn', 'First use of this technology: preparing tables, updated by itself.'],
        estimate: ['estimate', 'info', 'Exact values: recompute this net, or run a full extraction.'] }[state] || ['final', 'neutral', 'The numbers of a full extraction.'];
      const line = el('div', 'rcp-q-quality');
      line.append(kit.badge(name, { kind }), el('span', 'rcp-fine', c && r ? text : 'more is being computed'));
      parts.push(line);
    }
    if (coil) {
      const row = el('div', 'rcp-q-coil');
      row.append(el('span', '', `Through the coil to ${names.short(coil.to)}`), el('b', '', ohmText(coil.ohm)));
      row.title = `${coil.instance}: ${coil.from} ↔ ${coil.to}, dc`;
      parts.push(row);
    }
    if (c) {
      const rows = el('div', 'rcp-q-rows');
      c.couplings.forEach((row, i) => {
        const line = button('rcp-q-row', onCoupling && (() => onCoupling(row)));
        const chip = el('i', 'rcp-q-chip', String(i + 1));
        chip.style.background = CATEGORICAL[i % CATEGORICAL.length];
        const name = el('span', 'rcp-q-name', names.short(row.net, 26));
        const layers = row.other ? (row.at.layer === row.other.layer ? row.at.layer : `${row.at.layer}–${row.other.layer}`) : row.at.layer;
        const role = { ground: 'ground', power: 'supply', floating: 'fill' }[row.netClass];
        if (role) name.append(' ', kit.badge(role, { kind: 'neutral' }));
        line.append(chip, name, el('b', '', capText(row.fF)), el('span', 'rcp-q-share', pctText(row.share)), el('span', 'rcp-fine rcp-q-where', `${row.mechanism}, ${layers}${row.minSpacingUm != null ? `, gap ${umText(row.minSpacingUm)}` : ''}`));
        line.title = `${names.note(row.net)}\nstrongest place: ${capText(row.placeFF)} on ${layers}${couplingHint && `; ${couplingHint}`}`;
        line.dataset.net = row.net;
        rows.append(line);
      });
      if (!c.couplings.length) rows.append(el('p', 'rcp-fine', 'No other net within reach.'));
      parts.push(section('Strongest couplings', c.neighbourCount > c.couplings.length ? `${c.couplings.length} of ${c.neighbourCount} nets` : ''), rows);
    }
    if (r?.paths.length) {
      const rows = el('div', 'rcp-q-rows');
      for (const path of r.paths) {
        const line = button('rcp-q-row is-r', onPath && (() => onPath(path)));
        if (onPath) line.setAttribute('aria-pressed', String(isPathOn(path)));
        line.append(el('span', 'rcp-q-name', `${label(path.from)} → ${label(path.to)}`), el('b', '', ohmText(path.ohm)), el('span', 'rcp-fine rcp-q-where', path.layers.map((part) => `${part.layer} ${pctText(part.share)}`).join(', ')));
        line.title = `${path.from.label} → ${path.to.label}${path.to.also.length ? ` (same metal: ${path.to.also.join(', ')})` : ''}${pathHint && `\n${pathHint}`}`;
        rows.append(line);
      }
      parts.push(section('Resistance', r.endPoints > r.paths.length + 1 ? `${r.paths.length} highest of ${r.endPoints - 1}${r.devices > r.endPoints ? `, ${r.devices} contacts` : ''}` : ''), rows);
      if (r.note) parts.push(el('p', 'rcp-fine', `${r.note}.`));
    }
    if (onExact && c && r) {
      const foot = el('div', 'rcp-q-foot');
      if (shown.tier === 'full') foot.append(el('span', 'rcp-fine', 'Computed as in a full extraction.'));
      else foot.append(kit.button('Recompute exactly', { icon: 'refresh', quiet: true, title: 'This net with the precision of the full extraction; a supply net can take half a minute', onClick: onExact }));
      parts.push(foot);
    }
    body.classList.toggle('is-old', Boolean(shown.old));
    body.replaceChildren(...parts);
  }
  function showEmpty() {
    body.classList.remove('is-old');
    body.textContent = '';
    kit.empty(body, { icon: 'target', title: 'Which net?', text: emptyText });
  }

  render(null);
  return { search, body, render, list: drawList, searching: () => document.activeElement === input };
}
