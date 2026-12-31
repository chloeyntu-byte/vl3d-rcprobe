# RCprobe: Python, command line and HTTP

Everything returns JSON-serialisable dicts with `schema: "rcprobe.result.v1"`, a `kind`,
units (`unit`: `ohm` / `fF`), the list of `approximations` in force, `timing` and a
`disclaimer`. Errors carry stable codes `RCP-E####`.

Layouts, technology files, session options and the routes every plugin shares are described with the core:
[Layouts, technology and the local service](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/SERVICE.md).

## Python

```python
from rcprobe import api
s = api.open_layout('top.json.gz', tech='my.tech.json', labels='labels.json',
                    options={'idealCells': ['mydev_*']})
s.info()                       # layers, stats, assumptions
s.nets(named_only=True)        # [{name, shapes, rects, pins, components, named}]
s.pins('OUT')
s.resistance('OUT', terminals=[{'pin': 'OUT'}, {'pin': 'G'}], accuracy='coarse', freq_hz=None)
s.resistance(indices=[12, 13, 40], terminals=[{'shape': 12}, {'point': [3.2, 7.5], 'layer': 'M1'}])
s.capacitance('OUT', to='VSS')               # or to=['VSS', 'substrate'], substrate_net='VSS'
s.summary('OUT')
```

Selection: a net name, or `indices` (shape indices, e.g. a VL3D physical-trace result).

Terminals (`terminals`, at least two; more give a port matrix):

| Spec | Meaning |
|---|---|
| `{"pin": "NAME"}` | every figure of that pin/label on the selection, shorted |
| `{"shape": 123}` | the cells of that shape (a via shape: its array node) |
| `{"point": [x, y], "layer": "M1"?, "tolerance": 0.5?}` | a cross-section cut through the wire at that point (lowest layer containing it when no layer) |
| `{"box": [x0, y0, x1, y1], "layer": "M2"?}` | everything the box overlaps (a zero-width box is an edge) |
| `{"device": "TOP/I3/M1"}` or `{"device": [x, y]}` | where the selection meets the interior of an ideal device instance |

Resistance result: `R`, `terminals`, `matrix` (k > 2), `byLayer[{layer, ohm, share}]`,
`byVia[{layer, ohm, share, groups, cuts}]`, `squares{layer: n}`, `bottlenecks[{type, layer,
ohm, share, bbox, shape|cuts}]`, `maps{shapeIndices, potentialOhm, currentDensityAPerUm2}`,
`R_ac`/`acFrequencyHz` when `freq_hz` is given, `mesh`, `timing`.

Capacitance result: `C_total`, `byNet[{net, fF, share}]` (`substrate` is its own bucket),
`byLayerPair[{layer, other, mechanism: area|fringe|lateral, fF}]`, `byMechanism`,
`C_to` and `toByLayerPair` when `to` is given, `hotspots[{layer, other, fF, bbox}]`,
`maps{shapeIndices, capFF, capToFF?, deviceInteriorFF}`. `byNet` and `C_to` are the net's own view (they add up to
`C_total`); `toPairs[{net, fF, aToB, bToA}]` gives the pair values.

## CLI

