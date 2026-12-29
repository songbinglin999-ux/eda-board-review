"""Read only the two pinned EAGLE XML boards. Cross-check KiCad geometry against source endpoints."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'skills/eda-board-review/scripts'))
from kicad_snapshot import snapshot
from routing_angles import routing_angles

BOARDS = {'AS7265x': '08b96da5ebba86b7d7b9e13f9c6245c4cae8eade8cd75c088da51feb1036f48d',
          'MLX90640': '4b976022692036450684f649e44c8e5252cd0850292490a188aa1573ec4d0f06'}


def check(label, source):
    if hashlib.sha256(source.read_bytes()).hexdigest() != BOARDS[label]:
        raise ValueError('上游板卡摘要不符')
    board = snapshot(source)
    raw = ET.parse(source).find('./drawing/board')
    geometry = board['geometry']
    traces = geometry['net_lines']
    layers = board['native_rules']['copper_layer_ids']
    remaining = traces.copy()
    expected, short = set(), set()
    wires = raw.findall('signals/signal/wire')
    for wire in wires:
        if wire.get('curve') or wire.get('layer') not in ('1', '16'):
            raise ValueError('不支持该走线类型')
        a, b = [(float(wire.attrib['x' + i]), float(wire.attrib['y' + i])) for i in ('1', '2')]
        layer = layers[0 if wire.get('layer') == '1' else -1]
        matches = [s for s in remaining if s['layer_id'] == layer and
                   any(max(math.dist(u, s['start_mm']), math.dist(v, s['end_mm'])) < 1.5e-6
                       for u, v in ((a, b), (b, a)))]
        if len(matches) != 1:
            raise ValueError('原始端点与导入图元未唯一匹配')
        line = matches[0]
        remaining.remove(line)
        if math.dist(a, b) < .5:
            short.add(line['id'])
        heading = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if abs(math.remainder(heading, 45)) > 1:
            expected.add(line['id'])
    if remaining or short != {t['id'] for t in traces if math.dist(t['start_mm'], t['end_mm']) < .5}:
        raise ValueError('短段或走线覆盖不一致')
    result = routing_angles(geometry, {s['net'] for s in traces}, layers)['nets']
    segments = [row for group in result.values() for row in group['segments']]
    if expected != {s['id'] for s in segments if s['status'] == 'fail'}:
        raise ValueError('方向超出筛查范围的图元与源文件不一致')
    return dict(board=label, sha256=BOARDS[label], components=len(board['components']),
                vias=geometry['vias'], matched_segments=len(wires), nets=len(result), short=len(short),
                direction=Counter(s['status'] for s in segments),
                turns=Counter(c['status'] for group in result.values() for c in group['corners']))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('spectral', type=Path)
    p.add_argument('infrared', type=Path)
    a = p.parse_args()
    print(json.dumps([check('AS7265x', a.spectral), check('MLX90640', a.infrared)], indent=2))
