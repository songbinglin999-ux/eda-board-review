"""Compare selected exposed pads, their footprint drills and nearby vias."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys

from inventory import pad_holes
from review import InputError, load, mapping, number


def inspect(snapshot, target, radius):
    ref, _, pin = target.rpartition('.')
    if not ref or not pin:
        raise InputError('散热盘请写成位号.针号')
    part = mapping(snapshot['components'].get(ref, {}), ref)
    pads = [p for p in part.get('pads') or [] if p['pin'] == pin]
    lands = [p for p in pads if p.get('through_hole') is False]
    if len(lands) != 1:
        return {'issues': ['无法唯一定位指定贴片散热盘']}
    pad = lands[0]
    geo = mapping(snapshot.get('geometry', {}), 'geometry')
    screen = pad_holes({ref: dict(part, pads=pads)}, geo)
    if screen['unverified']:
        return {'issues': ['孔或焊盘几何资料不足'], 'unverified': screen['unverified']}
    net = (part.get('pins') or {}).get(pin)
    land = {k: pad.get(k) for k in ('x_mm', 'y_mm', 'shape', 'size_mm', 'native_pad')}
    land.update(net=net, side=part.get('side'), rotation_deg=part.get('rotation_deg'))
    issues = []
    if not isinstance(net, str) or not net.strip() or land['side'] not in ('top', 'bottom') or land['rotation_deg'] is None:
        issues.append('缺少焊盘网络、器件面别或旋转角')
    else:
        number(land['rotation_deg'], 'rotation_deg')
    projections = {}
    for hit in screen['candidates']:
        drill = hit['drill']
        index = drill['via_index'] if drill['kind'] == 'via' else drill['pad_index']
        projections[drill['kind'], index] = hit['projection']
    holes = []
    for kind, objects in (('via', geo.get('via_sizes') or []), ('through_pad', pads)):
        for index, obj in enumerate(objects):
            if kind == 'through_pad' and obj is pad:
                continue
            x, y = obj['x_mm'], obj['y_mm']
            state = projections.get((kind, index), 'outside')
            if (kind == 'via' and state == 'outside'
                    and math.hypot(x - pad['x_mm'], y - pad['y_mm']) > radius):
                continue
            holes.append(dict(kind=kind, x_mm=x, y_mm=y, drill_mm=obj['drill_mm'], projection=state,
                              net=obj.get('net') if kind == 'via' else net, type=obj.get('type'),
                              diameter_mm=obj.get('diameter_mm')))
    if not holes or any(not isinstance(h['net'], str) or not h['net'].strip() for h in holes):
        issues.append('未找到孔或缺少孔网络，核对选区与钻孔文件')
    if any(h['kind'] == 'via' and (h['type'] is None or h['diameter_mm'] is None
            or number(h['diameter_mm'], 'diameter_mm') <= h['drill_mm']) for h in holes):
        issues.append('缺少可信的过孔类型或铜环外径')
    if any(h['projection'] == 'possible' for h in holes):
        issues.append('存在可能重叠，需查实际铜面与钻孔')
    return dict(land=land, holes=holes, counts=dict(Counter(h['projection'] for h in holes)), issues=issues)


def review(before, after, targets, radius):
    if not targets or len(set(targets)) != len(targets) or number(radius, 'radius_mm') <= 0:
        raise InputError('须指定不重复的热盘及正数半径')
    for snap in (before, after):
        if type(snap.get('schema')) is not int or snap['schema'] != 1:
            raise InputError('需要 schema 1 快照')
        mapping(snap.get('components'), 'components')
    checks = {}
    for target in targets:
        a, b = (inspect(s, target, radius) for s in (before, after))
        issues = a['issues'] + b['issues']
        check = dict(before=a, after=b)
        if 'holes' in a and 'holes' in b:
            # Exclude generated IDs. Keep the multiplicity of identical physical holes.
            old, new = (Counter(tuple(h.items()) for h in row['holes']) for row in (a, b))
            check['removed'] = [dict(h) for h in (old - new).elements()]
            check['added'] = [dict(h) for h in (new - old).elements()]
            if a['land'] != b['land']:
                issues.append('散热盘几何、安装方向或网络变化')
            if old != new:
                issues.append('孔位、孔型、孔径、网络或与散热盘的相对位置变化')
        check['issues'] = list(dict.fromkeys(issues))
        check['status'] = 'needs_review' if issues else 'pass'
        checks[target] = check
    old_capture, new_capture = (mapping(s.get('capture', {}), 'capture') for s in (before, after))
    issues = []
    if old_capture.get('id') and old_capture['id'] == new_capture.get('id'):
        issues.append('重复使用同一次提取记录')
    if before.get('coordinate_system') != after.get('coordinate_system'):
        issues.append('两版坐标系不可比')
    pending = issues or any(c['issues'] for c in checks.values())
    return dict(schema=1, status='needs_review' if pending else 'pass', radius_mm=radius, checks=checks,
                issues=issues, baseline_sha256=old_capture.get('design_sha256'), design_sha256=new_capture.get('design_sha256'),
                scope='仅比较指定焊盘与钻孔投影，不能证明热性能或焊接质量。',
                verify=['散热路径、回流铜连续性与孔跨层', '阻焊及钢网开窗、填孔工艺、首件空洞与浮高',
                        '同负载及环境下的实测温升和电气表现'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--pad', action='append', required=True, metavar='REF.PIN')
    parser.add_argument('--radius-mm', type=float, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.snapshot.samefile(args.baseline):
            raise InputError('需要独立的修前、修后快照')
        result = review(load(args.baseline), load(args.snapshot), args.pad, args.radius_mm)
        payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(payload + '\n')
    except (ValueError, OSError, TypeError, AttributeError, KeyError, OverflowError, RecursionError) as error:
        print(f'散热盘复核错误：{error}', file=sys.stderr)
        return 2
    for pad, row in result['checks'].items():
        print(pad, row['status'], row['before'].get('counts'), '→', row['after'].get('counts'), *row['issues'])
    print(result['status'], *result['issues'])
    return 0 if result['status'] == 'pass' else 3


if __name__ == '__main__':
    sys.exit(main())
