# RCprobe — method

RCprobe answers two interactive questions about a conductor picked in a layout viewer:
*how many ohms between these two points* and *how many femtofarads to that other net*,
in well under a second, with an accuracy target of "most nets within ±20–30 % of a
sign-off rule-based extractor, ranking preserved". It is **not** a sign-off extractor.
This page describes what a rule-based extractor does, what RCprobe does instead, and
where the two differ.

## 1. What a rule-based (table-driven) extractor does

A production RC extractor of the Calibre xRC / StarRC / Quantus family works in four stages.

1. **Connectivity and devices (LVS front end).** Layers are combined by derived-layer
   rules into conductors, vias and device recognition layers. Gate poly splits diffusion
   into source and drain, resistor markers cut poly into a device body, and cells declared
   as black boxes (*xcells* / *ideal cells*) keep their interior out of the parasitic
   network: the device model already accounts for it. Nets are named from source
   (schematic) names after LVS comparison.
2. **Resistance.** Each conductor polygon is fractured into rectangles. Every fragment gets
   `R = rho(w, s, T) * L / (W * t(w, s))` where resistivity and thickness come from
   width/spacing look-up tables (dishing, erosion, barrier effects), etch bias is applied to
   the drawn width, and `TC1/TC2` scale to the circuit temperature. Each via cut is a
   resistor (arrays may be merged into `R_cut / n`). The resulting network is reduced
   (series/parallel, small-resistor merging) before it is written out.
3. **Capacitance.** The process stack (layer heights, thicknesses, layered and conformal
   dielectrics) is characterised once by a 2-D/3-D field solver on canonical patterns
   (a line over a plane, lines between planes, neighbours at many spacings, crossing
   lines ...). The run measures, for every conductor edge and area, the local context —
   width, spacing to the nearest same-layer neighbour, which conductors lie above and
   below, how much of them is shielded by nearer conductors — and looks the capacitance
   up in those tables: *area* (plate) capacitance to the overlapped conductor, *fringe*
   from edges to conductors above/below, and *lateral* coupling to facing neighbours.
   Couplings below a threshold are grounded; the ground node (`GROUND VSS` style) also
   receives every net's substrate capacitance.
4. **Netlist.** Distributed R and C (and coupling C) are written as DSPF / SPEF with node
   coordinates and instance pins.

## 2. What RCprobe does

