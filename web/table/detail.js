// Detail area for the selected table row: C split (ground / substrate / coupling, by mechanism and by
// layer pair), coupling neighbours (/neighbours), R end points (pin–pin, label → farthest device, any two
// terminals on demand, port matrix) and the assumptions behind the numbers.
//
// createDetail(kit, root, options): `kit` is the viewer's api.ui.kit, or the copy in web/kit in RCprobe's own window.
import { shortName } from './columns.js';
import { capText, errorText, fmtCap, ohmText, pctText, umText } from './format.js';

function el(tag, cls, t) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (t != null) n.textContent = t;
  return n;
}

function kv(label, value, title) {
  const row = el('div', 'rcp-kv');
  row.append(el('span', 'rcp-kv-k', label), el('span', 'rcp-kv-v', value));
  if (title) row.title = title;
  return row;
}

function section(title, extra) {
  const s = el('section', 'rcp-d-sec');
  const h = el('h3', 'rcp-d-h', title);
  if (extra) h.appendChild(extra);
  s.appendChild(h);
  return s;
}

/** Ground / substrate / coupling split as one bar (fractions of C total) — data for the bar and its legend. */
export function splitParts(row) {
  const total = row.cTotalFF || 0;
  const parts = [['ground', row.cGroundFF], ['substrate', row.cSubstrateFF], ['coupling', row.cCouplingFF]]
    .map(([k, v]) => ({ key: k, fF: v || 0, share: total > 0 ? (v || 0) / total : 0 }));
  return { total, parts };
}

/** Dominant mechanism of a neighbour record ({area, fringe, lateral}). */
export function dominantMechanism(by) {
  if (!by) return '';
  let best = '';
  let v = -1;
  for (const [k, x] of Object.entries(by)) if ((x || 0) > v) { best = k; v = x || 0; }
  return best;
}

/** Each path cut to its last segments, at least `least` and as many as it takes to tell it from the others: ['A/I0/M1', 'A/I1/M1', 'A/M2'] -> ['I0/M1', 'I1/M1', 'M2']. */
export function shortPaths(paths, least = 1) {
  const parts = paths.map((path) => path.split('/'));
  const depth = parts.map((part) => Math.max(1, Math.min(least, part.length - 1)));
  const tail = (i) => parts[i].slice(-depth[i]).join('/');
  for (;;) {
    const count = new Map();
    parts.forEach((_, i) => count.set(tail(i), (count.get(tail(i)) || 0) + 1));
    const longer = parts.map((_, i) => i).filter((i) => count.get(tail(i)) > 1 && depth[i] < parts[i].length);
    if (!longer.length) return parts.map((_, i) => tail(i));
    for (const i of longer) depth[i] += 1;
  }
}

/** Terminal options for the R end-point selects from /terminals. */
export function terminalOptions(terms) {
  const out = [];
  for (const p of (terms && terms.pins) || []) out.push({ id: `pin:${p.name}`, label: `${p.source === 'label' ? 'label' : 'pin'} ${p.name}`, spec: { pin: p.name }, at: p.at, layer: p.layer });
  const devices = (terms && terms.devices) || [];
  const names = shortPaths(devices.map((d) => d.path));
  devices.forEach((d, i) => out.push({ id: `dev:${d.path}`, label: `device ${names[i]}${d.cell ? ` (${d.cell})` : ''}`, title: d.path, spec: { device: d.path }, at: d.at, layer: d.layer }));
  return out;
}

const name = (row) => (row ? row.net ?? `${row.netA}\u0000${row.netB}` : null);
/** What changes the detail view of a row: values that arrived or changed (the table polls while a job runs). */
const signature = (row) => JSON.stringify([row.status, row.cTotalFF, row.fF, row.rStatus, row.rMaxOhm, row.rPinToPinOhm, row.rFarthestStatus, row.minSpacingUm]);

