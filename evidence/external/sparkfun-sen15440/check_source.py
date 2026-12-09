"""Supplementary checks on the unmodified, hash-pinned SEN-15440 source files."""
import argparse
from collections import Counter
from itertools import combinations
import json
import math
from pathlib import Path

from read_qwiic import read_source


def assignments(sch, board):
    parts = {part.get('name'): part for part in sch.findall('parts/part')}
    schematic, pcb = {}, {}
    for net in sch.findall('sheets/sheet/nets/net'):
        for ref in net.findall('segment/pinref'):
            name = ref.attrib['part']
            part = parts[name]
            path = (f"libraries/library[@name='{part.attrib['library']}']/devicesets/"
                    f"deviceset[@name='{part.attrib['deviceset']}']/devices/device[@name='{part.attrib['device']}']")
            device = sch.find(path)
            if device is None:
                raise ValueError(f'Missing device for {name}')
            if not device.get('package'):  # Includes schematic-only supply symbols.
                continue
            mapping = device.find(f"connects/connect[@gate='{ref.attrib['gate']}'][@pin='{ref.attrib['pin']}']")
            if mapping is None:
                raise ValueError(f'Unmapped pin on {name}')
            for pad in mapping.attrib['pad'].split():
                key = (name, pad)
                if schematic.setdefault(key, net.attrib['name']) != net.attrib['name']:
                    raise ValueError(f'Ambiguous schematic assignment {key}')
    for net in board.findall('signals/signal'):
        for ref in net.findall('contactref'):
            key = (ref.attrib['element'], ref.attrib['pad'])
            if key in pcb:
                raise ValueError(f'Duplicate board assignment {key}')
            pcb[key] = net.attrib['name']
    return {'schematic_pads': len(schematic), 'pcb_pads': len(pcb),
            'pcb_parts_with_assigned_pads': len({part for part, pad in pcb}),
            'differences': [{'part': part, 'pad': pad, 'schematic': schematic.get((part, pad)),
                             'pcb': pcb.get((part, pad))} for part, pad in sorted(pcb.keys() | schematic.keys())
                            if pcb.get((part, pad)) != schematic.get((part, pad))]}


def point_distance(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)
    t = max(0, min(1, t))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def side(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def centerline_distance(a, b, c, d):
    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0
    return min(point_distance(a, c, d), point_distance(b, c, d),
               point_distance(c, a, b), point_distance(d, a, b))


def jumper_evidence(sch, board):
    nets = {(ref.attrib['element'], ref.attrib['pad']): net.attrib['name']
            for net in board.findall('signals/signal') for ref in net.findall('contactref')}
    jumpers = {}
    for name in ('JP2', 'JP3', 'JP4'):
        element = board.find(f"elements/element[@name='{name}']")
        package = board.find(f"libraries/library[@name='{element.attrib['library']}']/packages/"
                             f"package[@name='{element.attrib['package']}']")
        pads = package.findall("smd[@layer='1']")
        links = []
        # These pinned footprints use horizontal copper bars through pad centres.
        # Test their physical overlap in local coordinates, before placement or mirroring.
        for bar in (item for item in package if item.get('layer') == '1' and item.tag != 'smd'):
            if bar.tag not in ('wire', 'rectangle'):
                raise ValueError('Unexpected jumper copper geometry')
            left, right = sorted(float(bar.attrib[k]) for k in ('x1', 'x2'))
            bottom, top = sorted(float(bar.attrib[k]) for k in ('y1', 'y2'))
            if bottom > 0 or top < 0 or (bar.tag == 'wire' and top != bottom):
                raise ValueError('Expected a copper bridge along the pad centreline')
            touched = []
            for pad in pads:
                x, half = float(pad.attrib['x']), float(pad.attrib['dx']) / 2
                if float(pad.attrib['y']) != 0 or pad.get('rot'):
                    raise ValueError('Unexpected jumper pad geometry')
                if x - half < right and x + half > left:
                    touched.append(pad.attrib['name'])
            links.append(sorted(touched))
        jumpers[name] = {'copper_links_between_pads': sorted(links),
                         'nets_by_pad': {p.attrib['name']: nets[name, p.attrib['name']] for p in pads}}
    resistors = {}
    for name in ('R1', 'R2', 'R3', 'R4'):
        part = sch.find(f"parts/part[@name='{name}']")
        resistors[name] = {'value': part.attrib['value'], 'nets': [nets[name, '1'], nets[name, '2']]}
    return {'jumpers': jumpers, 'resistors': resistors}


def copper(board):
    rules = {p.get('name'): p.attrib['value'] for p in board.findall('designrules/param')}
    def limit(key):
        value = rules[key]
        if not value.endswith('mil'):
            raise ValueError(f'Unexpected unit for {key}')
        return round(float(value[:-3]) * 0.0254, 8)

    tracks, drills = [], []
    for signal in board.findall('signals/signal'):
        for w in signal.findall('wire'):
            if set(w.attrib) != {'layer', 'width', 'x1', 'x2', 'y1', 'y2'} or w.get('layer') not in ('1', '16'):
                raise ValueError('Expected straight routed copper only on this pinned board')
            a = float(w.attrib['x1']), float(w.attrib['y1'])
            b = float(w.attrib['x2']), float(w.attrib['y2'])
            if a == b:
                raise ValueError('Unsupported zero-length copper segment')
            tracks.append((signal.attrib['name'], w.attrib['layer'], float(w.attrib['width']), a, b))
        drills.extend(float(v.attrib['drill']) for v in signal.findall('via'))
    wire_gap_rule = limit('mdWireWire')
    minimum, examined, below = None, 0, 0
    for x, y in combinations(tracks, 2):
        if x[0] == y[0] or x[1] != y[1]:
            continue
        gap = centerline_distance(x[3], x[4], y[3], y[4]) - (x[2] + y[2]) / 2
        examined += 1
        below += gap < wire_gap_rule - 1e-8
        if minimum is None or gap < minimum[0]:
            minimum = (gap, x[1], x[0], y[0])
    return {'design_rule_name': board.find('designrules').attrib['name'],
            'track_count': len(tracks), 'widths_mm': dict(sorted(Counter(x[2] for x in tracks).items())),
            'width_rule_mm': limit('msWidth'), 'width_below_rule': sum(x[2] < limit('msWidth') for x in tracks),
            'via_count': len(drills), 'drills_mm': dict(sorted(Counter(drills).items())),
            'drill_rule_mm': limit('msDrill'), 'drills_below_rule': sum(x < limit('msDrill') for x in drills),
            'different_net_same_layer_pairs': examined, 'wire_gap_rule_mm': wire_gap_rule,
            'pairs_below_rule': below, 'min_gap_mm': round(minimum[0], 7),
            'min_gap_eagle_layer': minimum[1], 'min_gap_nets': list(minimum[2:])}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hardware', type=Path)
    args = parser.parse_args()
    schematic = read_source(args.hardware, 'sch').find('drawing/schematic')
    board = read_source(args.hardware, 'brd').find('drawing/board')
    print(json.dumps({'assigned_pad_consistency': assignments(schematic, board),
                      'default_configuration': jumper_evidence(schematic, board),
                      'routed_trace_and_via_geometry': copper(board)}, indent=2, sort_keys=True))