```
rcprobe info    LAYOUT [--tech T] [--labels L] [--options JSON|file] [--json]
rcprobe nets    LAYOUT ... [--named]
rcprobe r       LAYOUT NET|--indices 1,2,3 --from TERM --to TERM [--to TERM ...] [--freq HZ] [--accuracy fine]
rcprobe c       LAYOUT NET [--to VSS] [--substrate-net VSS | --merge-substrate]
rcprobe summary LAYOUT NET
rcprobe serve   [--port 5188]          # loopback only
rcprobe ui      [LAYOUT] [--tech T | --profile P] [--net NET] [--port N] [--vl3d-url URL | --vl3d-home DIR]
```
`rcprobe ui` serves the result window at `/ui/` on the same loopback server as the API; see [UI.md](UI.md).
`TERM`: `pin:NAME`, `shape:IDX`, `point:X,Y[@LAYER]`, `box:X0,Y0,X1,Y1[@LAYER]`,
`device:PATH` or `device:X,Y`. `--json` prints the result document. Common switches:
`--device-mode ideal|exclude|conductor`, `--device-patterns 'glob,glob'`,
`--virtual-connect all|none`, `--accuracy coarse|fine`, `--convention physical|signoff`, `--ideal-cells 'glob,glob'`, `--xcell FILE`, `--names FILE`, `--cell NAME`
([PORTING.md](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/PORTING.md) §4, §7). `LAYOUT` is a layout JSON, a GDSII or an OASIS file. `--merge-substrate` reports substrate
capacitance as the ground net (the first `--to`, else VSS/GND); off by default.

## HTTP service (standard library, 127.0.0.1 only)

`python -m probecore.serve --port N` serves every installed feature pack on one set of layout
sessions; `rcprobe serve` is the same service with RCprobe alone. RCprobe's routes are under `/rcprobe/` and also
unprefixed, as listed here; `/health`, `/session`, `/jobs`, `/nets`, `/pins`, `/net-shapes` and `/terminals` belong to
the service and answer at the root and under every pack prefix. Routing, packs and the sharing rules are in
[ARCHITECTURE.md](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/ARCHITECTURE.md).