export function createDetail(kit, root, o) {
  root.classList.add('rcp-d');
  const shown = (net) => (o.names ? o.names.shown(net) : net);
  const netSpan = (net) => { const span = el('span', 'rcp-d-net', shown(net)); span.title = o.names ? o.names.note(net) : net; return span; };
  const ended = new AbortController();      // jobs still running when the detail goes away are cancelled
  let token = 0;
  let current = null;
  // The resistance the user asked for: { net, how: 'pair' | 'matrix', ends: [option, option], stop(), answered }. When the same net is drawn
  // anew before it is answered, or after an edit (`keep`), it is asked again there: neither the click nor the answer is lost.
  let question = null;
  /** Options of a resistance the user asked for: a row in the task area with Cancel; it ends with the detail, too. */
  const solving = (title) => {
    const stop = new AbortController();
    ended.signal.addEventListener('abort', () => stop.abort(), { once: true, signal: stop.signal });
    return { signal: stop.signal, stop: () => stop.abort(), task: { id: 'r', title, cancel: () => { question = null; stop.abort(); } } };
  };
  const sid = () => (o.getSessionId ? o.getSessionId() : null);
  const accuracy = () => (o.accuracy ? o.accuracy() : 'coarse');
  const electrical = () => { const tech = o.tech ? o.tech() : null; return tech ? { tech } : {}; };

  function placeholder() {
    root.textContent = '';
    kit.empty(root, { title: 'No row selected', icon: 'target', text: o.emptyText || 'Pick a row to see where its capacitance goes, its strongest neighbours and the resistance between its end points.' });
  }

  function header(row, kind) {
    const h = el('header', 'rcp-d-head');
    const title = el('div', 'rcp-d-title');
    if (kind === 'couplings') {
      title.append(netSpan(row.netA), el('span', 'rcp-d-sep', '↔'), netSpan(row.netB));
    } else {
      title.append(netSpan(row.net), kit.badge(row.netClass || 'signal', { kind: { ground: 'neutral', floating: 'neutral', power: 'warn' }[row.netClass] || 'info', title: 'net class, by name' }));
    }
    h.appendChild(title);
    if (kind !== 'couplings' && row.group) {
      const g = el('div', 'rcp-d-sub', row.group);
      g.title = 'module (hierarchy prefix)';
      h.appendChild(g);
    }
    const acts = el('div', 'rcp-d-acts');
    for (const a of (o.actions ? o.actions(row, kind) : [])) {
      acts.appendChild(kit.button(a.label, { icon: a.icon, primary: a.primary, quiet: !a.primary, disabled: Boolean(a.disabled), title: a.disabled || a.title, onClick: () => a.run(row, kind) }));
    }
    if (acts.childNodes.length) h.appendChild(acts);
    return h;
  }

  function capSection(row) {
    const s = section('Capacitance');
    if (row.status === 'pending' || row.cTotalFF == null) {
      s.appendChild(el('p', 'rcp-pend', 'computing… (the table job evaluates every net once)'));
      return s;
    }
    const big = el('div', 'rcp-d-big');
    const f = fmtCap(row.cTotalFF);
    big.append(el('span', 'rcp-n', f.num), el('span', 'rcp-u', f.unit), el('span', 'rcp-d-bigl', 'C total'));
    s.appendChild(big);
    const { c: hint } = o.basis?.() || {};              // what the value rests on where the technology has no real one
    if (hint) s.appendChild(hint);
    const { parts } = splitParts(row);
    const bar = el('div', 'rcp-split');
    bar.setAttribute('role', 'img');
    bar.setAttribute('aria-label', parts.map((p) => `${p.key} ${pctText(p.share)}`).join(', '));
    for (const p of parts) {
      const seg = el('span', `rcp-seg rcp-seg-${p.key}`);
      seg.style.flexGrow = String(Math.max(p.share, 0));
      seg.title = `${p.key}: ${capText(p.fF)} (${pctText(p.share)})`;
      bar.appendChild(seg);
    }
    s.appendChild(bar);
    const legend = el('div', 'rcp-split-l');
    for (const p of parts) {
      const it = el('span', 'rcp-split-i');
      if (p.key !== 'coupling') it.title = 'How C divides into ground, substrate and neighbours is less certain than C total; docs/METHOD.md has the numbers';
      it.append(el('i', `rcp-sw rcp-seg-${p.key}`), el('span', null, p.key), el('b', null, capText(p.fF)), el('span', 'rcp-muted', pctText(p.share)));
      legend.appendChild(it);
    }
    s.appendChild(legend);
    if (row.cGroundNodeFF != null) {
      s.appendChild(kv('On the ground node', capText(row.cGroundNodeFF)));
      s.appendChild(el('p', 'rcp-muted rcp-d-fine', 'What all other nets have to ground and substrate, as an extracted netlist lumps it; C total is what this net\'s own metal has.'));
    }
    if (row.topAggressor) s.appendChild(kv('Top aggressor', `${shown(row.topAggressor.net)} · ${capText(row.topAggressor.fF)}`, 'strongest neighbour that is not a ground net'));
    if (row.byMechanism) {
      const m = row.byMechanism;
      s.appendChild(kv('By mechanism', ['area', 'fringe', 'lateral'].map((k) => `${k} ${capText(m[k] || 0)}`).join(' · ')));
    }
    const lp = el('div', 'rcp-d-lazy');
    lp.appendChild(el('p', 'rcp-muted', 'by layer pair…'));
    s.appendChild(lp);
    return { s, layerPairs: lp };
  }

  function fillLayerPairs(box, res) {
    box.textContent = '';
    const t = el('table', 'rcp-mini');
    t.innerHTML = '<thead><tr><th>Layer → other</th><th>Mechanism</th><th class="rcp-r">C</th></tr></thead>';
    const tb = el('tbody');
    for (const r of (res.byLayerPair || []).slice(0, 8)) {
      const tr = el('tr');
      tr.append(el('td', null, `${r.layer} → ${r.other}`), el('td', 'rcp-muted', r.mechanism), el('td', 'rcp-r rcp-num', capText(r.fF)));
      tb.appendChild(tr);
    }
    t.appendChild(tb);
    box.appendChild(t);
  }

  function neighboursSection() {
    const s = section('Coupling neighbours');
    const box = el('div', 'rcp-d-lazy');
    box.appendChild(el('p', 'rcp-muted', 'loading…'));
    s.appendChild(box);
    return { s, box };
  }

  function fillNeighbours(box, res, row) {
    box.textContent = '';
    const list = (res.neighbours || []);
    if (!list.length) { box.appendChild(el('p', 'rcp-muted', 'no neighbours above the reporting threshold')); return; }
    const t = el('table', 'rcp-mini rcp-click');
    t.innerHTML = '<thead><tr><th>Net</th><th class="rcp-r">C</th><th class="rcp-r" title="C ÷ the sum of C over every neighbour and the substrate">Share</th><th class="rcp-r">Min gap</th><th>Mostly</th></tr></thead>';
    const tb = el('tbody');
    for (const n of list) {
      const tr = el('tr');
      tr.tabIndex = 0;
      const label = el('td', 'rcp-ell', shortName(shown(n.net), 22));
      const role = n.net === 'substrate' ? null : { ground: 'ground', power: 'supply', floating: 'fill' }[n.netClass];
      if (role) label.append(' ', kit.badge(role, { kind: 'neutral' }));
      tr.append(label, el('td', 'rcp-r rcp-num', capText(n.fF)), el('td', 'rcp-r rcp-num', pctText(n.share)),
        el('td', 'rcp-r rcp-num', umText(n.minSpacingUm)), el('td', 'rcp-muted', dominantMechanism(n.byMechanism)));
      tr.title = n.net === 'substrate' ? 'substrate (ideal plane below the stack)' : `${shown(n.net)}: click to show this neighbour`;
      if (n.net !== 'substrate' && o.onNeighbour) {
        const go = () => o.onNeighbour(n, current && current.row);
        tr.addEventListener('click', go);
        tr.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') go(); });
      }
      tb.appendChild(tr);
    }
    t.appendChild(tb);
    box.appendChild(t);
  }

  function rSection(row, my) {
    const s = section('Resistance');
    const values = el('div');
    s.appendChild(values);
    /** The two values of the table row; the end points and a result below them stay when the row changes. */
    function facts(row) {
      values.textContent = '';
      const { r: hint } = o.basis?.() || {};
      if (hint) values.appendChild(hint);
      if (row.rMaxOhm != null) {
        values.appendChild(kv('Highest', `${ohmText(row.rMaxOhm)}   (${row.rFrom} → ${row.rTo})`, row.rNote || ''));
        if (row.rEnds > 1) values.appendChild(kv('Median', `${ohmText(row.rMedianOhm)}   (${row.rEnds} device ends)`, row.rNote || ''));
      } else values.appendChild(kv('Highest', row.rStatus === 'pending' ? 'computing…' : `— ${row.rNote || ''}`));
      if (row.rPinToPinOhm != null) values.appendChild(kv('Pin ↔ pin', `${ohmText(row.rPinToPinOhm)}${row.rPins ? `   (${row.rPins.join(' ↔ ')})` : ''}`));
      if (row.rToFarthestTerminalOhm != null) {
        values.appendChild(kv('Label → far device', `${ohmText(row.rToFarthestTerminalOhm)}   (${row.rFarthest.from} → ${row.rFarthest.to.split('/').pop()})`, row.rFarthest.to));
      } else if (row.rFarthestNote) values.appendChild(kv('Label → far device', `— ${row.rFarthestNote}`));
    }
    facts(row);
    // on-demand: any two end points
    const pick = el('div', 'rcp-d-rpick');
    const a = el('select');
    const b = el('select');
    a.setAttribute('aria-label', 'First end point');
    b.setAttribute('aria-label', 'Second end point');
    const go = kit.button('Compute R', { primary: true });
    const mat = kit.button('Pin matrix', { quiet: true, title: 'resistance between every pair of pins / labels (up to 6)' });
    const out = el('div', 'rcp-d-rout');
    const row1 = el('div', 'rcp-d-rrow');
    row1.append(el('span', 'rcp-kv-k', 'From'), a);
    const row2 = el('div', 'rcp-d-rrow');
    row2.append(el('span', 'rcp-kv-k', 'To'), b);
    let options = [];
    let picked = null;
    function fill(terms) {
      const again = question?.net === row.net ? question : null;      // asked for just before this was drawn
      picked ||= again?.ends.find((end) => end.id.startsWith('pick:')) || null;
      options = terminalOptions(terms);
      if (picked) options.push(picked);
      for (const sel of [a, b]) {
        sel.textContent = '';
        options.forEach((opt, i) => { const op = el('option', null, opt.label); op.value = String(i); if (opt.title) op.title = opt.title; sel.appendChild(op); });
      }
      if (options.length > 1) b.value = String(options.length - 1);
      go.disabled = options.length < 2;
      if (again) {
        const at = again.ends.map((end) => options.findIndex((option) => option.id === end.id));
        question = null;
        if (again.how === 'matrix') matrix(); else if (!at.includes(-1)) { [a.value, b.value] = at.map(String); pair(); }
      }
      if (options.length < 2) out.textContent = 'This net has one end point only: choose a device contact or pick a point in 3D.';
      if (terms && terms.notes && terms.notes.length && !(terms.devices || []).length) {
        const n = el('p', 'rcp-muted', terms.notes.join('; '));
        out.appendChild(n);
      }
    }
    if (o.pickPoint) {
      const pk = kit.button('Pick in 3D', { quiet: true, icon: 'target', title: 'click a point of this net in the 3D view to use it as the second end point' });
      pk.addEventListener('click', async () => {
        pk.disabled = true;
        out.textContent = 'click a point on the net in the 3D view…';
        try {
          const t = await o.pickPoint(row);
          if (t) { picked = t; fill(my.terms); b.value = String(options.length - 1); out.textContent = `picked ${t.label}`; }
        } catch (e) { out.textContent = e.message; } finally { pk.disabled = false; }
      });
      row2.appendChild(pk);
    }
    pick.append(row1, row2);
    const btns = el('div', 'rcp-d-rrow');
    btns.append(go, mat);
    pick.appendChild(btns);
    s.append(pick, out);
    async function pair() {
      const ta = options[Number(a.value)];
      const tb = options[Number(b.value)];
      if (!ta || !tb || ta === tb) { out.textContent = 'choose two different end points'; return; }
      out.textContent = 'computing…';
      go.disabled = true;
      const how = solving(`R of ${shown(row.net)}`);
      const mine = { net: row.net, how: 'pair', ends: [ta, tb], stop: how.stop, answered: false };
      question?.stop();
      question = mine;
      try {
        const res = await o.client.runJob('/r', { sessionId: sid(), net: row.net, terminals: [ta.spec, tb.spec], accuracy: accuracy(), maps: Boolean(o.onResult), ...electrical() }, how);
        if (question !== mine) return;                   // another question, or another row, by now
        mine.answered = true;
        out.textContent = '';
        const big = el('div', 'rcp-d-big rcp-d-big-s');
        big.append(el('span', 'rcp-n', ohmText(res.R)), el('span', 'rcp-d-bigl', `${ta.label} → ${tb.label}`));
        out.appendChild(big);
        const top = (res.byLayer || []).concat((res.byVia || []).map((v) => Object.assign({ via: true }, v))).sort((x, y) => y.ohm - x.ohm).slice(0, 5);
        out.appendChild(kv('Mostly in', top.map((r) => `${r.via ? 'via ' : ''}${r.layer} ${pctText(r.share)}`).join(' · ')));
        if (o.onResult) o.onResult(res, { row, from: ta, to: tb });
      } catch (e) {
        out.textContent = e.code === 'RCP-E0499' ? 'stopped' : errorText(e);
      } finally { if (question === mine && !mine.answered) question = null; go.disabled = options.length < 2; }
    }
    async function matrix() {
      const pins = options.filter((x) => x.spec.pin).slice(0, 6);
      if (pins.length < 2) { out.textContent = 'fewer than two pins / labels on this net'; return; }
      out.textContent = 'computing matrix…';
      const how = solving(`R between the pins of ${shown(row.net)}`);
      const mine = { net: row.net, how: 'matrix', ends: [], stop: how.stop, answered: false };
      question?.stop();
      question = mine;
      try {
        const res = await o.client.runJob('/r', { sessionId: sid(), net: row.net, terminals: pins.map((p) => p.spec), accuracy: accuracy(), maps: false, ...electrical() }, how);
        if (question !== mine) return;
        mine.answered = true;
        out.textContent = '';
        const m = res.matrix || [[0, res.R], [res.R, 0]];
        const t = el('table', 'rcp-mini rcp-matrix');
        const hr = el('tr');
        hr.appendChild(el('th'));
        pins.forEach((p) => hr.appendChild(el('th', 'rcp-r', p.spec.pin)));
        const th = el('thead');
        th.appendChild(hr);
        t.appendChild(th);
        const tb = el('tbody');
        m.forEach((line, i) => {
          const tr = el('tr');
          tr.appendChild(el('th', null, pins[i].spec.pin));
          line.forEach((v, j) => tr.appendChild(el('td', 'rcp-r rcp-num', i === j ? '·' : ohmText(v))));
          tb.appendChild(tr);
        });
        t.appendChild(tb);
        out.appendChild(t);
      } catch (e) { out.textContent = e.code === 'RCP-E0499' ? 'stopped' : errorText(e); } finally { if (question === mine && !mine.answered) question = null; }
    }
    go.addEventListener('click', pair);
    mat.addEventListener('click', matrix);
    return { s, fill, facts };
  }

  function notesSection(row, kind, extra) {
    const s = section('Assumptions');
    const ul = el('ul', 'rcp-notes');
    const add = (t) => { const li = el('li', null, t); ul.appendChild(li); };
    add('Engineering estimate, not sign-off extraction (sheet-network R, 2.5-D rule C).');
    if (o.describe) for (const t of o.describe()) add(t);
    for (const t of extra || []) add(t);
    s.appendChild(ul);
    return { s, ul, add };
  }

  /** Draws a net and starts loading what the table row does not have; returns what redraws the row's own values. */
  /** Fill metal in one row: how much of it there is; R and neighbours of all pieces together would say nothing. */
  function showFill(row) {
    const s = section('Floating metal');
    const count = (n) => n.toLocaleString('en-US');
    s.appendChild(el('p', 'rcp-muted', `${count(row.floating?.pieces ?? row.shapeCount)} equal pieces without a name that nothing is connected to, such as fill. What the nets have to all of them together is in one row; what the pieces have among themselves is not worked out.`));
    const kinds = row.floating?.kinds || [];
    for (const kind of kinds.slice(0, 8)) s.appendChild(kv(`${kind.layer} ${kind.sizeUm.map((v) => umText(v)).join(' × ')}`, `${count(kind.pieces)} pieces`));
    if (kinds.length > 8) s.appendChild(el('p', 'rcp-muted', `and ${kinds.length - 8} more sizes`));
    if (o.onSeparate) s.appendChild(kit.button('Extract every piece as a net', { quiet: true, title: 'Takes long with many pieces; Options has the same switch', onClick: o.onSeparate }));
    root.appendChild(s);
  }

  function showNet(row) {
    if (row.netClass === 'floating') { showFill(row); return null; }
    const my = {};
    const mine = token;
    const live = () => mine === token;
    const capBox = el('div');
    const nb = neighboursSection();
    const rs = rSection(row, my);
    const notes = notesSection(row, 'nets');
    root.append(capBox, nb.s, rs.s, notes.s);
    function drawCap(next) {
      const cap = capSection(next);
      capBox.replaceChildren(cap.s || cap);
      if (!cap.layerPairs) return;
      my.pairs ||= o.client.runJob('/c', { sessionId: sid(), net: row.net, accuracy: accuracy(), maps: false, ...electrical() }, { signal: ended.signal }).then((res) => {
        if (!live()) return res;
        for (const a of (res.approximations || []).slice(0, 2)) notes.add(a);
        if (res.devices) notes.add(`device interiors: ${res.devices.mode} (${res.devices.instances || 0} device instances marked)`);
        return res;
      });
      my.pairs.then((res) => { if (live()) fillLayerPairs(cap.layerPairs, res); }, (e) => { if (live()) cap.layerPairs.textContent = errorText(e); });
    }
    drawCap(row);
    o.client.neighbours({ sessionId: sid(), net: row.net, top: o.top || 8, accuracy: accuracy(), ...electrical() }, { signal: ended.signal, task: { id: 'neighbours', title: `Neighbours of ${shown(row.net)}` } })
      .then((res) => { if (live()) fillNeighbours(nb.box, res, row); }, (e) => { if (live()) nb.box.textContent = errorText(e); });
    o.client.terminals({ sessionId: sid(), net: row.net }).catch(() => ({ pins: (row.pins || []).map((n) => ({ name: n })) }))
      .then((res) => { if (live()) { my.terms = res; rs.fill(res); } });
    return (next) => { drawCap(next); rs.facts(next); };
  }

  function showPair(row) {
    const s = section('Coupling');
    const big = el('div', 'rcp-d-big');
    const f = fmtCap(row.fF);
    big.append(el('span', 'rcp-n', f.num), el('span', 'rcp-u', f.unit), el('span', 'rcp-d-bigl', 'between the two nets'));
    s.appendChild(big);
    s.appendChild(kv('Min spacing', row.minSpacingUm == null ? 'computing…' : umText(row.minSpacingUm)));
    root.appendChild(s);
    const lp = section('By layer pair');
    const t = el('table', 'rcp-mini');
    t.innerHTML = '<thead><tr><th>A layer</th><th>B layer</th><th class="rcp-r">C</th></tr></thead>';
    const tb = el('tbody');
    for (const p of row.layerPairs || []) {
      const tr = el('tr');
      tr.append(el('td', null, p.a), el('td', null, p.b), el('td', 'rcp-r rcp-num', capText(p.fF)));
      tb.appendChild(tr);
    }
    t.appendChild(tb);
    lp.appendChild(t);
    root.appendChild(lp);
    root.appendChild(notesSection(row, 'couplings').s);
  }

  // A click needs the same button under press and release: while one is pressed the same row is not drawn anew.
  let pressed = false;
  let held = null;
  const press = () => {
    pressed = true;
    const letGo = () => {
      for (const type of ['pointerup', 'pointercancel']) window.removeEventListener(type, letGo, true);
      setTimeout(() => { pressed = false; const draw = held; held = null; draw?.(); }, 60);
    };
    for (const type of ['pointerup', 'pointercancel']) window.addEventListener(type, letGo, true);
  };
  root.addEventListener('pointerdown', press);

  placeholder();
  return {
    root,
    /** `keep`: the values are new, the row is not: a resistance that is shown is worked out again. */
    show(row, kind, { keep = false } = {}) {
      const same = current?.kind === kind && name(current.row) === name(row);
      held = same && pressed ? () => this.show(row, kind, { keep }) : null;
      if (held) return;
      token += 1;
      question?.stop();
      question = same && question && (keep || !question.answered) ? { ...question } : null;      // the job of before does not count any more
      const at = same ? root.scrollTop : 0;              // another row starts at its top
      root.textContent = '';
      if (!row) { current = null; placeholder(); return; }
      current = { row, kind };
      root.appendChild(header(row, kind));
      if (kind === 'couplings') showPair(row); else current.redraw = showNet(row);
      root.scrollTop = at;
    },
    /** The same row came back from the table: redraw only when one of its values changed. */
    update(row, kind) {
      if (current?.kind !== kind || name(current.row) !== name(row) || signature(current.row) === signature(row)) return;
      if (!current.redraw) { this.show(row, kind); return; }
      current.row = row;
      current.redraw(row);
    },
    clear() { token += 1; held = null; question?.stop(); question = null; current = null; placeholder(); },
    current: () => current,
    destroy() { token += 1; held = null; root.removeEventListener('pointerdown', press); ended.abort(); root.textContent = ''; },
  };
}
