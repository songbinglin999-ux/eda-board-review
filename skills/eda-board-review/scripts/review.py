"""Check confirmed interface requirements against a single-board EDA snapshot."""
import argparse
from collections import Counter
from copy import deepcopy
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
        validate_mark_geometry(ref, item)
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
            if 'state' in mark and mark['state'] not in ('intact', 'partial', 'unknown'):
                raise InputError(path + ' 需要 intact、partial 或 unknown')
    if snapshot.get('drc') is not None:
        drc = mapping(snapshot['drc'], 'drc')
        for key in ('pcb_count', 'sch_count'):
            count = drc.get(key)
            if count is not None and (type(count) is not int or count < 0):
                raise InputError(f'drc.{key} 应为非负整数或 null')
    for ref, rule in constraints['components'].items():
        name(ref, 'constraints 位号')
        mapping(rule, ref, ('pins', 'orientation', 'silkscreen', 'pin_mark', 'mounting', 'pin_layout', 'pad_polarity'))
        if 'mounting' in rule:
            mount = mapping(rule['mounting'], ref + '.mounting', ('expected_side', 'source'))
            if mount.get('expected_side') is not None:
                side(mount['expected_side'], ref + '.mounting.expected_side')
            if mount.get('source') is not None:
                name(mount['source'], ref + '.mounting.source')
        if 'pin_layout' in rule:
            validate_pin_layout(ref, rule['pin_layout'])
        if 'pin_mark' in rule:
            validate_pin_mark(ref, rule['pin_mark'])
        if 'pins' in rule:
            pin_map(rule['pins'], ref + '.pins')
        if 'pad_polarity' in rule:
            validate_pad_polarity(ref, rule)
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
                if rule.get('mounting', {}).get('expected_side') not in (None, config['expected_side']):
                    raise InputError(ref + ' 的装配面与插口方向要求互相矛盾')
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
        if rule.keys() <= {'pins', 'silkscreen'} and not any(rule.values()):
            raise InputError(ref + ' 至少需要一条约束')


PAD_SHAPES = {'square': '正方形', 'circle': '正圆形', 'rect': '长方形', 'roundrect': '圆角矩形', 'oval': '椭圆或长圆'}
PAD_ROLES = {'positive': '正极', 'negative': '负极', 'anode': '阳极 A', 'cathode': '阴极 K'}


def polarity_roles(spec):
    return ('anode', 'cathode') if 'anode' in spec or 'cathode' in spec else ('positive', 'negative')


def validate_pad_polarity(ref, rule):
    path = ref + '.pad_polarity'
    spec = mapping(rule['pad_polarity'], path)
    roles = polarity_roles(spec)
    mapping(spec, path, ('source', *roles))
    if spec.get('source') is not None:
        name(spec['source'], path + '.source')
    pins, shapes, nets = set(), set(), set()
    for role in roles:
        end = mapping(spec.get(role, {}), path + '.' + role, ('pin', 'shape'))
        pin, shape = end.get('pin'), end.get('shape')
        if shape is not None:
            if shape not in ('square', 'circle') or shape in shapes:
                raise InputError(path + ' 要求一端为 square，另一端为 circle')
            shapes.add(shape)
        if pin is None:
            continue
        name(pin, path + '.' + role + '.pin')
        net = rule.get('pins', {}).get(pin)
        if pin in pins or (net and net in nets):
            raise InputError(path + ' 两端不能约定同一针号或同一网络')
        pins.add(pin)
        nets.add(net)
        mark = rule.get('pin_mark', {})
        if role == 'cathode' and mark.get('kind') == 'cathode' and mark.get('pin') not in (None, pin):
            raise InputError(path + ' 阴极针号与丝印要求冲突')


