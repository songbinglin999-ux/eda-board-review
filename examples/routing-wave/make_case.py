"""Build routing-wave controls in a new copy of the public Pins board."""
import argparse
import json
from pathlib import Path
import shutil
import uuid


SOURCE = Path(__file__).resolve().parents[1] / 'pins/correct'
PCB = Path('pcb/PCB1.epcb2')
IDS = {'SDA': '09c12fded0a82417', 'SCL': 'dfb7587900543630', 'GND': 'fd3d238e71c7b91e'}
# Coordinates in mm relative to the first pad. Each trace runs 20 mm between headers.
WAVE = [(0, 0), (2, 0), (3, 1), (4, 1), (5, 0), (7, 0), (8, 1), (9, 1),
        (10, 0), (12, 0), (13, 1), (14, 1), (15, 0), (20, 0)]
BYPASS = [(0, 0), (6.5, 0), (7.5, 1), (12.5, 1), (13.5, 0), (20, 0)]
OBSTACLE = [(0, 0), (6.85, 0), (9.3, 2.45), (10.7, 2.45), (13.15, 0), (20, 0)]
OPPOSING = [(0, 0), (6, 0), (7.9, -1.9), (12.1, -1.9), (14, 0), (20, 0)]
CASES = {'straight': {}, 'repeated': {'SDA': WAVE}, 'blocked-straight': {'SCL': OBSTACLE},
         'opposing-track': {'SCL': OBSTACLE, 'GND': OPPOSING},
         'single-bypass': {'SCL': OBSTACLE, 'SDA': BYPASS}}


def make_case(case, dest):
    if dest.resolve().is_relative_to(SOURCE):
        raise ValueError('Choose a destination outside the source board')
    lines = (SOURCE / PCB).read_text(encoding='utf-8').splitlines(keepends=True)
    headers = [json.loads(line.partition('||')[0]) for line in lines]
    ticket = max(h['ticket'] for h in headers)
    for net, points in CASES[case].items():
        index, = [i for i, h in enumerate(headers) if h.get('id') == IDS[net] and h['type'] == 'LINE']
        header = headers[index]
        body = json.loads(lines[index].partition('||')[2].rstrip().removesuffix('|'))
        if body['netName'] != net or body['startY'] != body['endY'] or body['layerId'] != 1:
            raise ValueError('Expected a horizontal top-layer trace on ' + net)
        scale = (body['endX'] - body['startX']) / 20
        vertices = [(body['startX'] + x * scale, body['startY'] + y * scale) for x, y in points]
        pieces = []
        for i, ((x1, y1), (x2, y2)) in enumerate(zip(vertices, vertices[1:])):
            h = header
            if i:
                ticket += 1
                primitive = uuid.uuid5(uuid.NAMESPACE_URL, f'eda-board-review/routing-wave/{net}/{i}').hex[:16]
                h = dict(header, id=primitive, ticket=ticket)
            segment = dict(body, startX=x1, startY=y1, endX=x2, endY=y2)
            pieces.append(json.dumps(h, separators=(',', ':')) + '||'
                          + json.dumps(segment, separators=(',', ':')) + '|\n')
        lines[index] = ''.join(pieces)
    shutil.copytree(SOURCE, dest)
    if CASES[case]:
        (dest / PCB).write_text(''.join(lines), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=CASES)
    parser.add_argument('dest', type=Path, help='new output directory')
    args = parser.parse_args()
    make_case(args.case, args.dest)