| Stage | Rule-based extractor | RCprobe | Difference / effect |
|---|---|---|---|
| Conductors | derived layers from the full rule deck | declared layers from the technology file (`kind`: metal, poly, diffusion, via, contact; `marker` layers only cut) | only what the tech file declares; no derived layers |
| Connectivity | LVS connect statements | same-layer overlap or shared edge (corner-only excluded); cuts connect only their declared endpoint layers with positive-area overlap — the VL3D physical-trace rules | equivalent on routing; device semantics only via `cutBy` (gate cuts diffusion, resistor marker cuts poly) and ideal cells |
| Virtual connect | `VIRTUAL CONNECT NAME` joins same-named pieces | `virtualConnect` (default on): C summed over the pieces; R refuses to cross pieces (`RCP-E2005`) |
| Gates, junctions | gate = poly over diffusion, a device layer; junction capacitance in the device model | where a conductor cuts a diffusion layer, the overlap is a gate (kept for connectivity, never part of a measured conductor; diffusion is cut by poly unless the technology says otherwise); conductors at the silicon surface get no area/sidewall capacitance to the substrate | flat layouts without device information still follow the device convention; what a gate has to its own source and drain is left to the transistor model, contacts beside it count (§4) |
| Devices | recognised by rules; the inside of an ideal cell shields, wiring of other nets next to it sees ground, its own terminals are no load | `idealCells` / `idealDeviceKinds`: the same (`deviceCoupling`, §4); `excludeCells` drops them entirely | no device recognition; user lists the ideal cell patterns |
| Net names | schematic names | layout net names, pins, text labels (shallowest hierarchy wins); unnamed components `_s<shape>` | names only where the layout carries them |
| Sheet R | rho(w, s) and t(w, density) tables, bias, TC | `sigma` or `Rs` per layer; `rhoVsWidth`, or tables over width and spacing of resistivity, thickness and line width (§3) where the technology has them; no temperature | with the tables, sheet resistances of lines within 3 % of the extractor; without them minimum-width lines come out up to 60 % too high |
| Current flow | 1-D fragment resistors | 2-D finite-volume sheet network per layer (see §3) | RCprobe resolves current spreading at corners, T-junctions and wide plates; still no vertical current inside a layer |
| Vias | per cut (or merged arrays) | cuts within 1.6x cut size are one array: `n / R_cut`, split as two halves through an array node, area-weighted over the cells it lands on | equivalent for arrays; a contact on diffusion can have another value than one on poly (`resistancePerCutByLowerOhm`) |
| C area | tables with shielding | z-buffer of the vertically nearest conductor (any net) under/over every patch of the selection; `eps0 * eps_series * A / gap`; uncovered area goes to the substrate | exact for parallel plates; layered dielectric in series |
| C fringe / lateral | tables by width/spacing/context from a field solver, made once per process | the cross-section at samples of every edge: actual width, neighbour on the layer, everything visible below and above; put together from edge tables a 2-D field solver makes for the loaded stack (§4) | no 3-D corner, via or conformal-dielectric terms |
| Ground | one `GROUND` node receives what every net has to the ground wiring and to the substrate | substrate reported as its own bucket (`substrate`), can be relabelled (`substrateNet`) | compare `C_to(VSS) + C_to(substrate)` with the extractor's "to ground", and the ground net with `cGroundNodeFF` of the table |
| Output | DSPF/SPEF | JSON: totals, per-layer / per-via / per-shape breakdowns, heat-map scalars, bottlenecks; DSPF experimental | [PEX_MODEL.md](PEX_MODEL.md) |

### Layers without a role

A layout often has layers the technology says nothing about. Two of them would change which nets there are, so they are looked for by the
way they are drawn (`probecore/plates.py`), the same for every plugin because it happens while the technology is loaded:

* **The top plate of a capacitor.** Cuts of one via layer lie in its shapes, and those lie on the metal below. Without that layer the cuts seem
  to reach the bottom plate and both terminals are one net. When the layout says that these places are capacitors, the layer becomes a metal
  between the two (its height is assumed); of layers drawn around each other the tightest one is taken. When it does not say so, nothing is changed
  and a warning tells which layer to give a role. `kind: "ignore"` in the technology ends the matter.
* **The film of a resistor.** Poly and diffusion inside an instance the layout calls a resistor do not join its two ends, whether or not a
  marker layer shows the body.

A layout whose layers carry only a place in an order (an exporter without process data spaces them evenly to draw them) gets textbook thicknesses and
gaps in that order, below and above the layers whose heights are known; all of them are listed as assumed.

## 3. Resistance model

* For each conductor layer the selection is reduced to a union of non-overlapping
  rectangles (slab decomposition, vertically merged). Slanted edges are stepped at a slab
  height `h` of a quarter of the polygon's mean width (`2 * area / perimeter`); the mid-line
  interval of each slab preserves its area exactly. A stair-stepped edge conducts worse than
  the true edge (the step corners are dead zones): for the resistance mesh only, each stepped
  side is widened by `0.26 h |sin 2θ|` (θ = edge angle). Calibrated on a 45° strip against the
  step → 0 limit (the uncorrected error is first order in `h/w`: +12 % at `h = w/4`, +6 % at
  `w/8`, +3 % at `w/16`); with the correction a 45° strip is within 2 % (coarse) / 0.1 %
  (fine) per unit length and the octagonal spiral of the VL3D example is within 3 % of
  `Rs · ℓ / w` on its centre line. Areas used for capacitance stay exact.
