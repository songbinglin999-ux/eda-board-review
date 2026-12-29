"""Check declared circuit paths and measured PCB geometry against a schema 1 snapshot."""
import argparse
from collections import Counter
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import quote

from electrical import schema, snapshot_nets
from review import InputError, load, mapping, name, number
from routing_angles import PAD_CENTER_TOLERANCE_MM, passes_through, segment_endpoints


FIELDS = {
    'rc_filter': ('driver', 'resistor', 'capacitor', 'receiver', 'input_net', 'net', 'ground_net',
                  'resistance_ohm', 'capacitance_f', 'allowed_hz'),
    'decoupling': ('feed', 'ic', 'capacitor', 'net', 'ground_net', 'max_supply_mm', 'max_return_mm'),
    'matched_pair': ('positive', 'negative', 'max_skew_mm'),
    'reference_plane': ('net', 'ground_net', 'signal_layer', 'plane_layer', 'plane'),
    'return_vias': ('net', 'ground_net', 'max_distance_mm'),
}


class Unverified(Exception):
    """Evidence does not support this interpretation of the board."""


def required(obj, key):
    if obj.get(key) is None:
        raise Unverified(f'缺少 {key}，无法判定')
    return obj[key]


def rows(obj, key):
    items = required(obj, key)
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise InputError(f'{key} 需要对象数组')
    return items


def point(obj, field=None):
    pair = required(obj, field) if field else [required(obj, k) for k in ('x_mm', 'y_mm')]
    if not isinstance(pair, list) or len(pair) != 2:
        raise InputError('坐标需要两个数值')
    return tuple(number(v, 'mm') for v in pair)


def limit(rule, key):
    value = number(required(rule, key), key)
    if value < 0:
        raise InputError(key + ' 不能为负')
    return value


def check_pins(nets, rule, roles, result):
    used, observed = set(), {}
    for role, expected in roles.items():
        pins = required(rule, role)
        if not isinstance(pins, list) or len(pins) != len(expected) + 1:
            raise InputError(role + ' 应提供位号和对应针号')
        ref, *pins = [name(v, role) for v in pins]
        for pin, net in zip(pins, expected):
            if (ref, pin) in used:
                raise InputError(f'{ref}.{pin} 不可重复使用')
            used.add((ref, pin))
            actual = {k: v.get(ref, {}).get(pin) for k, v in nets.items()}
            observed[f'{ref}.{pin}'] = actual
            if not actual['pcb'] or actual['pcb'] != actual['schematic']:
                raise Unverified(f'{ref}.{pin} 图板针网缺失或不一致')
            if actual['pcb'] != net:
                result.update(ref=ref, status='fail',
                              message=f'{ref}.{pin} 应接 {net}，图板均接到 {actual["pcb"]}')
                return False
    result['pin_nets'] = observed
    return True


def rc_filter(nets, rule, result):
    source, signal, gnd = (name(required(rule, k), k) for k in ('input_net', 'net', 'ground_net'))
    if len({source, signal, gnd}) != 3:
        raise InputError('滤波器输入、输出和地应为不同网络')
    if not check_pins(nets, rule, {'driver': [source], 'resistor': [source, signal],
                                   'capacitor': [signal, gnd], 'receiver': [signal]}, result):
        return

    def interval(key):
        values = required(rule, key)
        if not isinstance(values, list) or len(values) != 2:
            raise InputError(f'{key} 应为上下限数组')
        low, high = (number(x, key) for x in values)
        if not 0 < low <= high:
            raise InputError(f'{key} 区间应为正值并按升序排列')
        return low, high

    r, c, target = (interval(k) for k in ('resistance_ohm', 'capacitance_f', 'allowed_hz'))
    poles = [1 / math.tau / r[i] / c[i] for i in (1, 0)]
    if poles[0] <= 0 or not math.isfinite(poles[1]):
        raise InputError('RC 极点超出数值范围')
    result.update(status='pass' if target[0] <= poles[0] and poles[1] <= target[1] else 'fail',
                  ref=rule['receiver'][0], pole_hz=poles,
                  message=f'声明的一阶 RC 支路理想极点 {poles[0]:.5g}–{poles[1]:.5g} Hz，允许 {target} Hz')


def lines(geo, net):
    items = [s for s in rows(geo, 'net_lines') if required(s, 'net') == net]
    if not items:
        raise Unverified(f'{net} 无直线走线记录')
    for line in items:
        if type(required(line, 'layer_id')) is not int or point(line, 'start_mm') == point(line, 'end_mm'):
            raise Unverified(f'{net} 层或线段端点不明确')
    return items