| Route | Body / query | Reply |
|---|---|---|
| `GET /health` | | `{ok, service, version, pid, sessions, jobs, indexBuilds, indexEdits, unread, wrongChanges, packs: {<name>: {state: ready\|unavailable, reason?}}}` |
| `POST /session` | `{layoutPath | layout, techPath | tech, labelsPath | labels, options, maxNets?, baseSessionId?, changed?}` | session info + `netList`; the same layout content / tech / options re-uses the open session (`reused: true`), also when the file was written again; an edited version of an open layout is derived from it and the reply has `change` ([ARCHITECTURE.md](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/ARCHITECTURE.md)). With a complete `changed` the file is not read: [below](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/SERVICE.md#an-edited-layout-without-reading-it) |
| `GET /session/<id>`, `DELETE /session/<id>` | | info / `{ok}` |
| `GET /nets?session=<id>[&named=1]` | | `{nets}` |
| `GET /pins?session=<id>&net=<name>` | | `{pins}` |
| `POST /r` | `{sessionId, net | indices, terminals, accuracy?, freqHz?, topN?, maps?, async?}` | resistance result |
| `POST /c` | `{sessionId, net | indices, to?, substrateNet?, accuracy?, topN?, maps?, async?}` | capacitance result |
| `POST /summary` | `{sessionId, net | indices, accuracy?, async?}` | summary |
| `POST /net-shapes` | `{sessionId, net}` | `{net, indices}` — shape indices of a net named by RCprobe (net fields, pins, text labels) |
| `GET /jobs/<id>` | | `{jobId, status: running|done|error|cancelled, elapsedSeconds, result?, error?}` |
| `DELETE /jobs/<id>` | | cancel a running job |

With `"async": true` these routes, `/session`, `/neighbours`, `/quick`, `/net-row` and `/export` answer `202 {jobId}` at once; poll
`/jobs/<id>`. With `"patience": <seconds, 1 at most>` besides, the result itself is the answer when it is there by then. Errors: `{"error": {"code", "message"}}` with HTTP 400 (bad input), 404
(unknown session/job/route), 403 (non-loopback client), 503 (feature pack not available), 500 (bug).

Four layouts are kept open (the least recently used goes first), and of their earlier versions the last two
(`RCPROBE_KEEP_VERSIONS`), for a client that still shows one or names it as `baseSessionId`. A session that is gone answers
`RCP-E4004`. Each session caches its last 64 results; of finished jobs the last 24 can be asked for.

## Parasitics table and coupling neighbours

Schema ids: `rcprobe.table.v1` (tables), `rcprobe.result.v1` with `kind: "neighbours"`.
All results carry units and `notes`. Contract: VL3D contract v2 §6 (deviations at the end).

### `POST /table` — parasitics table (Calibre-style result browser)

Request:
```json
{ "sessionId": "…", "kind": "nets", "page": 0, "pageSize": 100,
  "sort": { "key": "cTotalFF", "desc": true },
  "filter": { "search": "OUT*", "netClass": "signal", "group": "TOP/I1_BANK", "layer": "M3", "named": true, "status": "done" },
  "options": { "accuracy": "coarse", "classes": { "ground": ["*VSS*", "*GND*"], "power": ["*VDD*"] },
               "autoR": true, "rMaxRects": 200000, "cacheDir": "/path/optional" },
  "wait": false }
```
* `kind: "nets"` rows (`rows[]`, one per net; geometry columns are immediate):

| Field | Meaning |
|---|---|
| `net`, `named` | net name (`_s<shape>` = unnamed piece) |
| `group` | hierarchy prefix shared by all its shapes (the module) |
| `netClass` | `ground` / `power` / `signal` from name patterns (`options.classes`; defaults `*VSS*`,`*GND*`,… / `*VDD*`,`*VCC*`,…); `floating` for the one row of all fill |
| `floating` | that row only (`net: "floating metal"`, below all others whatever the order): `{pieces, kinds: [{layer, sizeUm: [w, h], pieces}]}`. Its `cTotalFF` is what all nets have to the pieces; it has no R |
| `shapeCount`, `rects`, `layers[]`, `layerSet` | geometry |
| `pins[]` | pin / label names at the shallowest level |
| `cTotalFF`, `cGroundFF`, `cSubstrateFF`, `cCouplingFF` | total; to `ground`-class nets; to the substrate; to every other net. `null` while `status: "pending"` |
| `cFloatingFF` | the part of `cCouplingFF` that goes to fill |
| `cGroundNodeFF` | ground nets only, once every net is evaluated: the ground and substrate part of all other nets together (fill not included). An extracted netlist has this number on its ground net, `cTotalFF` is what the net's own metal has to everything |
| `topAggressor` | `{net, fF}` strongest neighbour that is neither ground nor fill (`fF` = the pair value), or `null` |
| `byMechanism` | `{area, fringe, lateral}` fF |
| `rMaxOhm`, `rMedianOhm` | R from where the net starts (`rFrom`: its label or pin in the top cell, else its driver) to its ends (gates, sources and drains, resistors, contacts of devices): the highest, to `rTo`, and the middle one of `rEnds` ends (METHOD §3). Contacts and poly on the way are included, so it cannot be compared with `rPinToPinOhm` |
| `rStatus`, `rNote` | `done`, `pending`, `off` (`autoR: false`) or `n/a`: no value, and `rNote` has the reason (nothing connected but the metal itself, ends on pieces that nothing joins, more than `rMaxRects` rectangles, without scipy a mesh of more than 120 000 cells, not enough memory). With a value the note says what it leaves out |
| `rEstimate` | `true`: a coarser mesh was used (more than 20 000 rectangles) |
| `rPinToPinOhm`, `rPins`, `rPinNote` | R between the two farthest pins or labels, for nets with ≥ 2 of them; else `null`. Mostly metal, and often many times lower than `rMaxOhm` |
| `status` | `pending` until the background job has evaluated every piece of the net |

* `kind: "couplings"` rows: `{ netA, netB, fF, fFAtoB, fFBtoA, status, minSpacingUm, layerPairs: [{a, b, fF}] }`.
  `fF` is the same value `/neighbours` gives for the pair (METHOD §7);
  `fFAtoB` / `fFBtoA` repeat it, with `null` for the side of a net without wiring outside device interiors. `status: "partial"` while a net of the pair is not evaluated yet. Rows below `filter.minFF` (0.01 fF) **and** below
  `filter.minShare` (1 %) of both nets' totals are hidden. `minSpacingUm` is computed for the rows of the
  returned page (smallest 3-D gap between the two conductors).
* Envelope: `{ schema, kind, rows, total, page, pageSize, nets, pendingNets, pendingR, jobId, jobState, next, draft?, units, notes, devices, groups?, cache? }`.
  `progress` (while the job runs): what `/jobs/<jobId>` says of it, `etaS` and `stage` also beside it.
  `pendingNets` / `pendingR`: nets without capacitances / without a resistance yet. `options.rMaxRects`: nets of more rectangles have no resistance; default 200 000.
  `groups` gives counts per `module` and `netClass` for the filtered rows (for a group-by side bar).
  The first call starts one background job per session/options; later calls return the rows known so far
  and the same `jobId`. Small nets come first: their rows are complete long before those of the supplies.
  `after: <next of the reply before>` (`kind: "nets"`) gives only the rows completed since, with the new `next`; start with 0.
  `draft` is there while the capacitances are preliminary: the edge tables of a layer stack that was never used are not waited for, a general
  table stands in (total C within 2 % on a real layout). `draft` is the job that solves them and puts in the final values (`{jobId, state, done,
  total, stage: "tables" | "nets"}`); all rows then come once more with `after`, and `draft` is gone. Keep asking while it is there: `jobState` is `done`.
  `stage` of a running job is `tables` when somebody waits for final values (`wait: true`) and those are being solved, else `prepare` or `nets`. An edited layout does not take over drafts, nothing on disk is one.
  `wait: true` blocks until the final table is done (CLI, scripts), `wait: "draft"` until every row is there. A job cancelled with `DELETE /jobs/<id>` keeps what it
  finished and is not started again (`jobState: "cancelled"`) until a request says `resume: true`; the same goes for one that failed (`jobState: "error"`, with
  `error: {code, message}` in the reply). `wait` answers with that error.
  `memory: {limitMB, reduced: true, message}` is there when the places of the capacitances did not fit (METHOD §7); the numbers are complete.
* Caching: per session (same layout + technology + options), per process by content (a session on another file
  with the same content reuses the evaluated components; reply `cache: "memory"`), and with `options.cacheDir` or
  `RCPROBE_CACHE_DIR` on disk (`rcprobe-table-c-<key>.json` and `-r-<key>.json`, reply `cache: "disk"`): capacitances and
  resistances have a key each, so other sheet or via resistances leave the capacitances valid. The key is the layout **content
  digest** (`probecore.digest.layout_digest`: shapes in order with layer, purpose, net, hierarchy path and geometry
  quantised to 0.01 nm, pins, text labels, instances, device scopes — no path, time stamp, key order or other
  metadata), the resolved technology (without its name / source path), session options (a layer-map path by its
  content), table options and the engine version.

### `GET /export?sessionId=…&kind=nets|couplings&format=csv|json`
Waits for the table job, then returns the whole table (CSV with a header row, or `rcprobe.table.v1` JSON).
`POST /export {sessionId, kind, format, options?, filter?, tech?}` does the same for the table as it is configured on screen.

### `POST /neighbours`
```json
{ "sessionId": "…", "net": "OUT", "top": 8, "accuracy": "coarse" }          // or "indices": [ … ]
```
```json
{ "kind": "neighbours", "C_total": 12.73, "neighbourCount": 3,
  "totals": { "area": 3.12, "fringe": 8.07, "lateral": 1.54, "all": 12.73 },
  "neighbours": [
    { "net": "IN", "fF": 2.945, "aToB": 2.945, "bToA": 2.945, "share": 0.231, "minSpacingUm": 1.0,
      "strongest": { "a": { "shapeIndex": 0,  "at": { "x": 20.0, "y": 4.0, "zUm": 4.2 },  "layer": "M4" },
                     "b": { "shapeIndex": 85, "at": { "x": 20.0, "y": 5.0, "zUm": 2.35 }, "layer": "M3" },
                     "fF": 2.857 },
      "shapeIndices": [85],
      "byMechanism": { "area": 0.0, "fringe": 2.857, "lateral": 0.088 } } ],
  "notes": [ "…" ] }
```
`fF` is the value of the Couplings table; `aToB` and `bToA` repeat it (`bToA` is `null` for the substrate and for nets that are
device interiors only).
`totals` sums them over every neighbour and the substrate, also beyond `top`: `share = fF / totals.all`, and within
one mechanism `byMechanism.<m> / totals.<m>`. `C_total = totals.all`.
`substrate` appears as a neighbour (no `b`; `minSpacingUm` = smallest vertical gap). `a` is a point on the
selection's edge or face where the strongest contribution sits, `b` the closest point of the neighbour's shape.
`shapeIndices` are the neighbour shapes that receive coupling (for highlighting).

### `POST /quick`
`{sessionId, net | indices, names | instance, top: 5, parts: ["c", "r"], tier: "quick", accuracy, tech, async}` → `rcprobe.quick.v1`: one net and nothing else. `instance` is a coil:
the net that ends in it. With `indices` the net is that of the metal; `names` are tried when the shapes are no metal the technology knows (a net a viewer has a
pin figure of only), then the metal below them. A client may ask for the two parts side by side and show each when it is there; `parts: []` gives the metal only.

`tier`: `quick` (default) answers in a second or two, also for a supply net; `full` gives the numbers of the full extraction, whatever it
takes (`accuracy: "fine"` implies it). They are the same numbers for most nets. Where they are not, the reply says so:

* `tier`: the one that answered; `estimate`: `true` when a part of the reply is not the full extraction's number, and in `c` and `r` for that part alone;
* `c.sampling` (`null` for `full`): `samples` places have a part in this net, `evaluated` of them were looked at; `drafts` > 0: tables of the
  layer stack were rough (the first minute with a new technology). Such an answer is not kept: asking again later gives the better one. Once a full
  extraction has run in the session, its numbers are used;
* `r.estimate`: a coarser mesh was used (nets of more than 40 000 rectangles).

* `net`, `shapeIndices`, `layers`, `joint` (shapes of the coil the net ends in: drawn with it, not measured with it), `alongside` (metal behind
  that coil, up to its other end), `title` for metal without a name (`unnamed M9 in A/B`, also in the rows of `couplings`; `null` otherwise);
* `c`: `cTotalFF`, `cGroundFF`, `cSubstrateFF`, `cCouplingFF`, `cFloatingFF` (the part of the coupling that goes to fill), `byLayer`, `maps` (`shapeIndices`, `capFF`), `couplings` (the strongest other nets, without the
  substrate): `net`, `fF` (as in `/neighbours`), `share`, `mechanism`, `minSpacingUm`, `at` and `other` (`{shapeIndex, at, layer}` of
  the strongest place), `placeFF`, `netClass` (`floating`: all fill together, which comes in addition to the `top` nets); `reachUm`: a change of the layout farther away than this does not show in `c`;
* `r`: `ohm` (the highest), `median` (of all ends), `paths` (`{from, to, ohm, layers: [{layer, share}]}`, highest first; ends as `{label, kind, also, spec}`, `spec` being a terminal for `/r`),
  `endPoints`, `devices`, `note` when there is no value. Labels of the net's outermost level are ports; contacts that share metal are one end point. With fewer than two of them the value is that
  to the far end of the metal, or from end to end;
* `through`: `[{instance, from, to, ohm}]`, end to end through a coil whose metal joins this net to another;
* `takenOver: true` in a part whose earlier value an edit of the layout cannot have changed.

### `POST /net-row`, `GET /table-state`, `POST /net-names`
`/net-row {sessionId, net, options, tech}` → `{row}` of the net table for one net, without starting the table's job. `/table-state?sessionId=` →
`{state: none | running | done | cancelled}` and starts nothing. `/net-names {sessionId, namesFrom}` → `{nets: [{net, names, shapes, pins}], version, namesFrom?: [{file, how, nets}]}`; `namesFrom`: a netlist, LVS folder, DSPF or table on the machine of the
service that has the schematic's names ([PORTING.md](https://github.com/chloeyntu-byte/vl3d-probecore/blob/main/docs/PORTING.md) §7), `null` for none. It
also gets ready in the background what `/quick` needs, so call it when the user starts to look for a net; not with `prepare: false`, for the names alone.

### Python and CLI
```python
s.table('nets', page=0, page_size=100, sort={'key': 'cTotalFF', 'desc': True}, filt={'search': 'OUT*'}, wait=True)
s.export('couplings', 'csv')
s.neighbours('OUT', top=8)
```
```
rcprobe table LAYOUT [--kind nets|couplings] [--search 'OUT*'] [--sort -cTotalFF] [--format csv] [--no-r]
rcprobe table LAYOUT --kind both -o DIR          # nets.csv and couplings.csv from one run
rcprobe compare A B [--top 20] [-o all.csv|all.json] [--json]
rcprobe neighbours LAYOUT NET [--top 8]
```

### More fields in the replies
* Table rows add `netClass`, `layerSet`, `named`, `byMechanism`, `rPins`, `rStatus`, `rNote`; `group` is the
  hierarchy prefix (the module) and the other grouping keys are separate fields.
* `compare` (`rcprobe.compare.v1`): A and B are layouts or folders `table -o` wrote. A row per net of both, the largest change of C first: `cTotalFF`, `cGroundFF`, `cSubstrateFF`,
  `cCouplingFF`, `rMaxOhm`, `rMedianOhm` as `{a, b, delta, relative}` and the three `couplings` that moved most; `onlyA`, `onlyB`, `summary`. Nets are paired by name, those
  without one by where their metal lies.
* With `--names` the tables have the schematic's name in `net` (`netA`, `netB`) and the layout's in `layoutNet` (`layoutNetA`, `layoutNetB`), also `/export` once names are known.
* Coupling rows add `fFAtoB`, `fFBtoA`, `status`.
* `/jobs/<id>` adds `jobId`, `kind`, `elapsedSeconds`, `error`. A job that is `done` has `done == total`; one that did not do all it counted ends as `error`.
* `/neighbours` adds `share`, `aToB`, `bToA` per neighbour, `C_total`, `totals`, `neighbourCount`, and lists the substrate as a neighbour without `b`.

### Additions for the result window and the viewer modes

`POST /table` also takes:

| Field | Meaning |
|---|---|
| `groupBy` | nets: `module` \| `netClass` \| `layerSet`; couplings: `layerPair` (dominant pair) \| `netClass` (class pair). Rows are re-ordered by group (classes ground, power, signal first; others by name), keeping `sort` inside each group, and the reply adds `groupList: [{key, count, offset, pending, sums: {cTotalFF, cGroundFF, cSubstrateFF, cCouplingFF} \| {fF}}]` (`offset` = index of the group's first row) |
| `columns` | optional columns to compute: `["rToFarthestTerminalOhm"]` starts a background pass (label → electrically farthest ideal-device contact: one port solve with the label and up to 24 of the geometrically farthest device contacts, the largest pairwise R wins). Rows then carry `rToFarthestTerminalOhm`, `rFarthest: {from, to}`, `rFarthestNote`, `rFarthestStatus` (`pending`/`done`/`n/a`). Nothing is computed while the column is not requested |
| `locate` | `{net}` (nets) or `{net, other?}` (couplings: that pair, else the first pair touching `net`); the reply adds `located` (index in the final order, `-1` when absent). With `locate.page: true` the returned page is the one containing it |
| `options.mergeSubstrate` | report the substrate bucket as part of `cGroundFF` (`cSubstrateFF` becomes 0) |

Replies add `columnJobs: {column: jobId}` while optional-column jobs run, and for couplings
`spacingPending` (pairs without `minSpacingUm` yet; the page itself is always computed, the rest is filled
by a background job started after the electrical job) and `sortIncomplete: true` when sorting by
`minSpacingUm` while some are missing (those rows go last). Coupling rows add `classA`, `classB`. `groups`
also counts `layerSet`.

`POST /terminals {sessionId, net}` → `{kind: "terminals", net, pins: [{name, layer, hierPath, source, at: {x, y}, spec}],
devices: [{path, cell, at: {x, y}, layer, rects, spec}], notes}` — the R end points the UI offers
(`spec` is ready for the `terminals` of `/r`). Devices are the ideal device instances whose interior
geometry belongs to the net (none unless the device mode is `ideal`).

Python: `s.table(..., group_by=, extra=, locate=)`, `s.terminals(net)`, `s.farthest_r(net)`.

Window helpers (served only by `rcprobe ui`; loopback like everything else):

| Route | Reply |
|---|---|
| `GET /ui/`, `GET /ui/<path>` | the window (`web/ui/index.html`), files of `web/` |
| `GET /ui-api/config` | `{version, layout, tech, profile, labels, options, cacheDir, net, uiUrl, viewer: {available, mode: url\|home\|null, url?, reason?}}` |
| `POST /ui-api/open {layout, tech?, labels?, options?}` | session info + `layoutPath`, `techPath`, `hints` and `techCheck` (technology check summary); the `layerMap` option is a path; remembered in the recent list |
| `GET /ui-api/recent` | `{recent: [{layout, tech, cell, openedAt}]}` (`<state dir>/recent.json`) |
| `POST /ui-api/tech-check {tech, layout?, layerMap?}` | `{ok, summary: {errors, warnings, info}, hints: [{level: error\|warn\|info, text, fix?, code?}], assumed, layers}` from `tech check` (`fix` = the assumption used) — never an HTTP error for bad user data |
| `POST /ui-api/viewer-link {layout?, net?, view?, group?, other?, tech?, options?}` | `{url, viewer, layout: {library, cell, view}}` (see UI.md); `RCP-E4009` when the viewer is unavailable |
| `POST /ui-api/suggest-map {layout?, tech?, streamMap?, minConfidence?}` | `{rows: [{layout, tech, role, confidence, reasons, shapes, create}], unmapped, techUnused, textLayers, map}` (`map` = the `--layer-map` content) |
| `POST /ui-api/save-map {map, name?}` | writes `<state dir>/layer-maps/<name>.json` → `{path, layers}` |
| `POST /ui-api/convert {files, format?, name?, layerMap?}` | `tech convert` to `<state dir>/tech/<name>.tech.json` → `{path, name, layers, dielectrics, assumed, notes, check}` |
| `GET /ui-api/doctor` | `rcprobe.doctor.v1` plus a `viewer link` item |
| `POST /ui-api/viewer-config {url}` | set / clear the viewer address for this run → `{viewer}` |

## The modules

RCprobe is what remains in `rcprobe/`: capacitance (`cap.py`: totals and evaluation; `outlines.py`: the records; `edgefield.py`: edge tables of the loaded technology; `quick.py`, `estimate.py`: one net at once; `field2d.py`: an
independent field solver for checks), resistance between
terminals (`resistance.py`), tables (`table.py`), coupling neighbours (`neighbours.py`), the resistance of a net from
its driver to its devices (`ends.py`), two versions side by side (`compare.py`), what the command line remarks on (`advice.py`), the window's server side (`ui.py`), `queries.py` (all of it as a `Feature`) and
`pack.py` (its routes).

`import rcprobe.<module>` still works for every module that moved and gives the same module object
(`rcprobe.geom is probecore.geom`). New code imports from `probecore`.
