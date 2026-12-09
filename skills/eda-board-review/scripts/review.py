"""Check confirmed interface requirements against a single-board EDA snapshot."""
import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote


class InputError(ValueError):
    """Malformed input cannot produce an engineering verdict."""


def mapping(value, path, keys=None):
    if not isinstance(value, dict):
        raise InputError(f"{path} 应为对象")
    if keys is not None and (extra := value.keys() - set(keys)):
        raise InputError(f"{path} 含未支持字段 {', '.join(sorted(extra))}")
    return value


def number(value, path):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise InputError(f"{path} 应为有限数值")
    return value


def name(value, path):
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{path} 应为非空字符串")
    return value


def side(value, path):
    if value not in ('top', 'bottom'):
        raise InputError(f"{path} 应为 top 或 bottom")


def pin_map(value, path):
    for pin, net in mapping(value, path).items():
        name(pin, path + ' 针号')
        if net is not None and not isinstance(net, str):
            raise InputError(f"{path}.{pin} 网络应为字符串或 null")


def validate(snapshot, constraints):
    for label, data in [('snapshot', snapshot), ('constraints', constraints)]:
        mapping(data, label)
        if type(data.get('schema')) is not int or data['schema'] != 1:
            raise InputError(f'{label}.schema 仅支持整数 1')
        mapping(data.get('components'), label + '.components')
    mapping(constraints, 'constraints', ('schema', 'components'))
    if not constraints['components']:
        raise InputError('constraints.components 至少需要一个位号')
    for ref, item in snapshot['components'].items():
        name(ref, 'snapshot 位号')
        mapping(item, ref)
        for key in ('x_mm', 'y_mm', 'rotation_deg'):
            if item.get(key) is not None:
                number(item[key], f'{ref}.{key}')
        if item.get('side') is not None:
            side(item['side'], ref + '.side')
        if item.get('pins') is not None:
            pin_map(item['pins'], ref + '.pins')
    if snapshot.get('schematic_pins') is not None:
        for ref, pins in mapping(snapshot['schematic_pins'], 'schematic_pins').items():
            name(ref, 'schematic_pins 位号')
            if pins is not None:
                pin_map(pins, 'schematic_pins.' + ref)
    if snapshot.get('silkscreen') is not None:
        if not isinstance(snapshot['silkscreen'], list):
            raise InputError('silkscreen 应为数组')
        for i, mark in enumerate(snapshot['silkscreen']):
            path = f'silkscreen[{i}]'
            mapping(mark, path)
            name(mark.get('text'), path + '.text')
            number(mark.get('x_mm'), path + '.x_mm')
            number(mark.get('y_mm'), path + '.y_mm')
            side(mark.get('side'), path + '.side')
    if snapshot.get('drc') is not None:
        drc = mapping(snapshot['drc'], 'drc')
        for key in ('pcb_count', 'sch_count'):
            count = drc.get(key)
            if count is not None and (type(count) is not int or count < 0):
                raise InputError(f'drc.{key} 应为非负整数或 null')
    for ref, rule in constraints['components'].items():
        name(ref, 'constraints 位号')
        mapping(rule, ref, ('pins', 'orientation', 'silkscreen'))
        if 'pins' in rule:
            pin_map(rule['pins'], ref + '.pins')
        if 'orientation' in rule:
            config = mapping(rule['orientation'], ref + '.orientation',
                             ('footprint_entry_deg', 'expected_entry_deg', 'expected_side', 'tolerance_deg'))
            for key in ('footprint_entry_deg', 'expected_entry_deg', 'tolerance_deg'):
                if config.get(key) is not None:
                    number(config[key], f'{ref}.orientation.{key}')
            if config.get('tolerance_deg') is not None and not 0 <= config['tolerance_deg'] < 180:
                raise InputError(f'{ref}.orientation.tolerance_deg 应在 [0,180) 范围内')
            if config.get('expected_side') is not None:
                side(config['expected_side'], ref + '.orientation.expected_side')
        if 'silkscreen' in rule:
            if not isinstance(rule['silkscreen'], list):
                raise InputError(ref + '.silkscreen 应为数组')
            for i, mark in enumerate(rule['silkscreen']):
                path = f'{ref}.silkscreen[{i}]'
                mapping(mark, path, ('text', 'side', 'offset_mm', 'radius_mm'))
                name(mark.get('text'), path + '.text')
                if mark.get('side') is not None:
                    side(mark['side'], path + '.side')
                if mark.get('radius_mm') is not None and number(mark['radius_mm'], path + '.radius_mm') <= 0:
                    raise InputError(path + '.radius_mm 必须大于零')
                offset = mark.get('offset_mm')
                if offset is not None:
                    if not isinstance(offset, list) or len(offset) != 2:
                        raise InputError(path + '.offset_mm 应为 [x,y]')
                    for coordinate in offset:
                        number(coordinate, path + '.offset_mm')
        if 'orientation' not in rule and not rule.get('pins') and not rule.get('silkscreen'):
            raise InputError(ref + ' 至少需要一条约束')