def pin_center(snapshot, ref, pin):
    part = mapping(snapshot['components'].get(ref), ref)
    pads = [p for p in rows(part, 'pads') if required(p, 'pin') == pin]
    if len(pads) != 1:
        raise Unverified(f'{ref}.{pin} 无唯一焊盘中心')
    return point(pads[0])


def one_side(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def vias_for(geo):
    vias = rows(geo, 'via_sizes')
    if type(geo.get('vias')) is not int or geo['vias'] != len(vias):
        raise Unverified('过孔数量与明细不一致')
    return vias


def path(snapshot, geo, net, pads):
    """Order a single open, unbranched centerline. Never join by proximity."""
    edges = lines(geo, net)
    layer = edges[0]['layer_id']
    stack = mapping(snapshot.get('native_rules') or {}, 'native_rules')
    layers = required(stack, 'copper_layer_ids')
    if (not isinstance(layers, list) or any(type(i) is not int for i in layers)
            or layer not in layers or any(s['layer_id'] != layer for s in edges)):
        raise Unverified(f'{net} 含跨层走线或层叠不明')
    if any(required(p, 'net') == net for p in rows(geo, 'pours') + vias_for(geo)):
        raise Unverified(f'{net} 含铺铜或过孔，需独立确认路径')
    physical, other_layers = set(), set()
    for item in rows(geo, 'route_junction_exclusions'):
        if required(item, 'net') == net:
            if item.get('kind') != 'pad' or 'layer_id' not in item:
                raise Unverified(f'{net} 含圆弧、过孔或焊盘层不明')
            # A KiCad through-hole pad can have one record per copper layer.
            target = physical if item['layer_id'] in (None, layer) else other_layers
            target.add(point(item, 'position_mm'))
    if other_layers - physical:
        raise Unverified(f'{net} 存在不能对应到本层的焊盘')
    nodes = segment_endpoints(edges)
    ends = [p for p, hits in nodes.items() if len(hits) == 1]
    if not set(pads) <= physical:
        raise Unverified(f'{net} 焊盘层别或走线端点没有完整对应')
    # Desktop API pad centers can be quantized. Never merge track endpoints.
    aligned = {}
    for pad in physical:
        nearby = [p for p in nodes if math.dist(p, pad) <= PAD_CENTER_TOLERANCE_MM]
        if len(nearby) != 1 or nearby[0] in aligned.values():
            raise Unverified(f'{net} 焊盘与走线节点无法一一对应')
        aligned[pad] = nearby[0]
    if len(ends) != 2 or any(len(hits) > 2 for hits in nodes.values()):
        raise Unverified(f'{net} 含分支、环路或断段')
    if any(passes_through(p, line) for p in nodes for line in edges):
        raise Unverified(f'{net} 含未分段的分支或重叠')
    for left, right in combinations(edges, 2):
        a, b = left['start_mm'], left['end_mm']
        c, d = right['start_mm'], right['end_mm']
        if one_side(a, b, c) * one_side(a, b, d) < 0 and one_side(c, d, a) * one_side(c, d, b) < 0:
            raise Unverified(f'{net} 同层直线自交')
    order = {ends[0]: 0.0}
    p = ends[0]
    while True:
        nxt = next((q for _, q in nodes[p] if q not in order), None)
        if nxt is None:
            break
        order[nxt] = order[p] + math.dist(p, nxt)
        p = nxt
    if len(order) != len(edges) + 1:
        raise Unverified(f'{net} 有未连通的走线')
    if not set(ends) <= set(aligned.values()):
        raise Unverified(f'{net} 线端没有对应的焊盘')
    return {pad: order[node] for pad, node in aligned.items()}, {pad for pad in aligned if aligned[pad] in ends}


def matched_pair(snapshot, geo, nets, rule, result):
    positive, negative = [name(required(rule, k), k) for k in ('positive', 'negative')]
    if positive == negative:
        raise InputError('匹配线应为两个不同网络')
    lengths = {}
    for net in (positive, negative):
        pins = [{(ref, pin) for ref, pins in parts.items() for pin, n in pins.items() if n == net}
                for parts in nets.values()]
        if len(pins[0]) != 2 or pins[0] != pins[1]:
            raise Unverified(f'{net} 图板未确认唯一的两个端子')
        pads = {pin_center(snapshot, ref, pin) for ref, pin in pins[0]}
        order, ends = path(snapshot, geo, net, pads)
        if ends != pads or set(order) != pads:
            raise Unverified(f'{net} 端子和线端不一致')
        lengths[net] = max(order.values())
        result.update(net=net, position_mm=list(min(ends)))
    skew = abs(lengths[positive] - lengths[negative])
    allowed = limit(rule, 'max_skew_mm')
    result.update(status='pass' if skew <= allowed else 'fail', lengths_mm=lengths, skew_mm=skew,
                  message=f'{positive}/{negative} 单层线长差 {skew:.6g} mm，限值 {allowed} mm')


def decoupling(snapshot, geo, nets, rule, result):
    net, gnd = rule['net'], rule['ground_net']
    if not check_pins(nets, rule, {'feed': [net], 'ic': [net, gnd], 'capacitor': [net, gnd]}, result):
        return
    ic, cap = rule['ic'], rule['capacitor']
    if ic[0] == cap[0]:
        raise InputError('去耦电容与 IC 应为不同器件')
    feed = pin_center(snapshot, *rule['feed'])
    load, positive = (pin_center(snapshot, ref, power) for ref, power, _ in (ic, cap))
    result.update(ref=ic[0], position_mm=list(load))
    power, ends = path(snapshot, geo, net, [feed, load, positive])
    if feed not in ends or len({feed, load, positive}) != 3:
        raise Unverified('电源入口或供电顺序不明确')
    first = abs(power[positive] - power[feed]) < abs(power[load] - power[feed])
    supply = abs(power[positive] - power[load])
    result.update(cap_first=first, supply_mm=supply)
    issues = [] if first else ['电源先到 IC 再到电容']
    if supply > limit(rule, 'max_supply_mm'):
        issues.append('供电路径超长')
    try:
        a, b = [pin_center(snapshot, ref, ground) for ref, _, ground in (ic, cap)]
        ground, _ = path(snapshot, geo, gnd, [a, b])
        if a == b:
            raise Unverified('地线端点重合')
        distance = abs(ground[a] - ground[b])
        result['return_mm'] = distance
        if distance > limit(rule, 'max_return_mm'):
            issues.append('回流路径超长')
    except Unverified as exc:
        if not issues:
            raise
        result['unverified'] = [str(exc)]
    result.update(status='fail' if issues else 'pass', message='，'.join(issues) or '去耦顺序与两段中心线长度符合约束')


def return_vias(geo, rule, result):
    vias = vias_for(geo)
    signals = [point(v) for v in vias if required(v, 'net') == rule['net']]
    grounds = [point(v) for v in vias if v['net'] == rule['ground_net']]
    if not signals:
        raise Unverified('没有目标信号过孔')
    maximum = limit(rule, 'max_distance_mm')
    if not grounds:
        result.update(status='fail', position_mm=list(signals[0]), message='目标信号有过孔但无指定地网过孔')
        return
    distances = [(min(math.dist(p, q) for q in grounds), p) for p in signals]
    worst, position = max(distances)
    count = sum(d > maximum for d, _ in distances)
    result.update(status='fail' if count else 'pass', position_mm=list(position), max_observed_mm=worst,
                  over_limit_mm=[list(p) for d, p in distances if d > maximum],
                  message=f'{len(signals)} 个信号孔中 {count} 个到最近地孔超过 {maximum} mm，最远 {worst:.5g} mm')


def rectangle(value):
    if not isinstance(value, list) or len(value) != 4:
        raise InputError('矩形需提供四个坐标')
    x0, y0, x1, y1 = (number(v, '矩形边界') for v in value)
    if x0 >= x1 or y0 >= y1:
        raise InputError('矩形边界应按左下、右上排列')
    return x0, y0, x1, y1


def clip(a, b, rect):
    """Closed segment / rectangle overlap interval in normalized segment coordinates."""
    start, stop = 0, 1
    for x, y, lo, hi in zip(a, b, rect[:2], rect[2:]):
        if x == y:
            if not lo <= x <= hi:
                return None
        else:
            left, right = sorted(((lo - x) / (y - x), (hi - x) / (y - x)))
            start, stop = max(start, left), min(stop, right)
    return (start, stop) if start <= stop else None


def reference_plane(snapshot, geo, rule, result):
    signal, ground = [required(rule, k) for k in ('signal_layer', 'plane_layer')]
    stack = required(mapping(snapshot.get('native_rules') or {}, 'native_rules'), 'copper_layer_ids')
    if (not isinstance(stack, list) or any(type(i) is not int for i in [signal, ground, *stack])
            or signal not in stack or ground not in stack or len(stack) != len(set(stack))
            or abs(stack.index(signal) - stack.index(ground)) != 1):
        raise Unverified('无法确认紧邻的信号层和参考层')
    plane = mapping(required(rule, 'plane'), 'plane',
                    ('source', 'design_sha256', 'layer_id', 'net', 'bounds_mm', 'voids_mm'))
    name(required(plane, 'source'), 'plane.source')
    digest = mapping(snapshot.get('capture') or {}, 'capture').get('design_sha256')
    if (not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)
            or digest != plane.get('design_sha256') or type(plane.get('layer_id')) is not int
            or plane['layer_id'] != ground or plane.get('net') != rule['ground_net']):
        raise Unverified('实铺铜证据与当前工程版本、层或参考网络未对应')
    bounds = rectangle(required(plane, 'bounds_mm'))
    if not isinstance(required(plane, 'voids_mm'), list):
        raise InputError('voids_mm 需列出窗口内全部开槽')
    voids = [rectangle(v) for v in plane['voids_mm']]
    if any(x0 < bounds[0] or y0 < bounds[1] or x1 > bounds[2] or y1 > bounds[3] for x0, y0, x1, y1 in voids):
        raise Unverified('空区越出实铺铜证据窗口')
    selected = [s for s in lines(geo, rule['net']) if s['layer_id'] == signal]
    if not selected:
        raise Unverified('指定信号层没有直线段')
    complete = True
    for segment in selected:
        a, b = [point(segment, k) for k in ('start_mm', 'end_mm')]
        if clip(a, b, bounds) != (0, 1):
            complete = False
        for gap in voids:
            hit = clip(a, b, gap)
            if hit is not None:
                t = sum(hit) / 2
                pos = [x + t * (y - x) for x, y in zip(a, b)]
                result.update(status='fail', position_mm=pos, layer_id=signal, segment_id=segment.get('id'),
                              message=f'信号层 {signal} 走线中心线接触或跨过参考层 {ground} 的已确认空区')
                return
    if not complete:
        raise Unverified('部分走线在实铺铜证据窗口以外')
    result.update(status='pass', layer_id=signal, message=f'{len(selected)} 条指定层直线中心线未触碰已声明空区')


