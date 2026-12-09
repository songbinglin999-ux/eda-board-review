"""Cross-check the pinned SparkFun SEN-15440 EAGLE PCB in memory using KiCad's pcbnew."""
import argparse
from collections import defaultdict, deque
import hashlib
from itertools import combinations
import json
from pathlib import Path
import xml.etree.ElementTree as ET


BRD_SHA256 = '4b34fb80307cfd8d4008901a69409346b4d8c301a6afd522ce289ca682187e7c'
TRACED_NETS = {'3.3V': '2', 'SDI/SDA': '3', 'SCK/SCL': '4'}


def reachable_pads(board, net, start):
    # Positive paths only: touching trace endpoints, plated vias and endpoints
    # inside same-layer pad copper. This does not test connectivity through pours.
    neighbors = defaultdict(set)
    points = {}

    def endpoint(layer, point):
        key = (int(layer), point.x, point.y)
        points[key] = point
        return key

    def join(a, b):
        neighbors[a].add(b)
        neighbors[b].add(a)

    for track in board.GetTracks():
        if track.GetNetname() != net:
            continue
        if track.GetClass() == 'PCB_VIA':
            join(endpoint(track.TopLayer(), track.GetPosition()),
                 endpoint(track.BottomLayer(), track.GetPosition()))
        elif track.GetClass() == 'PCB_TRACK':
            join(endpoint(track.GetLayer(), track.GetStart()),
                 endpoint(track.GetLayer(), track.GetEnd()))
    for footprint in board.GetFootprints():
        for pad in footprint.Pads():
            if pad.GetNetname() != net:
                continue
            for key, point in points.items():
                if pad.IsOnLayer(key[0]) and pad.HitTest(point):
                    join(f'{footprint.GetReference()}.{pad.GetNumber()}', key)
    visited = {start}
    todo = deque([start])
    while todo:
        for node in neighbors[todo.popleft()] - visited:
            visited.add(node)
            todo.append(node)
    return sorted(node for node in visited if isinstance(node, str))


def routed_gap(board, pcb, target_mm):
    def xy(point):
        return [pcb.ToMM(point.x), -pcb.ToMM(point.y)]  # EAGLE source axes

    tracks = [t for t in board.GetTracks() if t.GetClass() == 'PCB_TRACK' and t.GetNetname()]
    tracks.sort(key=lambda t: (t.GetNetname(), t.GetLayer(), xy(t.GetStart()), xy(t.GetEnd())))
    segments = [(t, pcb.SEG(t.GetStart(), t.GetEnd())) for t in tracks]
    checked = below = 0
    minimum = None
    closest = None
    for (a, sa), (b, sb) in combinations(segments, 2):
        if a.GetLayer() != b.GetLayer() or a.GetNetname() == b.GetNetname():
            continue
        checked += 1
        # KiCad's SEG.Distance gives centreline distance in integer nanometres.
        gap = (sa.Distance(sb) - (a.GetWidth() + b.GetWidth()) / 2) / 1e6
        if gap < target_mm:
            below += 1
        if minimum is None or gap < minimum:
            minimum = gap
            closest = {'layer': board.GetLayerName(a.GetLayer()),
                       'nets': [a.GetNetname(), b.GetNetname()],
                       'widths_mm': [pcb.ToMM(a.GetWidth()), pcb.ToMM(b.GetWidth())],
                       'nearest_centerline_points_eagle_mm': [xy(sa.NearestPoint(sb)), xy(sb.NearestPoint(sa))]}
    return {'straight_traces': len(tracks), 'same_layer_different_net_pairs': checked,
            'rule_mm': target_mm, 'below_rule_pairs': below, 'minimum_mm': minimum, 'closest': closest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('brd', type=Path, help='unmodified upstream Hardware/Qwiic_Atmospheric_Sensor.brd')
    args = parser.parse_args()
    src = args.brd.resolve()
    if hashlib.sha256(src.read_bytes()).hexdigest() != BRD_SHA256:
        parser.error('unexpected SHA-256; supply the pinned upstream EAGLE board')
    import pcbnew as pcb
    board = pcb.PCB_IO_MGR.Load(pcb.PCB_IO_MGR.EAGLE, str(src))
    rule = ET.parse(src).find(".//board/designrules/param[@name='mdWireWire']").get('value')
    if rule != '7mil' or board.GetCopperLayerCount() != 2:
        parser.error('unexpected clearance rule or layer count')
    rule_mm = round(float(rule[:-3]) * 0.0254, 8)
    pin_nets = {f.GetReference(): {p.GetNumber(): p.GetNetname() for p in f.Pads()}
                for f in board.GetFootprints() if f.GetReference() in ('J1', 'J2', 'J3', 'J4', 'U1')}
    paths = {net: reachable_pads(board, net, 'J1.' + pin) for net, pin in TRACED_NETS.items()}
    print(json.dumps({'kicad': pcb.Version(), 'brd_sha256': BRD_SHA256, 'pad_nets': pin_nets,
                      'u1_pin6_vddio_net': pin_nets['U1']['6'],
                      'pads_reachable_from_J1': paths,
                      'straight_trace_gap': routed_gap(board, pcb, rule_mm)}, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