def pad_polarity(spec, component, pin_rows):
    roles = polarity_roles(spec)
    expected = dict(deepcopy(spec), nets={})
    actual = {}
    missing, wrong_shape, wrong_net = [], [], []
    net_incomplete = False
    points = set()
    for role in roles:
        end = spec.get(role, {})
        pin, shape = end.get('pin'), end.get('shape')
        row = pin_rows.get(pin, {})
        pads = [p for p in component.get('pads') or [] if p['pin'] == pin]
        actual[role] = dict(pin=pin, pads=deepcopy(pads), **row.get('actual', {}))
        net = row.get('expected')
        expected['nets'][role] = net
        label = PAD_ROLES[role]
        if not pin:
            missing.append(label + '的针号')
        elif not shape:
            missing.append(f'{label} {pin} 脚的方圆约定')
        elif len(pads) != 1:
            missing.append(f'{label} {pin} 脚有 {len(pads)} 个同号焊盘，无法唯一定位')
        elif pads[0].get('shape') not in PAD_SHAPES:
            missing.append(f'{label} {pin} 脚铜面未确认，请核对顶底层和封装')
        else:
            pad = pads[0]
            points.add((pad['x_mm'], pad['y_mm']))
            if pad['shape'] != shape:
                wrong_shape.append(f"{label} {pin} 脚应为{PAD_SHAPES[shape]}，实为{PAD_SHAPES[pad['shape']]}")
        if not net or not net.strip() or row['status'] == 'needs_review':
            net_incomplete = True
        elif row['status'] == 'fail':
            wrong_net.append(pin)
    if not missing and len(points) < 2:
        missing.append('两端独立的焊盘位置')
    if not spec.get('source'):
        missing.append('独立极性与形状依据')
    actual['net_status'] = 'fail' if wrong_net else 'needs_review' if net_incomplete else 'pass'
    actual['shape_status'] = ('fail' if wrong_shape and spec.get('source') else
                              'needs_review' if missing else 'pass')
    notes = list(wrong_shape) if spec.get('source') else []
    if wrong_net:
        notes.append('针网不符，见逐针结果 ' + ', '.join(wrong_net))
    if net_incomplete:
        missing.append('两端预期网络及原理图、PCB 针网')
    if missing:
        notes.append('待核 ' + '、'.join(missing))
    if actual['shape_status'] == 'fail' and actual['net_status'] == 'pass':
        notes.append('针网符合，形状不符不能证明电气反接')
    status = 'needs_review' if missing else 'pass'
    if 'fail' in (actual['shape_status'], actual['net_status']):
        status = 'fail'
    return status, expected, actual, '。'.join(notes) or '两端的方圆铜面、针号和原理图及 PCB 针网均符合约定。'


MARK_SYMBOLS = {'pin1': ('triangle', 'dot', '1'), 'cathode': ('bar', 'K')}


def validate_pin_mark(ref, rule):
    path = ref + '.pin_mark'
    mapping(rule, path, ('kind', 'symbol', 'pin', 'source', 'radius_mm'))
    kind = name(rule.get('kind'), path + '.kind')
    if kind not in MARK_SYMBOLS or rule.get('symbol') not in MARK_SYMBOLS[kind]:
        raise InputError(path + ' 需要支持的标记类型和符号')
    for key in ('pin', 'source'):
        if rule.get(key) is not None:
            name(rule[key], path + '.' + key)
    if kind == 'pin1' and rule.get('pin') not in (None, '1'):
        raise InputError(path + ' 的一脚标记必须对应 1 脚')
    if rule.get('radius_mm') is not None and number(rule['radius_mm'], path + '.radius_mm') <= 0:
        raise InputError(path + '.radius_mm 必须大于零')


def validate_mark_geometry(ref, part):
    if type(part.get('silk_marks_complete', False)) is not bool:
        raise InputError(ref + '.silk_marks_complete 应为布尔值')
    for field in ('pads', 'silk_marks'):
        if part.get(field) is None:
            continue
        if not isinstance(part[field], list):
            raise InputError(ref + '.' + field + ' 应为数组')
        for i, obj in enumerate(part[field]):
            label = f'{ref}.{field}[{i}]'
            mapping(obj, label)
            for coord in ('x_mm', 'y_mm'):
                number(obj.get(coord), label + '.' + coord)
            if field == 'pads':
                name(obj.get('pin'), label + '.pin')
                if obj.get('shape') is not None:
                    name(obj['shape'], label + '.shape')
            else:
                side(obj.get('side'), label + '.side')
                if obj.get('symbol') not in MARK_SYMBOLS['pin1'] + MARK_SYMBOLS['cathode']:
                    raise InputError(label + ' 不支持的标记')
                if obj.get('state') not in ('intact', 'partial', 'unknown'):
                    raise InputError(label + ' 需要 intact、partial 或 unknown')
                if obj.get('source') is not None:
                    name(obj['source'], label + '.source')
                if 'fit_error_mm' in obj and number(obj['fit_error_mm'], label + '.fit_error_mm') < 0:
                    raise InputError(label + '.fit_error_mm 应为非负数')


