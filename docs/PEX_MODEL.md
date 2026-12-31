# From the parasitics table to an extracted netlist

What a result of RCprobe has to carry so that it can take the place of a sign-off extractor's netlist in a post-layout simulation, what of it
exists, and where the two count differently. The export described here is **experimental**.

## Data model

One extraction is a layout (content digest), a technology (stack, edited values) and the session options; the objects are:

| Object | Fields | Where |
|---|---|---|
| **Record** | two ends (layer, conductor, x, y; or the substrate), capacitance, mechanism, gap | `cap.model(ix).records()`: every coupling with its place, the source of all sums |
| **Net, lumped** | C to ground (ground nets + substrate + devices), C to every other net, R between chosen terminals | table, `/c`, `/neighbours`, `/r` |
| **Net, distributed** | terminals (top-level pins, device contacts), resistances between them, capacitances on them | `rcprobe/netlist.py` |
| **Terminal** | pin: name, place; device: instance path, net, place | labels and pins of the layout; instances marked as devices |

**Reduction.** A net's resistor mesh (METHOD §3) is reduced to its terminals exactly (port conductances). A record is shared among the terminals of
its net in proportion to the voltage each of them has at the record's place. Total capacitance, DC resistance and the first moment of every
transfer (Elmore delay) are those of the mesh; the error is of second order in ωRC of the net between two terminals. A coupling
is a matrix over the terminals of both nets. Entries below 0.1 aF are left out and their sum is given to the rest.

**Export.** `rcprobe netlist LAYOUT --tech T -o out.dspf`, or `s.rc.netlist(nets=None, ground=None)`: DSPF 1.5 with `*|NET`, `*|P`, `*|I`, `*|S`, and
the R and C elements inside a `.SUBCKT`, so a SPICE reader takes it as it is. The ground net is ideal and has no network of its own.

## What a simulation of the whole circuit still needs

1. **Device pins.** A layout knows which instance touches a net, not on which pin. The export names terminals `instance:net`. A back-annotation
   needs `instance:pin`: from the schematic (instance and net give the pin, except when one net is on two pins) or from pin shapes
   inside the device cell. The names of the schematic's instances come from the comparison with it (LVS); the layout alone has
   occurrence paths.
2. **Transistors drawn in the open** have no instance: device recognition stays with the LVS tool. Their contacts can serve as
   terminals, placed by the recognised device's coordinates.
3. **Ground.** Supply networks matter in noise simulation: a network for the ground net, with the substrate as a separate node, instead of one node.
4. **Size.** Up to 60 device terminals per net are kept; of more, every n-th stands for its neighbours. A pi-model per branch
   (a tree or mesh of a few internal nodes) grows with the net instead of with the square of its terminals.

## Conventions next to a sign-off extractor

Measured on purpose-made structures and whole designs (METHOD §5):

| Subject | Sign-off extractor | RCprobe | To compare |
|---|---|---|---|
| Ground net | one node: what all other nets have to ground wiring and substrate | `cTotalFF` is what its own metal has to everything | `cGroundNodeFF` in the table |
| Inside of an ideal device | shields; wiring next to it sees ground; own terminals are no load; wire drawn over a terminal belongs to the device | the same (`deviceCoupling: "ground"`) | `"nets"` gives the coupling to the nets inside |
| Wide metal over a device with interdigitated metal | every finger is ground, also those of the wire's own net: up to twice the field solution | the field solution within 15 % | `convention: "signoff"` counts them as ground |
| Wiring over a diffusion | goes to ground | goes to the net of the source or drain | – |
| Gate to its own source / drain | overlap and fringe left to the transistor model; contacts beside the gate counted where the deck describes them | the same | `contactCoupling: "none"` for decks without them |
| Diffusion to bulk and to other diffusions | device model | the same | – |
| Coupling between layers without overlap | some older decks leave it out | counted (field solution) | – |
| Line width, resistivity | actual width and resistivity from tables over width and spacing | the same with `widthBiasUm` and `rhoVsWidthSpacing` (imported from plain-text rules) | – |
| Metal thickness against density | in recent decks | in resistances with `thicknessVsWidthSpacing` (imported); capacitances have the nominal thickness | a few percent |
| Small couplings | may be lumped to ground below a threshold | kept; hidden in the table below 0.01 fF and 1 % | filter `minFF`, `minShare` |
| Same name on separate pieces | one net (virtual connect) | the same (`virtualConnect`) | – |
