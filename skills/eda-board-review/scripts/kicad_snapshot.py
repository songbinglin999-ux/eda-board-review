"""Read PCB geometry using KiCad 10's Python, without saving or assuming a schematic or DRC."""
import argparse
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from inventory import pad_holes


def read_pins(xml):
    pins = {}
    for net in ET.fromstring(xml).findall('./nets/net'):
        for node in net.findall('node'):
            ref, pin = node.attrib['ref'], node.attrib['pin']
            ports = pins.setdefault(ref, {})
            if pin in ports and ports[pin] != net.attrib['name']:
                raise ValueError(f'{ref}.{pin} 原理图针号对应多个网络')
            ports[pin] = net.attrib['name']
    if not pins:
        raise ValueError('原理图 XML 未读到针脚')
    return pins


def xy(point):
    return [point.x / 1e6, -point.y / 1e6]


def snapshot(path):
    import pcbnew as pcb
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if path.suffix == '.brd':
        board = pcb.PCB_IO_MGR.Load(pcb.PCB_IO_MGR.EAGLE, str(path))
    elif path.suffix == '.kicad_pcb':
        board = pcb.LoadBoard(str(path))
    else:
        raise ValueError('仅支持 KiCad PCB 或 EAGLE XML .brd')
    layers = list(board.GetEnabledLayers().CuStack())
    parts, marks, lines, vias, joints, pours = {}, [], [], [], [], []
    lands, drills = {}, {}
    shapes = {pcb.PAD_SHAPE_CIRCLE: 'circle', pcb.PAD_SHAPE_RECT: 'rect',
              pcb.PAD_SHAPE_OVAL: 'oval', pcb.PAD_SHAPE_ROUNDRECT: 'roundrect'}
    for part in board.GetFootprints():
        ref, pins, pads, holes = part.GetReference(), {}, [], []
        if not ref or ref in parts:
            raise ValueError('空或重复位号，无法定位器件')
        for pad in part.Pads():
            pin, net = pad.GetNumber(), pad.GetNetname()
            pos = xy(pad.GetPosition())
            hole = pad.GetDrillSize()
            plated = pad.GetAttribute() == pcb.PAD_ATTRIB_PTH
            # Preserve slotted shell tabs and unnumbered locating holes separately.
            if hole.x > 0 and hole.y > 0:
                holes.append(dict(pin=pin, plated=plated, position_mm=pos,
                                  size_mm=[hole.x / 1e6, hole.y / 1e6],
                                  angle_deg=pad.GetOrientationDegrees() % 180 if hole.x != hole.y else 0))
            if net:
                for layer in layers:
                    if pad.IsOnLayer(layer):
                        joints.append(dict(kind='pad', net=net, layer_id=layer, position_mm=pos))
            if not pin:
                continue
            if pin in pins and pins[pin] != net:
                raise ValueError(f'{ref}.{pin} 存在多个网络')
            pins[pin] = net
            size = pad.GetSize()
            shape = shapes.get(pad.GetShape())
            if shape == 'rect' and size.x == size.y:
                shape = 'square'
            lands[ref, len(pads)] = pad
            pads.append(dict(pin=pin, x_mm=pos[0], y_mm=pos[1], shape=shape,
                             size_mm=[size.x / 1e6, size.y / 1e6],
                             through_hole=True if plated else False if pad.GetAttribute() == pcb.PAD_ATTRIB_SMD else None,
                             drill_mm=hole.x / 1e6 if plated and hole.x == hole.y else None))
        x, y = xy(part.GetPosition())
        parts[ref] = dict(x_mm=x, y_mm=y, side='bottom' if part.IsFlipped() else 'top',
                          rotation_deg=part.GetOrientationDegrees() % 360, pins=pins, pads=pads,
                          footprint=part.GetFPIDAsString(), holes=holes)
        marks.extend(list(part.GetFields()) + list(part.GraphicalItems()))
    silk = []
    for mark in marks + list(board.GetDrawings()):
        if (mark.GetClass() not in ('PCB_FIELD', 'PCB_TEXT') or not mark.IsVisible()
                or mark.GetLayer() not in (pcb.F_SilkS, pcb.B_SilkS)):
            continue
        x, y = xy(mark.GetPosition())
        silk.append(dict(text=mark.GetText(), x_mm=x, y_mm=y,
                         side='top' if mark.GetLayer() == pcb.F_SilkS else 'bottom'))
    for track in board.GetTracks():
        net, kind = track.GetNetname(), track.GetClass()
        if not net:
            continue
        uid = track.m_Uuid.AsString()
        if kind == 'PCB_TRACK':
            lines.append(dict(id=uid, net=net, layer_id=track.GetLayer(), width_mm=track.GetWidth() / 1e6,
                              start_mm=xy(track.GetStart()), end_mm=xy(track.GetEnd())))
        elif kind == 'PCB_VIA':
            x, y = xy(track.GetPosition())
            drills[uid] = track
            vias.append(dict(id=uid, net=net, x_mm=x, y_mm=y, drill_mm=track.GetDrillValue() / 1e6,
                             diameter_mm=track.GetWidth(track.TopLayer()) / 1e6))
            joints.append(dict(kind='via', net=net, layer_id=None, position_mm=[x, y]))
        elif kind == 'PCB_ARC':
            for pt in (track.GetStart(), track.GetEnd()):
                joints.append(dict(kind='arc', net=net, layer_id=track.GetLayer(), position_mm=xy(pt)))
        else:
            raise ValueError(f'未知走线类型 {kind}')
    for zone in board.Zones():
        if not zone.GetIsRuleArea():
            for layer in zone.GetLayerSet().CuStack():
                pours.append(dict(net=zone.GetNetname(), layer_id=layer))
    # Refine broad-phase via candidates on the actual pad outline. This is a 2D
    # projection only. It does not establish solder-mask clearance or DFM.
    projections = []
    for item in pad_holes(parts, dict(vias=len(vias), via_sizes=vias))['candidates']:
        dim = item['drill']
        if dim['kind'] != 'via':
            continue
        pad = lands[item['ref'], item['pad_index']]
        layer = pcb.F_Cu if item['side'] == 'top' else pcb.B_Cu
        if not pad.IsOnLayer(layer):
            continue
        copper = pad.GetEffectiveShape(layer)
        hole = drills[dim['id']].GetEffectiveHoleShape()
        projections.append(dict(ref=item['ref'], pad_index=item['pad_index'], via_id=dim['id'],
                                intersects=bool(copper.Collide(hole, 0))))
    if not parts or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise ValueError('未读到器件或源文件已改变')
    return dict(schema=1, source='pcbnew', capture=dict(design_sha256=sha),
                coordinate_system='mm, +Y up; KiCad copper layer IDs; PCB only, no DRC or schematic',
                components=parts, silkscreen=silk, native_rules=dict(copper_layer_ids=layers),
                drc=dict(sch_count=None, pcb_count=None),
                geometry=dict(net_lines=lines, via_sizes=vias, vias=len(vias), route_junction_exclusions=joints,
                              coordinate_error_mm=1e-6 if path.suffix == '.brd' else 0,
                              copper_drill_projections=projections, pours=pours,
                              filled_copper_primitive_count=None, ratlines=None))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pcb', type=Path)
    parser.add_argument('--netlist', type=Path, help='同版本 kicad-cli sch export netlist --format kicadxml')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.pcb.resolve().parent):
        parser.error('输出必须在源板目录外')
    data = snapshot(args.pcb.resolve())
    if args.netlist:
        xml = args.netlist.read_bytes()
        data['schematic_pins'] = read_pins(xml)
        data['capture']['netlist_sha256'] = hashlib.sha256(xml).hexdigest()
        data['coordinate_system'] = data['coordinate_system'].replace('PCB only, no DRC or schematic', 'separate netlist, no DRC')
    with args.output.open('x', encoding='utf-8') as out:
        json.dump(data, out, ensure_ascii=False, allow_nan=False)
    print(len(data['components']), '个器件', len(data['geometry']['net_lines']), '条具名直线')
