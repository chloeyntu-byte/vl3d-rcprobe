# RCprobe: result window and viewer modes

RCprobe has two faces that show the same tables (`web/table/`):

* **its own window** (`rcprobe ui`), with or without the viewer: *Quick* for one net, and a PEX-style result browser that a *full
  extraction* fills: every net's capacitance split and resistance, the net-to-net coupling table, search, grouping, details, export;
* **inside Layout 3D Viewer**, under *Analysis ▾*: *Quick* for the net being drawn, *Full extraction* for all nets, *Coupling neighbours*.

Each opens the other at the same layout and net. All numbers are engineering estimates (sheet-network R, 2.5-D rule C), not
sign-off extraction; see [METHOD.md](METHOD.md). Current and current density are Iprobe's subject ([IPROBE.md](https://github.com/chloeyntu-byte/vl3d-iprobe/blob/main/docs/IPROBE.md)).

## The window

```bash
rcprobe ui top.json.gz --tech my.tech.json                         # prints http://127.0.0.1:<port>/ui/?layout=…
rcprobe ui top.json.gz --profile my.profile.json --vl3d-home ~/layout-3d-viewer --net OUTP
rcprobe ui --vl3d-url http://127.0.0.1:8765                       # open layouts from the page ("Open…")
```

| Option | Meaning |
|---|---|
| `layout` | schema-v2 layout JSON opened at start (optional; *Open…* takes a server-side path, *Recent* lists earlier ones) |
| `--tech` / `--profile` | technology: an `rcprobe.tech.v1` file or a Layout 3D Viewer layer profile (`--profile` is also given to a viewer started with `--vl3d-home`) |
| `--layer-map` | role-based layer map JSON (`rcprobe tech suggest-map`); also a setting |
| `--labels`, `--options`, `--device-mode` | as for the other subcommands; they override the page's settings for this run |
| `--net NET` | net shown at start |
| `--port N` | loopback port (default: a free one); the page and the HTTP API share it |
| `--vl3d-url URL` | a running viewer (1.3 or later) that has the RCprobe plugin |
| `--vl3d-home DIR` | a viewer checkout: rcprobe starts `node DIR/tools/server.mjs --plugins …` (with every probe plugin of this installation) on the first *Open in 3D*, with `VL3D_PYTHON` set to rcprobe's own interpreter, and stops it on exit. `--vl3d-arg=…` (repeatable) passes more arguments, e.g. `--vl3d-arg=--data-dir --vl3d-arg=/scratch/vl3d` |
| `--node` | node executable for `--vl3d-home` (default `$NODE`, else `node`) |
| `--vl3d-data-dir` | data and state directories of a viewer started with `--vl3d-home` (default `RCPROBE_VL3D_DATA_DIR`, else `<state dir>/vl3d`); imports never go into the viewer checkout's own data directory. `--vl3d-arg=--data-dir …` wins |
| `--cache-dir` | table cache (also `RCPROBE_CACHE_DIR`; default `<state dir>/table-cache`). A viewer started by rcprobe inherits it, so its parasitics mode reuses what the window computed |
| `--state-dir` | recent list and the viewer child's log (default `RCPROBE_STATE_DIR`, else `~/.local/state/rcprobe`) |
| `--open` | also open the page in the default browser |

The page opens in **Quick**: type a net (or start with `--net`) and see its R, its C and the five strongest couplings; a click on a coupling goes on to
that net. **Full extraction** fills the tables when *Run full extraction* is pressed. Another layout, technology or convention empties them again.
`?view=nets|couplings` in the address opens that tab, `&run=1` extracts at once.

The page:

* **Top bar** — layout (cell, shape count), technology (file name, or *textbook defaults*, and how many
  values were assumed), device convention, precision; *Open…*, *Settings*, *Open in Layout 3D Viewer*,
  light/dark. Technology problems appear under the bar as one line that opens to the list (missing file, assumed
  thicknesses or conductivities, layers the layout uses that the technology does not describe) — the
  layout is still indexed with defaults instead of failing.
* **Nets** — one row per net: class (ground / power / signal), module (hierarchy prefix), C total,
  C → ground, C → substrate, C coupling, top aggressor, R pin–pin, shape count, layers. Optional columns
  (*Columns*): pins, and **R label → far device** — from the net's label to the electrically farthest
  device contact (one port solve per net, computed only while the column is shown).
* **Couplings** — one row per net pair: C coupling (one number for the pair),
  minimum 3-D spacing, layer pairs. Spacing is computed at once for the rows on screen and in the
  background for the rest; sorting by spacing shows *computing…* until then.
