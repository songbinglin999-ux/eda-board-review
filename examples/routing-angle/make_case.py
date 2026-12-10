"""Copy the public orientation board and move one bottom-layer CLK joint for a routing-style exercise."""
import argparse
import json
from pathlib import Path
import shutil


SOURCE = Path(__file__).resolve().parents[1] / 'orientation/correct'
INCOMING = 'f7cab219d801ccb6'
OUTGOING = '4f5f1b9a3108090d'


def make_case(case, dest):
    pcb = Path('pcb/PCB1.epcb2')
    lines = (SOURCE / pcb).read_text(encoding='utf-8').splitlines(keepends=True)
    records = {}
    for i, line in enumerate(lines):
        header, _, payload = line.partition('||')
        meta = json.loads(header)
        if meta.get('type') == 'LINE' and meta.get('id') in (INCOMING, OUTGOING):
            body = json.loads(payload.rstrip().removesuffix('|'))
            records[meta['id']] = (i, header, body)
    left, right = records[INCOMING][2], records[OUTGOING][2]
    if (any(p['netName'] != 'CLK' or p['layerId'] != 2 for p in (left, right))
            or (left['endX'], left['endY']) != (right['startX'], right['startY'])
            or right['startX'] != right['endX']):
        raise ValueError('Expected two connected bottom CLK segments on the published board')
    if case != 'nominal':
        # Keep the via and pad endpoints fixed. Move only the shared bend in Y.
        y = left['startY'] if case == 'right-angle' else (left['startY'] + left['endY']) / 2
        left['endY'] = right['startY'] = y
        for i, header, body in records.values():
            lines[i] = header + '||' + json.dumps(body, ensure_ascii=False, separators=(',', ':')) + '|\n'
    shutil.copytree(SOURCE, dest)
    if case != 'nominal':
        (dest / pcb).write_text(''.join(lines), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=['nominal', 'oblique', 'right-angle'])
    parser.add_argument('dest', type=Path, help='new directory outside the source board')
    args = parser.parse_args()
    if args.dest.resolve().is_relative_to(SOURCE):
        parser.error('Choose a destination outside the source board')
    make_case(args.case, args.dest)