def check(snapshot, nets, rule):
    mapping(rule, 'check')
    kind = name(rule.get('kind'), 'kind')
    if kind not in FIELDS:
        raise InputError('不支持的拓扑规则 ' + kind)
    mapping(rule, 'check', ('id', 'kind', 'source', *FIELDS[kind]))
    ident = name(rule.get('id'), 'id')
    result = dict(id='topology/' + quote(ident, safe=''), kind=kind, expected=rule)
    try:
        name(required(rule, 'source'), 'source')
        geo = mapping(snapshot.get('geometry') or {}, 'geometry')
        if kind != 'matched_pair':
            result['net'] = name(required(rule, 'net'), 'net')
            if result['net'] == name(required(rule, 'ground_net'), 'ground_net'):
                raise InputError('目标网络不得等于参考地')
        if kind == 'rc_filter':
            rc_filter(nets, rule, result)
        elif kind == 'decoupling':
            decoupling(snapshot, geo, nets, rule, result)
        elif kind == 'matched_pair':
            matched_pair(snapshot, geo, nets, rule, result)
        elif kind == 'return_vias':
            if not any(rule['ground_net'] in pins.values() for pins in nets['pcb'].values()):
                raise Unverified('未在器件针网中确认指定地网')
            return_vias(geo, rule, result)
        else:
            reference_plane(snapshot, geo, rule, result)
    except Unverified as exc:
        result.update(status='needs_review', message=str(exc))
    return result


