"""Resistance between terminals of one conductor: port solve on the sheet network of ``probecore.rnet``,
with the breakdown per layer / via array, bottlenecks and per-shape maps.
"""
from __future__ import division

import time

import numpy as np

from probecore import progress
from probecore.errors import ProbeError
from probecore.rnet import (ACCURACY, RNetwork, _attribute, _cell_shapes, _terminal_breaks, _terminal_nodes,
                            resolve_terminal)
from probecore.solver import pair_resistance, solve_ports


def resistance(ix, target, terminals, accuracy='coarse', freq_hz=None, top_n=8, cancelled=None,
               want_maps=True):
    t0 = time.time()
    progress.stage('mesh')
    target = np.asarray(target, dtype=np.int64)
    spec = ACCURACY.get(accuracy, ACCURACY['coarse'])
    if len(terminals) < 2:
        raise ProbeError('RCP-E2004', 'need at least two terminals')
    terms = [resolve_terminal(ix, target, t) for t in terminals]
    boxes = []
    for term, tspec in zip(terms, terminals):
        boxes.extend(_terminal_breaks(ix, target, term, spec))
    net = RNetwork(ix, target, accuracy=accuracy, terminals_boxes=boxes, cancelled=cancelled,
                   report=lambda part: progress.count(part, 1.0))
    ports = []
    for term in terms:
        nodes = _terminal_nodes(net, term)
        if not len(nodes):
            raise ProbeError('RCP-E2002', 'terminal %s does not touch the selected conductor' % term['label'])
        ports.append(nodes)
    # distinct-port check
    for a in range(len(ports)):
        for b in range(a + 1, len(ports)):
            if np.intersect1d(ports[a], ports[b]).size:
                raise ProbeError('RCP-E2004', 'terminals %s and %s overlap' % (terms[a]['label'], terms[b]['label']))
    t1 = time.time()
    progress.stage('solve', '%s unknowns' % format(net.n_nodes, ','))
    try:
        sol = solve_ports(net.n_nodes, net.ei, net.ej, net.eg, ports, cancelled=cancelled,
                          report=lambda part: progress.count(part, 1.0))
    except ProbeError as error:
        comps = np.unique(ix.comp[target])
        if error.code == 'RCP-E2003' and len(comps) > 1:
            raise ProbeError('RCP-E2005', 'terminals lie on different physical pieces of this net (%d pieces, '
                               'joined only by name / virtual connect); resistance needs a geometric path'
                               % len(comps), pieces=int(len(comps)))
        raise
    t2 = time.time()
    rmat = pair_resistance(sol['Z'])
    pot = sol['potentials'][:, 0]
    r_total = float(rmat[0, -1])
    p, cur, cell_p, by_layer, by_group = _attribute(net, pot, ix)
    ptot = float(p.sum()) or 1.0
    result = {
        'kind': 'resistance', 'unit': 'ohm',
        'terminals': [{'label': t['label'], 'kind': t['kind'], 'nodes': int(len(n))} for t, n in zip(terms, ports)],
        'R': r_total,
        'matrix': rmat.tolist() if len(terms) > 2 else None,
        'byLayer': sorted([{'layer': k, 'ohm': v * r_total / ptot, 'share': v / ptot}
                           for k, v in by_layer.items()], key=lambda r: -r['share']),
    }
    via_rows = {}
    for gi, s in by_group.items():
        grp = net.groups[gi]
        name = ix.layers[grp['layer']].name
        row = via_rows.setdefault(name, {'layer': name, 'ohm': 0.0, 'share': 0.0, 'groups': 0, 'cuts': 0})
        row['ohm'] += s * r_total / ptot
        row['share'] += s / ptot
        row['groups'] += 1
        row['cuts'] += grp['n']
    result['byVia'] = sorted(via_rows.values(), key=lambda r: -r['share'])
    # squares: power on a layer divided by its sheet resistance
    sq = {}
    for lid in net.cond_layers:
        m = net.clayer == lid
        rs_cells = 1.0 / net.cg[m]
        sq[ix.layers[lid].name] = float((cell_p[:net.n_cells][m] / rs_cells).sum() * r_total / ptot)
    result['squares'] = sq
    # bottlenecks: via groups and shapes by dissipated power
    shape_of_cell = _cell_shapes(net, ix)
    cp = cell_p[:net.n_cells]
    shp = shape_of_cell >= 0
    s_idx, s_inv = np.unique(shape_of_cell[shp], return_inverse=True)
    s_pow = np.bincount(s_inv, weights=cp[shp])
    hot = []
    for k in np.argsort(-s_pow)[:top_n]:
        si = int(s_idx[k])
        bb = ix.layout.shape_bbox[si]
        hot.append({'type': 'shape', 'shape': si, 'layer': ix.tech.canonical(ix.layout.shape_layer[si]),
                    'ohm': float(s_pow[k] * r_total / ptot), 'share': float(s_pow[k] / ptot),
                    'bbox': [float(v) for v in bb]})
    for gi in sorted(by_group, key=lambda g: -by_group[g])[:top_n]:
        grp = net.groups[gi]
        hot.append({'type': 'via', 'layer': ix.layers[grp['layer']].name, 'cuts': grp['n'],
                    'ohm': by_group[gi] * r_total / ptot, 'share': by_group[gi] / ptot,
                    'bbox': grp['bbox'], 'shapes': sorted(set(int(ix.r_shape[r]) for r in grp['rects']))[:64],
                    'groupOhm': grp['rCut'] / max(grp['n'], 1)})
    hot.sort(key=lambda h: -h['share'])
    result['bottlenecks'] = hot[:top_n]
    if want_maps:
        # per-shape potential (area-weighted mean) and current density (max over cells)
        area = (net.cx1 - net.cx0) * (net.cy1 - net.cy0)
        rs_cell = 1.0 / net.cg
        tcell = np.array([ix.layers[l].thickness for l in net.clayer]) if net.n_cells else np.zeros(0)
        with np.errstate(invalid='ignore', divide='ignore'):
            jcell = np.sqrt(np.maximum(cp, 0) / (rs_cell * tcell * tcell * area))
        vcell = pot[:net.n_cells]
        sw = np.bincount(s_inv, weights=area[shp])
        vmean = np.bincount(s_inv, weights=(np.nan_to_num(vcell) * area)[shp]) / np.maximum(sw, 1e-30)
        jmax = np.zeros(len(s_idx))
        np.maximum.at(jmax, s_inv, np.nan_to_num(jcell[shp]))
        # via shapes: potential = mean of group node, J = I_group / (n * cut area)
        v_idx, v_val, v_j = [], [], []
        for gi, grp in enumerate(net.groups):
            node = net.group_node[gi]
            if node < 0:
                continue
            igroup = np.abs(cur[net.ekind == -1 - gi]).sum() / 2.0
            cb = grp['cutBoxes']
            carea = float(((cb[:, 2] - cb[:, 0]) * (cb[:, 3] - cb[:, 1])).sum()) or 1.0
            for r in grp['rects']:
                v_idx.append(int(ix.r_shape[r])); v_val.append(float(pot[node])); v_j.append(igroup / carea)
        # conductor shapes that own no mesh cell (fully overlapped by another shape of the
        # union) take the values of the cells under their centre: one entry per shape
        have = set(int(v) for v in s_idx) | set(v_idx)
        for r in target:
            si = int(ix.r_shape[r])
            lid = int(ix.r_layer[r])
            if si in have or not ix.layers[lid].is_conductor:
                continue
            x0, y0, x1, y1 = ix.R[r]
            cells = net.cells_in_box(lid, [0.5 * (x0 + x1), 0.5 * (y0 + y1)] * 2)
            if not len(cells):
                continue
            have.add(si)
            v_idx.append(si)
            v_val.append(float(np.nanmean(vcell[cells])))
            v_j.append(float(np.nanmax(np.nan_to_num(jcell[cells]))))
        result['maps'] = {
            'unitCurrentA': 1.0,
            'shapeIndices': [int(v) for v in s_idx] + v_idx,
            'potentialOhm': [float(v) for v in vmean] + v_val,
            'currentDensityAPerUm2': [float(v) for v in jmax] + v_j,
            'note': 'potential = volts per ampere injected at the first terminal (reference = last); '
                    'current density = A/um^2 per 1 A (equivalently mA/um^2 per mA)',
        }
    if freq_hz:
        ac = resistance_ac(ix, target, terms, ports_boxes=boxes, accuracy=accuracy, freq_hz=freq_hz,
                           cancelled=cancelled)
        result['acFrequencyHz'] = float(freq_hz)
        result['R_ac'] = ac
        result['acNote'] = ('skin-depth area correction per conductor cross-section; ignores proximity '
                            'effect, substrate loss and current crowding at bends')
    result['mesh'] = {'cells': int(net.n_cells), 'nodes': int(net.n_nodes), 'edges': int(len(net.ei)),
                      'viaGroups': len(net.groups), 'unknowns': sol['unknowns'], 'solver': sol['backend'],
                      'accuracy': net.accuracy}
    result['timing'] = {'meshSeconds': round(t1 - t0, 4), 'solveSeconds': round(t2 - t1, 4),
                        'totalSeconds': round(time.time() - t0, 4)}
    return result


def resistance_ac(ix, target, terms, ports_boxes, accuracy, freq_hz, cancelled=None):
    net = RNetwork(ix, target, accuracy=accuracy, terminals_boxes=ports_boxes, freq_hz=freq_hz)
    ports = [_terminal_nodes(net, t) for t in terms]
    sol = solve_ports(net.n_nodes, net.ei, net.ej, net.eg, ports, cancelled=cancelled)
    return float(pair_resistance(sol['Z'])[0, -1])