def direction(config, component):
    actual = {k: component.get(k) for k in ('side', 'rotation_deg')}
    needed = [k for k in ('footprint_entry_deg', 'expected_entry_deg', 'expected_side', 'tolerance_deg') if config.get(k) is None]
    needed.extend(k for k, v in actual.items() if v is None)
    if needed:
        return 'needs_review', actual, '方向判断缺少 ' + ', '.join(needed)
    # Looking down from the top, a backside footprint mirrors its local Y
    # coordinate across X before the native counterclockwise rotation.
    local_angle = config['footprint_entry_deg'] if actual['side'] == 'top' else -config['footprint_entry_deg']
    measured = (local_angle + actual['rotation_deg']) % 360
    delta = abs((measured - config['expected_entry_deg'] + 180) % 360 - 180)
    actual.update(entry_deg=round(measured, 6), error_deg=round(delta, 6))
    valid = delta <= config['tolerance_deg'] + 1e-9 and actual['side'] == config['expected_side']
    return 'pass' if valid else 'fail', actual, '板顶视逆时针；底面先沿局部 X 轴镜像，再旋转。方向从器件中心指向插入口。'


def review(snapshot, constraints):
    validate(snapshot, constraints)
    checks, regions = [], []

    def add(kind, ref, status, expected, actual, evidence, suffix=None, **details):
        identifier = '/'.join(quote(str(s), safe='') for s in (kind, ref, suffix) if s is not None)
        position = snapshot['components'].get(ref, {})
        row = dict(id=identifier, kind=kind, ref=ref, status=status, expected=expected, actual=actual, evidence=evidence)
        if position:
            row['position'] = {k: position.get(k) for k in ('x_mm', 'y_mm', 'side')}
        checks.append(dict(row, **details))
        return checks[-1]

    for key in ('pcb_count', 'sch_count'):
        count = (snapshot.get('drc') or {}).get(key)
        status = 'needs_review' if count is None else 'fail' if count else 'pass'
        add('drc', None, status, 0, count, f'快照原生 DRC 字段 {key}；数值为报告的违规条数。', key)
    for ref, rule in constraints['components'].items():
        if ref not in snapshot['components']:
            add('component', ref, 'fail', '位号存在', None, 'PCB 元件清单中无此位号。')
            continue
        component = snapshot['components'][ref]
        for pin, expected in rule.get('pins', {}).items():
            measured, missing, mismatches = {}, [], []
            for source, pins in [('schematic', (snapshot.get('schematic_pins') or {}).get(ref)), ('pcb', component.get('pins'))]:
                measured[source] = pins.get(pin) if pins is not None else None
                if pins is None or (pin in pins and pins[pin] is None):
                    missing.append(source)
                elif pin not in pins or (expected is not None and pins[pin] != expected):
                    mismatches.append(source)
            if expected is None:
                missing.append('约束表的期望网络')
            status = 'fail' if mismatches else 'needs_review' if missing else 'pass'
            evidence = f'根据接口表逐针比较 {ref}.{pin} 与原理图、PCB。'
            if mismatches:
                evidence += ' 不符或无该针号：' + ', '.join(mismatches) + '。'
            if missing:
                evidence += ' 缺少数据：' + ', '.join(missing) + '。'
            add('pin', ref, status, expected, measured, evidence, pin, pin=pin)
        if 'orientation' in rule:
            status, actual, evidence = direction(rule['orientation'], component)
            add('orientation', ref, status, rule['orientation'], actual, evidence)
        for i, mark in enumerate(rule.get('silkscreen', [])):
            row = add('silkscreen', ref, 'needs_review', mark, None, '缺少坐标、装配面、查询半径或丝印图层数据。', i)
            offset = mark.get('offset_mm')
            if (offset is None or mark.get('side') is None or mark.get('radius_mm') is None
                    or component.get('x_mm') is None or component.get('y_mm') is None):
                continue
            center = (component['x_mm'] + offset[0], component['y_mm'] + offset[1])
            row['actual'] = {'anchor_mm': list(center), 'marks': []}
            if snapshot.get('silkscreen') is not None:
                regions.append((row, center, mark))

    # Competing expectations can have overlapping windows, especially on
    # twin connectors. One printed mark can satisfy only its nearest anchor.
    grouped = {}
    for row, center, mark in regions:
        grouped.setdefault((mark['side'], mark['text']), []).append((row, center, mark['radius_mm']))
    ties = set()
    comparisons = 0
    for printed in snapshot.get('silkscreen') or []:
        candidates = []
        windows = grouped.get((printed['side'], printed['text']), [])
        comparisons += len(windows)
        if comparisons > 2_000_000:
            raise InputError('同文丝印的区域与对象组合超过 200 万次比较，请缩小单次检查范围')
        for row, center, radius in windows:
            distance = math.dist(center, (printed['x_mm'], printed['y_mm']))
            if distance <= radius + 1e-9:
                candidates.append((distance, row))
        if candidates:
            best = min(distance for distance, _ in candidates)
            closest = [row for distance, row in candidates if abs(distance - best) <= 1e-6]
            if len(closest) == 1:
                closest[0]['actual']['marks'].append(printed)
            else:
                for row in closest:
                    ties.add(row['id'])
                    row['actual'].setdefault('ambiguous_marks', []).append(printed)
    for row, _, _ in regions:
        if row['actual']['marks']:
            row.update(status='pass', evidence='在指定面与窗口内找到用途丝印，最近锚点唯一。')
        elif row['id'] in ties:
            row.update(status='needs_review', evidence='同一标识距多个候选锚点相等，归属需确认。')
        else:
            row.update(status='fail', evidence='该面及局部窗口内没有可归属到此位号的用途标识。')
    counts = Counter(check['status'] for check in checks)
    status = 'fail' if counts['fail'] else 'needs_review' if counts['needs_review'] else 'pass'
    return {'schema': 1, 'status': status, 'summary': {k: counts[k] for k in ('pass', 'fail', 'needs_review')}, 'checks': checks}


def load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InputError(f'{path} 含重复 JSON 字段 {key}')
            result[key] = value
        return result
    with path.open('rb') as stream:
        data = stream.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024:
        raise InputError(f'{path} 超过 16 MiB')
    def invalid_constant(value):
        raise InputError(f'{path} 含无效 JSON 数值 {value}')
    return json.loads(data.decode('utf-8'), object_pairs_hook=unique, parse_constant=invalid_constant)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('constraints', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.output.resolve() in (args.snapshot.resolve(), args.constraints.resolve()):
            raise InputError('输出路径与输入文件相同')
        report = review(load(args.snapshot), load(args.constraints))
        content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.output.parent, delete=False) as output:
            tmp = Path(output.name)
            try:
                output.write(content)
                output.close()
                os.replace(tmp, args.output)
            finally:
                tmp.unlink(missing_ok=True)
    except (ValueError, OSError, RecursionError, OverflowError) as exc:
        print(f'校核输入或输出错误：{exc}', file=sys.stderr)
        return 2
    print(f"{report['status']}  {report['summary']}  {args.output}")
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