def pad_distances(mark, pads):
    # Work in measured board coordinates. The editor has already mirrored bottom pads.
    distances = {}
    for pad in pads:
        distance = math.hypot(mark['x_mm'] - pad['x_mm'], mark['y_mm'] - pad['y_mm'])
        pin = pad['pin']
        distances[pin] = min(distance, distances.get(pin, math.inf))
    return distances


def pin_mark(rule, part, printed, ambiguous):
    target = '1' if rule['kind'] == 'pin1' else rule.get('pin')
    pads, radius = part.get('pads'), rule.get('radius_mm')
    marks = [m for m in part.get('silk_marks') or [] if m['symbol'] in MARK_SYMBOLS[rule['kind']]]
    for text in printed:
        same = next((m for m in marks if all(m[k] == text[k] for k in ('symbol', 'side', 'x_mm', 'y_mm'))), None)
        if same:
            ambiguous |= text['state'] != same['state']
        else:
            ambiguous |= part.get('silk_marks_complete', False)
            marks.append(text)
    observed = dict(target_pin=target, side=part.get('side'), marks=marks)
    if not target or not rule.get('source') or radius is None:
        return 'needs_review', observed, '缺少独立标记依据、目标针号或核对半径。不可默认二极管阴极为 1 脚。'
    if not pads or not part.get('side') or len({p['pin'] for p in pads}) < 2:
        return 'needs_review', observed, '需要装配面及至少两个不同针号的实板焊盘坐标。'
    numbers = {p['pin'] for p in pads}
    if part.get('pins') is not None and numbers != set(part['pins']):
        return 'needs_review', observed, '焊盘坐标清单与 PCB 针号不一致。'
    if target not in numbers:
        return 'fail', observed, 'PCB 焊盘清单没有指定的目标针号。'
    observed['target_pads'] = [p for p in pads if p['pin'] == target]
    if ambiguous or len(marks) > 1:
        return 'needs_review', observed, '标记归属不唯一或同一位号有多个候选，核对丝印图。'
    if not marks:
        if part.get('silk_marks_complete') and part.get('silk_marks') is not None:
            return 'fail', observed, '已核对完整丝印，缺少指定的一脚或阴极标记。'
        return 'needs_review', observed, '未找到指定标记，封装图形或最终丝印覆盖范围尚未核实。'
    mark = marks[0]
    if mark['symbol'] != rule['symbol']:
        return 'needs_review', observed, '实际符号与指定符号不同，核对装配标注。'
    distances = pad_distances(mark, pads)
    best = min(distances.values())
    tolerance = 2 * mark.get('fit_error_mm', 0) + 1e-6
    nearest = sorted(pin for pin, d in distances.items() if d <= best + tolerance)
    observed.update(nearest_pins=nearest, nearest_mm=round(best, 6), target_mm=round(distances[target], 6))
    if mark['state'] != 'intact' or not mark.get('source'):
        return 'needs_review', observed, '标记中断、完整性未知或缺少图形依据，复核最终丝印。'
    if mark['side'] != part['side']:
        return 'fail', observed, '标记所在丝印面与器件装配面不一致。'
    if len(nearest) != 1:
        return 'needs_review', observed, '标记距多个针号等近，无法确定指向。'
    if best <= tolerance:
        return 'needs_review', observed, '标记中心与焊盘中心重合，核对阻焊开窗及丝印裁切。'
    if mark.get('fit_error_mm', 0) and abs(best - radius) <= mark['fit_error_mm']:
        return 'needs_review', observed, '封装定位误差可能改变距离判定，核对实际丝印。'
    if best > radius + 1e-9:
        return 'fail', observed, '标记超出约定的焊盘中心距离。'
    if nearest[0] != target:
        return 'fail', observed, f'标记最靠近 {nearest[0]} 脚，目标为 {target} 脚。'
    return 'pass', observed, f'同面标记最近的焊盘为指定的 {target} 脚。可印性和装配后可见性需单独核实。'