def review(snapshot, rules):
    nets = snapshot_nets(snapshot)
    schema(rules, 'rules')
    mapping(rules, 'rules', ('schema', 'checks'))
    if not isinstance(rules.get('checks'), list) or not rules['checks']:
        raise InputError('rules.checks 不能为空')
    checks = [check(snapshot, nets, rule) for rule in rules['checks']]
    if len({item['id'] for item in checks}) != len(checks):
        raise InputError('重复检查编号')
    counts = Counter(c['status'] for c in checks)
    status = 'fail' if counts['fail'] else 'needs_review' if counts['needs_review'] else 'pass'
    return dict(schema=1, status=status, checks=checks,
                summary={key: counts[key] for key in ('pass', 'fail', 'needs_review')})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('rules', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        for src in (args.snapshot, args.rules):
            if args.output.resolve() == src.resolve() or (args.output.exists() and args.output.samefile(src)):
                raise InputError('输出与输入不能指向同一个文件')
        report = review(load(args.snapshot), load(args.rules))
        content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        out = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.output.parent, delete=False)
        temp = Path(out.name)
        try:
            with out:
                out.write(content)
            os.replace(temp, args.output)
        finally:
            temp.unlink(missing_ok=True)
    except (ValueError, OSError, RecursionError, OverflowError) as exc:
        print(f'拓扑复核失败，{exc}', file=sys.stderr)
        return 2
    print(f"{report['status']}  {report['summary']}  {args.output}")
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
