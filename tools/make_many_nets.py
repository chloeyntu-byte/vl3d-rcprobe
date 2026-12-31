#!/usr/bin/env python3
"""Synthetic layout with many nets (bus of M1/M2 lines with via ladders), for table scale tests.

    make_many_nets.py OUT.json [--nets 2000] [--length 40]
Each net: an M1 line, a parallel M2 line above it, two vias joining them, a pin label. Every 16th net is a
ground net (VSSn), every 16th + 1 a supply (VDDn). Geometry is fictional.
"""
import argparse
import json


def build(nets=2000, length=40.0, pitch=0.6, width=0.2):
    shapes, labels = [], []

    def box(layer, x0, y0, x1, y1, net):
        shapes.append({'layer': layer, 'type': 'box', 'purpose': 'drawing', 'net': '', 'hierPath': 'BUS/B%d' % (k // 64),
                       'points': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], 'bbox': {'min': [x0, y0], 'max': [x1, y1]}})
    for k in range(nets):
        col, row = divmod(k, 500)
        x = col * (length + 5.0)
        y = row * pitch
        name = 'VSS%d' % k if k % 16 == 0 else ('VDD%d' % k if k % 16 == 1 else 'N%d' % k)
        box('M1', x, y, x + length, y + width, name)
        box('M2', x + 1.0, y, x + length - 1.0, y + width, name)
        for vx in (x + 2.0, x + length - 2.2):
            box('V1', vx, y + 0.05, vx + 0.1, y + 0.15, name)
        labels.append({'text': name, 'layer': 'M1', 'x': x + 0.05, 'y': y + 0.1, 'hierPath': 'BUS'})
        labels.append({'text': name, 'layer': 'M1', 'x': x + length - 0.05, 'y': y + 0.1, 'hierPath': 'BUS'})
    return {'schemaVersion': 2, 'units': 'um', 'library': 'SYN', 'cell': 'BUS', 'view': 'layout',
            'description': 'Synthetic many-net bus (fictional geometry).', 'layers': [], 'shapes': shapes,
            'labels': labels, 'pins': [], 'instances': [], 'shapeCount': len(shapes)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--nets', type=int, default=2000)
    ap.add_argument('--length', type=float, default=40.0)
    a = ap.parse_args()
    with open(a.out, 'w') as handle:
        json.dump(build(a.nets, a.length), handle, separators=(',', ':'))


if __name__ == '__main__':
    main()