def text_marks(snapshot, constraints):
    # A board-level "1" or "K" has no owner. Compare against all candidate pads,
    # including wrong pins, so a reversed legend cannot pass a wide search radius.
    assigned, ambiguous, owners_by_point = {}, set(), {}
    for ref, part in snapshot['components'].items():
        for mark in part.get('silk_marks') or []:
            key = (mark['symbol'], mark['side'], mark['x_mm'], mark['y_mm'])
            owner = owners_by_point.setdefault(key, ref)
            if owner != ref:
                ambiguous.update((ref, owner))
    for ref, rule in constraints['components'].items():
        mark = rule.get('pin_mark', {})
        part = snapshot['components'].get(ref, {})
        if mark.get('radius_mm') and part.get('pads'):
            assigned[ref] = []
    if not assigned:
        return assigned, ambiguous
    for text in snapshot.get('silkscreen') or []:
        if text['text'] not in ('1', 'K'):
            continue
        candidates = {}
        for ref in assigned:
            rule = constraints['components'][ref]['pin_mark']
            part = snapshot['components'][ref]
            if text['text'] not in MARK_SYMBOLS[rule['kind']] or text['side'] != part.get('side'):
                continue
            distance = min(pad_distances(text, part['pads']).values())
            if distance <= rule['radius_mm'] + 1e-9:
                candidates[ref] = distance
        if candidates:
            best = min(candidates.values())
            owners = [ref for ref, d in candidates.items() if d <= best + 1e-6]
            if len(owners) > 1 or any(
                    ref not in candidates and part.get('side') == text['side'] and part.get('pads')
                    and min(pad_distances(text, part['pads']).values()) <= best + 1e-6
                    for ref, part in snapshot['components'].items()):
                ambiguous.update(owners)
            else:
                mark = dict(symbol=text['text'], side=text['side'], x_mm=text['x_mm'], y_mm=text['y_mm'],
                            state=text.get('state', 'intact'), source=text.get('source', '板面可见文字锚点'))
                assigned[owners[0]].append(mark)
    return assigned, ambiguous


def validate_pin_layout(ref, config):
    path = ref + '.pin_layout'
    mapping(config, path, ('view', 'anchor_pin', 'offsets_mm', 'tolerance_mm', 'source'))
    if config.get('view') is not None:
        side(config['view'], path + '.view')
    for key in ('anchor_pin', 'source'):
        if config.get(key) is not None:
            name(config[key], path + '.' + key)
    tol = config.get('tolerance_mm')
    if tol is not None and number(tol, path + '.tolerance_mm') < 0:
        raise InputError(path + '.tolerance_mm 应为非负数')
    if config.get('offsets_mm') is None:
        return
    for pin, offset in mapping(config['offsets_mm'], path + '.offsets_mm').items():
        label = path + '.offsets_mm.' + name(pin, path + ' 针号')
        if pin == config.get('anchor_pin'):
            raise InputError(label + ' 不能重复指定基准脚')
        if not isinstance(offset, list) or len(offset) != 2:
            raise InputError(label + ' 应为 [dx,dy]')
        for coord in offset:
            number(coord, label)


def mounting(config, component):
    actual = {'side': component.get('side')}
    if not config.get('source') or not config.get('expected_side') or not actual['side']:
        return 'needs_review', actual, '缺少装配图依据、要求的本体面或实测器件面。通孔两面可见，不能据此推定装配面。'
    if actual['side'] != config['expected_side']:
        return 'fail', actual, '器件本体在要求的反面，复核插入面、焊接面和装配图。'
    return 'pass', actual, 'PCB 器件面符合装配要求，针位和插口方向需分别核对。'