* **Search** — substring or glob (`OUT*`, `*_N`), evaluated by the backend, so 10⁴-net tables stay
  responsive. `/` focuses it.
* **Group** — by module, net class or layer set (couplings: dominant layer pair, class pair). Group rows
  show the count and the sums of the capacitance columns; click (or ←/→ on the row) to collapse.
* **What the numbers rest on** — where the technology has no real value, a badge beside C or R names the most important gap: *placeholder
  heights* (every C, and nothing else says so in the picture), *assumed dielectric*, *assumed sheet R*, *assumed via R*. In the viewer
  a click opens the *Technology* window where they are entered.
* **Fill metal** — many equal pieces that nothing is connected to are one net, *floating metal*; *Options* (window: *Settings*) makes every piece a net again.
* **Waits** are shown in the lower right corner, as in the viewer: what is being done, how much of it is finished, the time left where that
  can be told. Everything there is what the backend reports (`API.md`, "Progress"). A failure stays until it is dismissed.
* **Rows** fill in while the background job runs (a ring in the last column = pending; *Cancel* is there and in the status bar;
  what is finished stays, *Continue* takes the rest up again). Units switch automatically (aF / fF / pF, mΩ / Ω /
  kΩ, nm / µm) with right-aligned tabular figures; an empty R cell has its reason as a tooltip.
  *R max* is the resistance from the net's port, or its driver, to the farthest device end on it, through contacts and poly, so it is much higher than *R pin–pin*, which is mostly metal between two labels; *R median* and *R pin–pin* are columns that can be switched on.
* **Keyboard** — ↑/↓, PgUp/PgDn, Home/End move; Enter opens the row in the viewer; ←/→ collapse and
  expand groups.
* **Detail** (right) — the capacitance split (ground / substrate / coupling bar, by mechanism, by layer
  pair), for a ground net also what all other nets have to ground (*On the ground node*, the number an extracted
  netlist has there), the strongest neighbours (the pair values of the Couplings table; click one: the coupling row of that pair), resistance: pin–pin and
  label → far device from the table, and **any two end points on demand** (pins, labels, device contacts
  of the net; *Pin matrix* gives all pin pairs), and the assumptions behind the numbers.
* **Export** — CSV or JSON of the table as configured, all rows or those the search keeps, through the backend's `/export`
  (waits for the job).
* **Technology notes** come from `rcprobe tech check` (missing values and the assumption that replaces
  each, implausible units, layout layers the technology does not describe); the top bar counts errors and
  warnings, the notes under it list them, and every detail view repeats the important ones under
  *Assumptions*.
* **Environment** (top bar) shows `rcprobe doctor`: interpreter, numpy / scipy, encodings, cache and
  temp directories, solver path, self-test, and whether the viewer link is configured.
* **Settings** (stored in the browser; *Export JSON* / *Import JSON*; command-line options win and are
  shown locked): device interiors (ideal / excluded / conductor, device cell globs), substrate merged into
  ground, virtual connect, what counts (as the fields are, as sign-off extractors count), net-class name patterns, precision, automatic R on/off and its size limit,
  cache directory, viewer address, and **technology and layers**: the layer-map file (`--layer-map`),
  *Suggest layer map…* (the result of `rcprobe tech suggest-map` with confidence and reasons; untick rows,
  *Save and use* writes the confirmed map under the state directory) and *Convert process files…*
  (`rcprobe tech convert`: EMX process files, ITF, ICT, Calibre xRC rules, VL3D profiles, merged first-wins
  into an `rcprobe.tech.v1` file, with its check; *Use as technology* re-opens the layout with it). ITF / ICT
  import is marked as not yet validated against real files.

### Opening the viewer

*Open in Layout 3D Viewer* (toolbar: current row or the whole layout; every row has a cube button;
Enter on a row) asks the rcprobe server to

1. reach the viewer (`--vl3d-url`, or start it from `--vl3d-home`; without either the buttons are
   disabled and their tooltip says how to configure one), check that it runs with RCprobe mounted and switched on;
2. make the layout available there with the viewer's own API — the catalog when it already serves that
   layout (compared by content: another path or a `.gz` twin does not matter), else `POST /api/streams/import` with the server-side path (cached per file and modification
   time);