* **Lines as they are on silicon.** `Rs` of a rectangle is `rho(w, s) / (t f(w, s)) · w / (w + d(w, s))` when the technology has tables of
  the resistivity (`rhoVsWidthSpacing`), the thickness relative to the nominal one (`thicknessVsWidthSpacing`) and the actual minus the drawn
  width (`widthBiasUm`), each side of the line with its own spacing. A line of minimum width that stands alone can be 60 % wider on
  silicon than drawn, one in a row of lines 30 %. The importer reads all three from plain-text rule files; a thickness given as a function
  of the metal density is tabulated for evenly spaced lines, `density = w / (w + s)`.
* Each rectangle gets a tensor mesh. Breakpoints: its own corners, the edges of the
  rectangles touching it across a horizontal interface, via-array footprints, terminal
  boxes, a geometric grading around every breakpoint (0.5, 1.5, 4 x the transverse size in
  `coarse`; 0.25 ... 8 x in `fine`), a transverse split (2 / 4 cells) and a cap on the cell
  aspect ratio (12 / 3). Breakpoints are propagated across every horizontal interface so the
  mesh is conforming — a long cell never touches several short neighbour cells, which
  would short the neighbour along the interface.
* Conductance between neighbouring cells: `G = shared_length / (d1 / (2 g1) + d2 / (2 g2))`
  with `g = 1 / Rs(width)` (two-point flux). Via arrays: `G_via = n / R_cut`, connected as
  two halves (`2 G_via` each) through an array node and distributed over the cells they
  overlap by area; an array whose other side is outside the selection (a device pin) keeps
  its full conductance to a dangling node that terminals can use.
