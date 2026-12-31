"""Minimal DSPF reader for comparisons (nets, R/C elements, node locations).

Reads the subset written by common extractors: ``*|NET name C``, ``*|S``,
``*|I``, ``*|P`` records and R/C element lines. Units: farad in the header
line, element values with optional f/p/n suffix (C) and plain ohms (R).
"""
from __future__ import division

import collections
import re

import numpy as np

_SUFFIX = {'f': 1e-15, 'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3, 'k': 1e3, 'a': 1e-18}


def _value(text):
    text = text.strip().lower()
    m = re.match(r'^([-+0-9.eE]+)([a-z]*)', text)
    if not m:
        raise ValueError(text)
    v = float(m.group(1))
    suf = m.group(2)
    if suf.startswith('meg'):
        return v * 1e6
    if suf:
        v *= _SUFFIX.get(suf[0], 1.0)
    return v


class Dspf(object):
    def __init__(self, path, ground='VSS'):
        self.ground = ground
        self.nets = collections.OrderedDict()   # name -> dict
        self.node_net = {}                        # node -> net
        self.node_xy = {}
        self.inst_pins = collections.defaultdict(list)  # net -> [(node, x, y)]
        self.ports = {}                           # net -> (x, y)
        self.R = []
        self.C = []
        cur = None
        with open(path, errors='replace') as handle:
            lines = self._logical(handle)
            for line in lines:
                if line.startswith('*|NET'):
                    parts = line.split()
                    cur = parts[1]
                    self.nets[cur] = {'C_total_fF': float(parts[2]) * 1e15 if len(parts) > 2 else None}
                    self.node_net[cur] = cur
                    continue
                if line.startswith('*|S') and cur:
                    m = re.match(r'\*\|S \(([^ )]+)(?: ([-0-9.eE+]+) ([-0-9.eE+]+))?\)', line)
                    if m:
                        node = m.group(1)
                        self.node_net[node] = cur
                        if m.group(2) is not None:
                            self.node_xy[node] = (float(m.group(2)), float(m.group(3)))
                    continue
                if line.startswith('*|I') and cur:
                    m = re.match(r'\*\|I \(([^ ]+) [^ ]+ [^ ]+ [^ ]+ [^ ]+ ([-0-9.eE+]+) ([-0-9.eE+]+)\)', line)
                    if m:
                        node = m.group(1)
                        self.node_net[node] = cur
                        self.node_xy[node] = (float(m.group(2)), float(m.group(3)))
                        self.inst_pins[cur].append((node, float(m.group(2)), float(m.group(3))))
                    continue
                if line.startswith('*|P') and cur:
                    m = re.match(r'\*\|P \(([^ ]+) [^ ]+ [^ ]+ ([-0-9.eE+]+) ([-0-9.eE+]+)\)', line)
                    if m:
                        self.ports[cur] = (float(m.group(2)), float(m.group(3)))
                        self.node_xy[m.group(1)] = self.ports[cur]
                        self.node_net[m.group(1)] = cur
                    continue
                if line.startswith('*') or not line.strip():
                    continue
                low = line[0].lower()
                if low in ('r', 'c'):
                    parts = line.split()
                    if len(parts) < 4:
                        continue
                    try:
                        val = _value(parts[3])
                    except ValueError:
                        continue
                    (self.R if low == 'r' else self.C).append((parts[1], parts[2], val))

    @staticmethod
    def _logical(handle):
        buf = None
        for raw in handle:
            line = raw.rstrip('\n')
            if line.startswith('+'):
                if buf is not None:
                    buf += ' ' + line[1:]
                continue
            if buf is not None:
                yield buf
            buf = line
        if buf is not None:
            yield buf

    def net_of(self, node):
        if node in self.node_net:
            return self.node_net[node]
        if ':' in node:
            return node.split(':', 1)[0]
        return node

    def nodes_of(self):
        """{net: [nodes]} of every net, in file order."""
        out = collections.OrderedDict((n, []) for n in self.nets)
        for node, net in self.node_net.items():
            if net in out:
                out[net].append(node)
        return out

    def cap_summary(self):
        """Per net: total C and C to each other net (fF)."""
        tot = collections.defaultdict(float)
        pair = collections.defaultdict(lambda: collections.defaultdict(float))
        for a, b, v in self.C:
            na, nb = self.net_of(a), self.net_of(b)
            v *= 1e15
            if na == nb:
                continue
            tot[na] += v
            tot[nb] += v
            pair[na][nb] += v
            pair[nb][na] += v
        return tot, pair

    def resistance(self, net, node_a, node_b):
        """Two-point resistance between nodes of one net through its R elements."""
        if not hasattr(self, '_r_of'):
            self._r_of = collections.defaultdict(list)
            for a, b, v in self.R:
                for n in set((self.net_of(a), self.net_of(b))):
                    self._r_of[n].append((a, b, v))
        idx = {}
        rows = []
        for a, b, v in self._r_of[net]:
            for n in (a, b):
                if n not in idx:
                    idx[n] = len(idx)
            rows.append((idx[a], idx[b], v))
        if node_a not in idx or node_b not in idx:
            return None
        n = len(idx)
        i = np.array([r[0] for r in rows]); j = np.array([r[1] for r in rows])
        g = 1.0 / np.maximum(np.array([r[2] for r in rows]), 1e-6)
        from rcprobe.solver import solve_ports
        sol = solve_ports(n, i, j, g, [np.array([idx[node_a]]), np.array([idx[node_b]])])
        return float(sol['Z'][0, 0])