3. return a deep link that the page opens in a tab named `rcprobe-vl3d` (re-used by later clicks):
   `/public/?library=…&cell=…&view=layout&mode=rc-parasitics&rc-parasitics.net=OUTP&rc-parasitics.view=nets`
   plus `rc-parasitics.run=1` (the window has the values already), `rc-parasitics.ui` (the window's address, for the way back), `rc-parasitics.tech` and
   `rc-parasitics.opts` (the window's conventions, so both sides compute the same numbers).

The browser never talks to the viewer across origins; the rcprobe server does it.

## The viewer modes

Register the plugin once (`vl3d plugins add "$(python -m probecore plugins)"`), or let `rcprobe ui --vl3d-home` do it. The manifest declares the modes with
`"activation": "lazy"`: until one is chosen in *Analysis* no plugin code is loaded, no listener is attached and no object
exists. Everything a mode created is gone when it is switched off (the browser test checks docks, panels, colour layer, labels,
legend, overlay objects, the canvas' listeners and the viewport size). They need the viewer's local server; on a static
deployment they are listed as unavailable with the reason.

A switch on top of the panel goes from **Quick** to **Full extraction** and back; the net on show goes along.

* **Technology.** The backend reads the layer profile the viewer uses (heights, dielectrics, tables by width). What you edit in *Layers →
  Technology…* goes on top of it with every request: material, conductivity, sheet or via resistance change R, a
  thickness changes R and C (the layers above move along). The layout is not indexed again.
* **Only what is asked for.** A mode that is off does nothing when the layout file changes. A mode that is on works out the net on
  show again and nothing else; the backend indexes the change when it is first needed and takes over what the change cannot have
  affected. Tab, order, grouping, search, hidden neighbours and camera stay.
* **Speed without a GPU.** The mode declares the shapes it is colouring (`api.overlay.focus`): on a still view a new net, a hidden
  neighbour or another mechanism repaints only those. A new view is the expensive part: Quick keeps the camera and has a *Go to* button
  (*Go to the net at once* in its options), and in the tables *Fly to the selected row* can be switched off.
* **Inner nets stay visible.** The coloured shapes are drawn in front of the metal that covers them, the rest in neutral grey.
  *See through other metal* (on by default, kept for all modes) switches to what the eye would see. Coloured shapes still hide
  each other.
* **Names.** Inner nets have no name of their own in a layout and are called after a device pin (`A/M1/D`). Once another plugin has
  matched the layout with the schematic (Iprobe, when it maps a simulation), the schematic's names are shown, the layout's are in
  the tooltip, and both are found.

### Quick (`rc-quick`)

For the net being drawn. Type its name (part of it, `*` and `?`), or click its metal in the 3D view, whether the layout has a name for it or not (metal
without one is called after its layer and place, *unnamed M9 in A/B*). A net that is already selected in the viewer is taken over:

* **C total**, the share to ground and substrate, and the **five strongest couplings**: the other net, fF, share, mechanism, layers and gap. In 3D
  each has a link and a numbered label where it couples most; a click on the row goes there. The net is coloured by the C of its shapes.
* **R** from the net's own label (or, without one, between the two contacts farthest apart) to device contacts and other labels, the highest five,
  each with the layers it is in. A click on a row colours the way by the voltage drop and labels the largest parts; a second click goes back.
  With many contacts, 16 that are spread over the net are used.
* A supply net with very many edges is estimated from a part of them (METHOD §4); other nets have the numbers of the full extraction.
* A net that ends in a coil also has the resistance **through the coil** to its other end; selecting the coil does the same.
* After a change of the layout the same net comes back by itself, with the difference to the version before; at once and without a request when
  nothing within reach of it changed. Until the new numbers are there the old ones stay, dimmed.

Nothing is computed for any other net, so it takes a second or two. A large net (a supply) is sampled: the panel then says **estimate**, and
differences below 3 % to the version before are not shown. *Recompute exactly* gives this net the precision of the full extraction. With a technology that is
used for the first time the panel says **preliminary** and corrects itself when its tables are ready. Everything else is **final**: the numbers of a full extraction.
Deep link: `rc-quick.net`.

### Full extraction (`rc-parasitics`)

R and C of every net and all couplings, in a dock under the 3D view, when *Run full extraction* is pressed. The rows of small nets come first. The panel shows what is
done with *Cancel*, the time it took, and the
detail of the row (capacitance split, neighbours, resistance between any two end points); under *Options* the facts (layout, technology),
the conventions (*What counts*: the fields as they are, or as sign-off extractors count; device interiors, device cells, what wiring has to device interiors, contacts beside a gate, precision,
substrate counted as ground), *Schematic names* (a netlist, LVS folder, DSPF or table; the tables, the search and Quick then use its names) and the link back to RCprobe's window.

* With a technology that is used for the first time the table is complete early but marked **draft**: general tables stand in for its own until these
  are made. *draft — refining…* shows how far that is; the final values then replace all rows by themselves.
* When the layout, the technology or a convention changes, the table stays, marked **outdated**, until *Update* is pressed. Nets the change
  did not touch are taken over. The net on show is worked out again at once, and so is any row that is selected meanwhile.
* Selecting a net row selects the net in the viewer, flies to it and colours its shapes by capacitance contribution (colour bar;
  hovering a shape shows its value); the coil it ends in is drawn along in one colour.
* Selecting a coupling row shows both nets in two colours, fades the rest and draws a link with a label (`A ↔ B · fF · gap`) at the
  strongest coupling location.
* Picking a net in 3D, in the lists or with the find box selects its row and removes everything shown for the former one. The row
  is found by the metal, not by the name: a name drawn inside a cell (`MINUS` of a capacitor) leads to the net it is connected to. Without
  a table the net is worked out alone.
* *Compute R* in the detail colours the net by the resistance that is left towards the second end point, and labels the three largest
  contributions. *Pick in 3D* takes a clicked point as end point; Escape cancels.
* Deep-link parameters: `rc-parasitics.net`, `.run=1` (extract at once), `.view=nets|couplings`, `.group=module|netClass|layerSet`, `.sort=-cTotalFF`, `.search`,
  `.other` (second net of a coupling), `.ui`, `.tech`, `.opts`.

### Coupling neighbours (`rc-coupling`)

For the selected net, a physical trace, or `rc-coupling.net`: the strongest neighbours, each in its own colour, the rest faded; a link
from the net to each neighbour's strongest coupling location, width by fF; labels `net · fF · gap`. The list sorts by C, share,
name or gap; the check box in the neighbour's colour hides or shows it; a click flies to the place. *Mechanism* (area,
fringe, lateral) filters: values, shares and links then use that mechanism only. *Neighbours* sets how many are listed. C is
the value of the Couplings table. *Share* is C divided by the sum over
**all** neighbours and the substrate, within the chosen mechanism; the line under the list states the denominator. A
neighbour keeps its colour while the same net is shown, whatever the filter, the order or the number.

## Limits and conventions

* Gate regions (poly over diffusion) belong to the device (default `gateRegions: ideal`): they are not
  part of the measured conductor, so the channel capacitance is left to the device model. What other nets'
  wiring couples to the gate region is part of the gate net (METHOD §4). The window and the parasitics mode repeat this under *Assumptions*.

* Estimates: ±20–30 % per number is the expected spread against sign-off extraction (see the README);
  rankings and splits are the useful part.
* Table caches are keyed by **content**, not by file: a digest of what the engine reads (shapes in order
  with layer, purpose, net, hierarchy path and geometry at 0.01 nm; pins; text labels; instances; device
  scopes) plus the resolved technology and the options that change results. A viewer's imported copy of
  a layout therefore finds the table the window computed — in the same process from memory, across
  processes through the cache directory. The digest of a 150 000-shape layout takes about 0.4 s on one core.
* The tables evaluate each connected piece once (smallest first). On large layouts the first electrical
  numbers appear within seconds and the rest fill in; R is worked out for nets of at most
  *rMaxRects* rectangles (settings).
* Couplings below 0.01 fF and below 1 % of both nets' totals are hidden.
* A net known to the viewer but not to RCprobe (for example, only the viewer's physical trace names it)
  cannot be located in the table; the Coupling neighbours mode works with the trace itself.
* Settings are per browser (window: `localStorage` `rcprobe.ui.*`; viewer: the plugin storage `vl3d.ext.rcprobe.*`; values stored under the
  former id `rc-probe` are still read); a deep link from the window carries its conventions for that viewer tab.

## Files

| Path | Role |
|---|---|
| `web/plugin.js`, `web/modes/` | plugin entry and its modes (`parasitics.js`, `coupling.js`); shared `common.js`, `draw.js`, `modes.css` |
| `web/table/` | the tables (`table.js`) and their columns and requests (`columns.js`), detail (`detail.js`, `detail.css`), wording (`format.js`), API client (`client.js`) |
| `web/ui/` | the window (`index.html`, `app.js`, `settings.js`, `app.css`) |
| `web/kit/` | copy of the viewer's kit for the window (`tools/sync_kit.mjs`); inside the viewer the modes use `api.ui.kit` |
| `rcprobe/ui.py` | `rcprobe ui`, `/ui/` static files, `/ui-api/*`, viewer link / child process |
| `probecore/terminals.py`, `rcprobe/terminals.py` | R end-point candidates of a net; label → farthest device R |