* Terminals: a pin or box shorts the cells it overlaps; a point becomes a cross-section
  cut line through the wire (a node of an extractor's network is equipotential across its
  fragment); a `device` terminal is the set of selection cells and vias that touch the
  interior of an ideal device instance (where the extractor's instance pin attaches).
* Solve: the last terminal is the reference, unit currents are injected at the others and
  the SPD system is solved with SuperLU (scipy). Without scipy, nodes are taken out many at a time (star to mesh, those with
  the fewest neighbours first, `probecore/solver.py`), which array operations do well; the last few hundred are solved densely, the rest of
  a wide plate by conjugate gradients. The port matrix gives every pairwise R.
* Outputs: `R`, power shares per layer and per via layer (they sum to R), effective
  squares per layer, the heaviest shapes and via arrays (bottlenecks), and per-shape
  potential (V per A injected = Ω to the reference) and current density
  (`J = sqrt(P / (Rs t^2 A))`, A/µm² per A).
* **One number per net** (table, *Quick*). An extracted net has a resistance between every two of its pins; the table gives the way that counts most. It starts at
  the net's label or pin in the top cell; without one at the sources and drains of the cell with the widest transistors on the net, all together, which is the driver;
  without transistors at one end of the most resistive pair of ends. It goes to every other *end*: a gate, the sources and drains of one cell, a resistor where its body
  begins, the contacts of a device that is left to its model. `rMaxOhm` is the highest of these resistances and `rMedianOhm` the one in the middle. Of more than 24 ends those that lie farthest apart are
  taken, and the note says of how many. A net without a number has the reason: metal without a second end, ends on pieces that nothing joins, more rectangles than
  `rMaxRects`, a mesh of more than 120 000 cells where scipy is not installed, or one that does not fit into the memory the process may use. Against extracted netlists with resistances (seven designs, highest value of each net, the ground nets of two of them left out) the median error is 2–8 %, 87–100 % of the nets are within ±15 %.
  A separate comparison of two of them, supplies and ground included, has 7.6 % and 8.5 %, with 81 % and 72 % of the nets within ±15 % (*Known deviations*).
  These resistances go through contacts and poly up to the device. `rPinToPinOhm`, between two labels of a net, is mostly metal: on one net it was 7 Ω where
  `rMaxOhm` was 126 Ω. The two cannot be compared.
* Optional `R_ac(f)`: per cell, the cross-section is reduced to a skin shell
  `A_eff = w t − (w − 2δ)(t − 2δ)`, `δ = sqrt(ρ / (π f µ0))`. Proximity effect, current
  crowding at bends and substrate loss are ignored — it is a first-order indication only.

## 4. Capacitance model

A capacitance is a list of *records*, each between two pieces of metal (or one and the substrate) and stored once: a net's
capacitance is the sum of the records with one end on it, a coupling the sum of those between two nets. Records are made
from faces, edges and contacts (`rcprobe/outlines.py`), each from what is near it, so any part can be evaluated alone.

* **Faces.** The bottom of every conductor is tiled (12 µm coarse, 6 µm fine). For each tile the conductors below are painted
  over each other, nearest last; every patch is a parallel-plate capacitor to the conductor that is visible there, with the series
  permittivity `Σ dz / Σ (dz_i / eps_i)`; uncovered patches end on the substrate.
* **Edges.** An outline is sampled along its length (steps of the gap to the nearest other layer, at low-discrepancy places so that
  they do not beat with regular wiring underneath; on a long piece with the same neighbour the steps grow, unless many nets lie
  along it). At each sample the cross-section perpendicular to the edge is read from
  the layout: own width, the neighbour on the layer (spacing, width), and which conductor is visible below and above at every
  distance in front of and behind the edge, as exact intervals. Two steps turn it into capacitances:
  1. *Edge tables.* `Fb`, `Fa` (fringe to a plane below / above beyond the parallel plate) and `K` (to the neighbour) per unit length
     for an edge of this layer, given what is below and above it: a plane at the height of another layer, nothing, or a mirror
     (more metal of the same net straight above or below). They are solved on demand by a 2-D finite-volume solver
     (`rcprobe/edgefield.py`, two grids and extrapolation) in the **layered dielectric of the loaded technology**, over spacing (0.2–25.6 thicknesses), own width
     and neighbour width, and kept in the cache directory. Nothing is precomputed or shipped.
  2. *Composition.* What is below an edge usually is not one plane. The fringe divides between the pieces that are visible: each gets
     the difference of a decreasing function of distance between its two ends, in units of its own gap, with allowance for its side
     wall, for nearer conductors in front of deeper ones and for neighbours on the edge's own layer. The surroundings above count
     for the fringe below (and the other way round) with weights that depend on how far they reach over the edge. Field that a
     conductor in front of the edge would have had to the one below it is taken off where the edge now stands in between.
  Edges of the same net above each other form one wall: its field leaves the side in quarter circles, squeezed by a lid
  if there is one, and is not counted once per layer.
* **Drawn and actual width.** With `widthBiasUm` in the technology (actual minus drawn width over width and spacing) edges stand where
  they are on silicon; areas and spacings follow.
* **Constants.** The composition has about 30 dimensionless constants (top of `outlines.py`). They were fitted to 2-D field solutions of
  two conductors on different layers over a plane, in dimensionless distances; none depends on a process, a layer or a design. The search
  distances (`smax`, `reach`) were chosen as a compromise between completeness and run time.
* **Devices** (instances of ideal devices, see [API.md](API.md)). What is inside a device is part of its model and never part of a
  measured conductor, but it is metal: it shields, and wiring of other nets next to it has a capacitance to it. By default that
  goes to ground (`deviceCoupling: "ground"`, listed as `substrate`), which is what a sign-off extractor does with an ideal cell; with
  `"nets"` it goes to the net the metal belongs to and counts for both. A wire drawn over a terminal of the device on the same layer
  is the terminal there and starts where it leaves it. The net's own devices are no load on it. The sides of a device's metal count like
  any other edge towards wires above and below it (that field is in no device model), with what follows its neighbour within a gap's
  distance taken as one plate with it: fingers seen from a wire a few pitches away are a plane.
* **Transistors drawn in the open** (no device instance). Overlap and fringe between a gate and its own source and drain belong to the
  transistor model; so do junctions, the channel, and everything between two diffusions. Contacts are not in that model: each contact on
  diffusion has a capacitance to the gate beside it (side wall and top of the gate to a wall as high as the contact).
  `contactCoupling: "none"` leaves it out, as extraction decks without contact capacitance do.
* **Not modelled:** side walls of vias between metals, the ends of lines and corners in three dimensions, conformal dielectrics (planar
  slabs instead), metal thickness as a function of density, field penetration into silicon (the substrate is an ideal
  ground plane at its top surface).

### One net at once

`POST /quick` evaluates the same records for one net only (`rcprobe/estimate.py`): the samples of its own edges and those of other edges that
look at its metal, instead of all edges from end to end. Up to 20 000 samples - nearly every net - that is the same sum. A larger net is
estimated: about 6000 samples and 3000 tiles are taken, each with a probability proportional to its length (area) - more for the net's own
edges, less for places far from the net - and weighted by the inverse, so that the expected value is the full one. Which ones, is a function of
their coordinates; an edit elsewhere on the net changes nothing. On the private designs of §5 the estimates were off by about 1 % (median) and
6 % (worst) in total C and named the same strongest neighbours; couplings of less than 1 % of a supply net's total come in a different
order now and then. A small edit of such a net itself can be lost in this noise: ask for `tier: "full"` to see it.

### A layer stack that is new

Edge tables that nobody has asked for before are solved in the background and kept on disk, so this happens once per technology. Until
then a general table stands in (`rcprobe/data/edge-table.txt`, made by `tools/make_edge_table.py`): a conductor in one dielectric, all lengths in
units of its thickness, with gaps from 1/8 to 64 thicknesses below and above. It is no process data. Its values are multiplied by a mean
permittivity of what the field goes through - for the fringes a product of powers of the means across and along the layers, with
exponents fitted to random stacks; for the coupling of neighbours the mean along the layers from 0.3 spacings below the conductor to
0.3 above it. On the stacks of six technologies `Fb + Fa + K` was within 6 % of the solution for nine out of ten patterns; the total C of a
net was off by about 1 %.

### Checks against field solutions

`tests/test_cross_sections.py` compares eleven cross-sections in a made-up stack of three metals and three dielectrics with 2-D field
solutions; the stack took no part in fitting the constants. Totals are within 6 %:

| cross-section | rules used up to 1.3 | now |
|---|---|---|
| a line; over a plane; between planes | +3 %, −7 %, −1 % | −1 %, −3 %, +1 % |
| a strip beside and below the line | −7 % | +1 % |
| a plane that starts beside / ends under the line | −11 %, +5 % | −4 %, −6 % |
| a narrow strip under the edge of a wide wire (part to the strip) | +11 % (+58 %) | 0 % (−1 %) |
| one net stacked on three layers; two such stacks | −54 %, −36 % | −2 %, −2 % |
| the upper part of a stack over a plane | −48 % | −4 % |

Wires next to the metal inside a device (`test_wires_near_the_metal_of_a_device`, same stack, total C):

| cross-section | without the sides of its metal | now |
|---|---|---|
| a wide wire over the fingers of a device; a narrow one | −28 %, −11 % | +1 %, +3 % |
| a wide wire under the fingers | −24 % | −1 % |
| a wire over the rim of a device; beside a strip in it | −17 %, −11 % | −10 %, −3 % |

`rcprobe/field2d.py` is an independent solver (one dielectric, needs scipy) for the closed forms it reproduces:
* single line over a plane, Sakurai & Tamaru (IEEE TED 30(2), 1983):
  `C/eps = 1.15 (w/h) + 2.80 (t/h)^0.222`, within 4 % over w/h 0.5–4, t/h 0.25–1;
* coupling of two lines over a plane, Chern et al. (IEEE EDL 13(1), 1992):
  `Cc/eps = 1.144 (t/s)(h/(h+2.059 s))^0.0944 + 0.7428 (w/(w+1.592 s))^1.144 + 1.158 (w/(w+1.874 s))^0.1612 (h/(h+0.9801 s))^1.179`,
  within 3 % at w = t = h = s and s = h/2.

### Fill

A fill tool puts thousands of equal pieces of metal between the wires. A piece without a name that no cut lands on is a net of its own
only as long as it is one of few: from 50 of the same size on the same layer on (`probecore/fill.py`) all of them together are one net,
*floating metal*. Diffusion beside a contacted gate, and pieces inside devices, are not fill.

* What the wires have to fill counts in full, as to any other neighbour: it is a part of a net's total and of its coupling (`cFloatingFF`).
  As before, this takes the pieces for held at a potential. They are not, so a total is on the high side where fill is dense, and what one net
  has to another *through* a piece of fill does not appear.
* What the pieces have among themselves and to the substrate belongs to no net and is not worked out: fill is looked at from the wires, like
  metal inside devices. On two 180 nm oscillators with 51 000 and 56 000 pieces, the totals of 21 nets are within 3.4 % of a run that treats every
  piece as a net (20 of them within 3 %), in a tenth of the time and a fifth of the memory or less.
* `floatingMetal: "separate"` makes every piece a net again.

## 5. Accuracy statement

* Analytic checks (`tests/`): straight line exact (< 0.1 %); L corner 0.56 squares within
  0.25 sq (coarse) / 0.12 sq (fine); via arrays exact; parallel-plate area term exact; cross-sections as in §4.
* Against a sign-off extractor (private data; total capacitance per net, ground net compared as the sum over all other nets, insides of
  ideal devices left out on both sides, nets over 0.1 fF):

  | designs | nets | median error, share within ±15 %: up to 1.3 | now |
  |---|---|---|---|
  | wiring of two RF layouts, devices removed (65 nm) | 86 | 11 % / 16 %, 81 % / 49 % | 2 % / 3 %, 100 % / 98 % |
  | the same layouts with their devices, and a third (65 nm) | 114 | 4–6 %, 74–88 % | 3–8 %, 94–100 % |
  | two converters with 1000 capacitor units each (65 nm) | 2199 | 56 % / 104 %, 3 % | 9 % / 5 %, 100 % / 98 % |
  | two converter cores of standard-cell size, **not looked at before the rules were final** (65 nm; the sampling of long edges changed since, the numbers did not) | 1874 | 9 %, 81 % / 73 % | 5 % / 3 %, 100 % |
  | three small modules of a few transistors (180 nm) | 16 | 8–17 %, 33–83 % | 5–20 %, 0–100 % |

  One of the two converters has another 1020 nodes that are not in the table: diffusion without a contact, 0.006–0.017 fF each, off by about
  half of that. With them its median error is 12 % and 53 % of the nets are within ±15 %.

  Resistance from ports to device pins with tables of width, resistivity and thickness and with the resistances of contacts the extractor has
  (610 pairs of points, ten designs): median error 0.2–2 % on the designs with drawn transistors (86–100 % within ±15 %), 5–7 % on those with
  ready-made devices (88–94 %). Without the tables 3–17 % on the former. On two oscillator cores that were looked at later 8 % and 10 % (79–80 %): gates come out 12 % low,
  connections below 1 Ω up to 45 % low.
* **The part to ground is less certain than the total.** The numbers above are totals. How a total divides into ground and coupling is mostly a matter of
  convention: an extractor counts as ground much of what a wire has to diffusion, to poly and to the insides of devices; here that goes to the net the
  metal belongs to (*Known deviations*). Over the same designs, nets whose part to ground is above 0.1 fF in the reference:

  | designs | nets | part to ground: median error, share within ±15 % | the shift, relative to the net's total |
  |---|---|---|---|
  | wiring of two RF layouts, devices removed | 86 | 4 %, 96–97 % | 2 % |
  | the same layouts with their devices, and a third | 111 | 5–8 %, 82–100 % | 3–5 % |
  | two converter cores of drawn transistors | 1415 | 17–20 %, 28–39 % | 2–3 % |
  | two converters with 1000 capacitor units each | 410 | 9 % / 21 %, 76 % / 24 % | 14 % / 2 % |
  | small modules of finger capacitors; of a few transistors | 128; 14 | 58–60 %, 1–4 %; 14–34 %, 0–50 % | 9–18 % |

  So use the total and the order of the neighbours; take a ground or coupling number by itself for no better than ±20–30 % in a layout with transistors.
* Treat a single small net (below 1 fF) as a ±20 % estimate. Rankings and breakdowns are more reliable than single numbers.

### Known deviations from a sign-off extractor

More than 10 % on some nets of the private designs, each looked into. *Convention*: the extractor counts something else, shown by a field
solution or by the same wires without their devices; the number here is kept.

| Where | Difference | Why |
|---|---|---|
| Wide wires of a net over its own interdigitated capacitor (supplies over decoupling, output pads over a capacitor bank) | −5 … −30 % | *Convention.* The extractor takes all fingers for ground, also the half that belongs to the wire's own net. For a 3.5 µm strap over such fingers it has 0.32 fF/µm; the field solution gives 0.34 with every finger grounded and 0.20 with the real potentials; here 0.18. The same wires without the devices agree within 3 % |
| Ground net of layouts with drawn transistors | −13 … −16 % | *Convention.* What wiring has to a diffusion under it goes to ground there, here to the net of that source or drain. Counted that way the difference is −6 … −8 % |
| Pads of thick top metal with wiring of lower layers beside them | +15 … +23 % | *Convention.* The extractor has next to no coupling to wires that the pad does not cover. A field solution of such a pad gives the couplings within 15 % of the ones here |
| Short pads of thick metal: the nodes of a cross-coupled pair (nets of 3–6 fF) | +15 … +31 %; with `signoff` +9 … +21 % | *Convention and error, not told apart to the end.* Most of the excess is coupling to other such pads 3–4 µm away (0.34 fF here, 0.09 fF there) and to wires of lower layers beside them, which the extractor has next to none of. But a pad that is no longer than its distance to the next one also has about 20 % less than its cross-section says, and there is no correction for that here |
| Connections to the units of a switched capacitor bank (nets of 1–5 fF) | large units −11 … −25 %; with `signoff` −6 … −13 % | The larger part is the first row: the wire runs over the fingers of its own capacitor. What `signoff` leaves is not explained. **On small units `signoff` can be the worse one**: it drops the couplings beyond 4 µm, and one net of 2.3 fF went from −5 % to −23 % |
| A net that joins a thousand capacitor units by straps of a third of a micron | +41 % | *Convention.* The extracted netlist has no node, and so no capacitance, on the straps between two units; the rest of the net agrees within 7 % |
| Small modules, 180 nm deck | +11 … +26 % (−16 % on input nets of 0.25 fF) | *Convention.* That deck has almost no coupling between layers that do not overlap, and a wire's total drops by a third at the point where the overlap ends; the field solution goes down steadily, as the values here do |
| Wide metal over dense parallel lines several pitches below | up to +30 % in cross-sections (75 % for the thickest metal) | An error of the rules here: the lines take too much of each other's field to the plate. Taking the row for one plate in every case makes other designs worse; it shows in none of the nets compared |
| Resistance of long minimum-width lines without the tables of §3 | up to +60 % | Missing data, not a rule. With the tables the long lines looked at (alone and in rows, more than a hundred squares) are within 2 % |
| Plates several microns wide, resistances below 1 Ω | −15 … −50 % | Not looked into |
| Supply and ground nets, end to end | from tens of percent to more than twice the extracted value, depending on which ends are taken | On two oscillator cores, from the port to the farthest device end against the highest resistance in the extracted netlist: ground +26 % and +66 %, one supply −46 %. An earlier comparison of the same two, with ends chosen in another way, had ground at 2.3 times (41 against 17.5 Ω) and that supply within 1 %. Their ground net consists of several pieces that only their name joins, which makes the choice of ends matter; not looked into further. Compare versions of a layout with each other, not these values with an extraction |
| Nodes of a cross-coupled pair and of small capacitor units, end to end | −24 … −43 % on one of the two cores | From the port to the farthest device end, as above. Not looked into |

`tools/benchmark.py designs.json` compares any set of designs with their extracted netlists (DSPF) net by net, with the
mechanism, layer pairs and partners of every difference; `docs/PEX_MODEL.md` explains the conventions.

### Counted as a sign-off extractor counts

The default, `convention: "physical"`, is the field of the metal as it is. With `convention: "signoff"` (`--convention signoff`, *What counts* in the viewer) two things are counted
as rule-based extractors were seen to count them, so that a difference to their netlist is a difference of the layout and not of the book-keeping:

* **fingers of a capacitor are ground, also for the wires of their own net**: the area between a wire and the fingers below or above it counts as ground, and its
  field ends on them as on another net's. A finger is metal inside a device that runs, for 80 % of its length, beside metal of another net within twice its width;
* **on the same layer nothing is coupled farther than 4 µm**: what such a pair has in a field solution is left out.

| Against a sign-off extractor (65 nm, nets over 0.1 fF) | median error, share within ±15 %, largest: physical | signoff |
|---|---|---|
| two oscillator cores, not looked at when the other rules were made | 7.9 %, 77 %, 31 %; 5.6 %, 87 %, 21 % | 7.9 %, 93 %, 21 %; 6.5 %, 93 %, 23 % |
| three layouts with ready-made devices | 7.8 %, 100 %, 13 %; 3.0 %, 96 %, 30 %; 5.3 %, 94 %, 23 % | 5.5 %, 100 %, 15 %; 2.6 %, 98 %, 18 %; 4.2 %, 100 %, 15 % |
| wiring of two of them, devices removed | 2.3 %, 100 %, 10 %; 3.4 %, 98 %, 16 % | 3.0 %, 100 %, 13 %; 2.4 %, 100 %, 10 % |
| converters, standard-cell layouts, 180 nm modules | | the same |

The convention moves the median of many nets, not every one of them: in the first two, the connections to small units of a capacitor bank got worse with it (see above). To judge a
change of a layout, use the same convention before and after; which one matters little.

Not in it, because it made other designs worse: wiring over a diffusion counted as ground. What stays with thick pads beside lower layers, straps between capacitor
units and the 180 nm deck is in the table above.

## 6. References

* T. Sakurai, K. Tamaru, "Simple formulas for two- and three-dimensional capacitances",
  IEEE Trans. Electron Devices, 30(2), 1983.
* J.-H. Chern, J. Huang, L. Arledge, P.-C. Li, P. Yang, "Multilevel metal capacitance models
  for CAD design synthesis systems", IEEE Electron Device Letters 13(1), 1992.
* Vendor documentation of rule-based RC extraction (calibration tables, xcell handling,
  ground net conventions) describes the general flow summarised in §1; no vendor data
  is used or redistributed here.

## 7. Parasitics table (batch path)

The table evaluates every face, edge and contact of the layout once, in one background job, and adds the records up for every
connected piece. A net's row is the sum over its pieces; contributions between pieces of one net (virtual connect) do not exist. The
per-net estimate uses the same records and evaluates only those near the net, so table values equal `capacitance(net)` to rounding
(tested to 1e-9 relative).

**Values of a pair of nets.** A capacitance between two nets is one number, the same from either side. `fFAtoB` / `fFBtoA` (table) and
`aToB` / `bToA` (neighbours) are kept for programs written against them: they are equal, and `null` for the side that has no outline of its
own (the substrate, a net that consists of device interiors only). `C total = ground + substrate + coupling = Σ over all neighbours
= Σ mechanisms`.

**Memory.** A process keeps the records of a layout as long as they fit into 3 GB, or half of the machine's memory if that is less
(`RCPROBE_MEMORY_MB` sets another limit). When they do not, the table goes on with their sums only: its numbers are the same, the reply says so (`memory`),
and a question about one net is worked out for that net alone. When even the sums do not fit, the job ends with `RCP-E3001` and what to do about it.

**Time and memory of a large layout.** Both tables with resistances, `rcprobe table --kind both`, of a converter with about 200 000 shapes and 2238 nets: about 73 s and 2.3 GB at the
peak, one run by itself on a computer with 16 cores. Several at once slow each other down, and their memory adds up: with three side by side the same run took 167 s and
2.8–2.9 GB for this one alone.

**After an edit.** `Session.reindex` gives a session for the edited layout. Records whose surroundings are the same - the boxes of all
conductors that touch the window of their edge or tile, and which of those are one net - are taken over; only the others are
made again. The result is the one of a new evaluation, also for a supply net with most of the layout's metal.

`minSpacingUm` is the smallest
3-D gap between the two nets' rectangles (x/y extents and layer heights).