def pin_layout(config, component):
    anchor, view = config.get('anchor_pin'), config.get('view')
    offsets, tol = config.get('offsets_mm'), config.get('tolerance_mm')
    actual = dict(view=view, anchor_pin=anchor, offsets_mm={}, error_mm={})
    if not (anchor and view and offsets and config.get('source')) or tol is None:
        return 'needs_review', actual, '缺少针位图依据、观察面、基准脚、相对针位或容差。'
    pads = {}
    for pad in component.get('pads') or []:
        pads.setdefault(pad['pin'], []).append((pad['x_mm'], pad['y_mm']))
    missing = [p for p in (anchor, *offsets) if len(pads.get(p, [])) != 1]
    actual['unresolved_pins'] = missing
    if anchor in missing:
        return 'needs_review', actual, '基准脚缺少实测焊盘或有多个同号焊盘，无法确定针排方向。'
    x, y = pads[anchor][0]
    actual['anchor_top_mm'] = [x, y]
    # Placement is already reflected in pad coordinates. Only change the
    # observer's view, keeping the same board edge at the top of both drawings.
    wrong = []
    for pin, expected in offsets.items():
        if pin in missing:
            continue
        px, py = pads[pin][0]
        measured = (px - x if view == 'top' else x - px, py - y)
        error = math.dist(measured, expected)
        actual['offsets_mm'][pin] = [round(v, 6) for v in measured]
        actual['error_mm'][pin] = round(error, 6)
        if error > tol + 1e-9:
            wrong.append(pin)
    actual['out_of_tolerance'] = wrong
    if wrong:
        return 'fail', actual, f'相对 {anchor} 脚的针位超差：{", ".join(wrong)}。核对左右镜像、排间互换、倒序或旋转。'
    if missing:
        return 'needs_review', actual, '以下针号缺少实测焊盘或同号不唯一：' + ', '.join(missing)
    points = [(0, 0), *offsets.values()]
    if any(math.dist(a, b) <= 2 * tol for i, a in enumerate(points) for b in points[:i]):
        return 'needs_review', actual, '针位重合或容差范围重叠，无法可靠地区分相邻针号。'
    dx, dy = max(offsets.values(), key=lambda p: math.hypot(*p))
    aligned = all(abs(dx * y - dy * x) <= 1e-6 * math.hypot(dx, dy) for x, y in offsets.values())
    note = '所选针位共线，仍需独立核对本体面及防呆方向。' if aligned else ''
    return 'pass', actual, f'指定针位相对 {anchor} 脚的偏移符合给定基准。' + note


def direction(config, component):
    actual = {k: component.get(k) for k in ('side', 'rotation_deg')}
    needed = [k for k in ('footprint_entry_deg', 'expected_entry_deg', 'expected_side', 'tolerance_deg') if config.get(k) is None]
    needed.extend(k for k, v in actual.items() if v is None)
    if needed:
        if actual['side'] and config.get('expected_side') and actual['side'] != config['expected_side']:
            return 'fail', actual, '装配面不符。插口方向另缺 ' + ', '.join(needed)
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
    printed, ambiguous = text_marks(snapshot, constraints)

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
        for kind, check in (('mounting', mounting), ('pin_layout', pin_layout)):
            if kind in rule:
                status, actual, evidence = check(rule[kind], component)
                add(kind, ref, status, rule[kind], actual, evidence)
        if 'pin_mark' in rule:
            spec = rule['pin_mark']
            status, actual, evidence = pin_mark(spec, component, printed.get(ref, []), ref in ambiguous)
            add('pin_mark', ref, status, spec, actual, evidence)
        pin_rows = {}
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
            pin_rows[pin] = add('pin', ref, status, expected, measured, evidence, pin, pin=pin)
        if 'pad_polarity' in rule:
            add('pad_polarity', ref, *pad_polarity(rule['pad_polarity'], component, pin_rows))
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
