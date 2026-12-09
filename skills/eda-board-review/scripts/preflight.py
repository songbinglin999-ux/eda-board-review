"""Plan layout guardrails and compare them with a JLCEDA Pro rule snapshot."""
import argparse
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import sys
import tempfile

from review import load


SOURCE = 'https://www.jlc.com/portal/vtechnology.html'
GUIDE = 'https://www.jlc.com/portal/q7i35541.html'
SILK_GUIDE = 'https://www.jlc.com/portal/t6i10417.html'
# Finished copper, conventional rigid FR-4, ordinary mechanical through vias.
# The via pairs are conservative starting points; they are not factory extrema.
PROFILES = {
    'fr4-2l-1oz': (2, 1, 0.10, 0.30, 0.50),
    'fr4-2l-2oz': (2, 2, 0.16, 0.30, 0.50),
    'fr4-4l-1oz': (4, 1, 0.09, 0.20, 0.45),
    'fr4-4l-2oz': (4, 2, 0.15, 0.20, 0.45),
}
# A round trip through the editor's mil grid can change 0.5 mm to 0.499999 mm.
ROUND_TRIP_MM = 0.000005


def mapping(value):
    return value if isinstance(value, dict) else {}


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def default_rule(config, group, name):
    rules = mapping(mapping(config.get(group)).get(name))
    defaults = [r for r in rules.values() if mapping(r).get('isSetDefault') is True]
    if len(defaults) == 1 and defaults[0].get('unit') == 'mm':
        return defaults[0]
    return {}


def matrix_cell(rule, row, col):
    # This is the shared, triangular matrix returned by desktop CLI 4.1.126.
    tables = mapping(rule.get('tables'))
    data = mapping(tables.get('1'))
    if rule.get('status') != 0 or set(tables) != {'1'} or data.get('status') != 1:
        return None
    try:
        rows, columns = rule['row'], rule['column']
        if rows[:len(columns)] != columns:
            return None
        y, x = sorted((rows.index(row), columns.index(col)), reverse=True)
        return data['content'][y][x]
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None


def track_settings(config):
    track = mapping(default_rule(config, 'Physics', 'Track').get('form'))
    spacing = default_rule(config, 'Spacing', 'Safe Spacing')
    if (track.get('status') != 1 or set(mapping(track.get('data'))) != {'1'}
            or not number(matrix_cell(spacing, 'Track', 'Track'))):
        raise ValueError('需要原生毫米单位、全铜层共享的默认线宽和安全间距')
    sizes = mapping(track['data']['1'])
    if not all(number(sizes.get(k)) for k in ('minValue', 'defaultValue', 'maxValue')):
        raise ValueError('默认线宽范围不完整')
    idx = spacing['row'].index('Track')
    return sizes, spacing['tables']['1']['content'][idx], idx


def same_rules(a, b):
    if type(a) in (float, int) and type(b) in (float, int):
        return math.isclose(a, b, rel_tol=0, abs_tol=1e-12)
    if type(a) != type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same_rules(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same_rules(x, y) for x, y in zip(a, b))
    return a == b


def fr4_materials(native):
    materials = native.get('stackup_materials')
    if (isinstance(materials, list) and materials and
            all(isinstance(m, str) and m.strip().upper().replace('-', '') == 'FR4' for m in materials)):
        return True
    return None


def board_family(native, layers, baseline=None):
    template = 'JLCPCB Capability(' + ('Two' if layers == 2 else 'Multiple') + ' Layers Board)'
    if native.get('name') == template:
        return True
    old = mapping(mapping(baseline).get('native_rules'))
    if (old.get('name') != template or not native.get('pcb_id') or old.get('pcb_id') != native['pcb_id']
            or not isinstance(native.get('name'), str) or native['name'].startswith('JLCPCB Capability(')):
        return None
    keys = ('copper_layer_ids', 'net_rules', 'net_pair_rules', 'net_classes', 'region_rules', 'differential_pairs')
    if any(old.get(k) is None or not same_rules(old[k], native.get(k)) for k in keys):
        return None
    # The editor relabels a modified preset as custom. Compare every saved setting
    # to the same PCB's original factory preset, allowing only two tighter limits.
    expected = deepcopy(mapping(old.get('config')))
    current = mapping(native.get('config'))
    try:
        sizes, row, i = track_settings(expected)
        new_sizes, new_row, j = track_settings(current)
    except ValueError:
        return None
    if new_sizes['minValue'] < sizes['minValue'] or new_row[j] < row[i]:
        return None
    sizes['minValue'], row[i] = new_sizes['minValue'], new_row[j]
    return True if same_rules(expected, current) else None


def default_scope(native, snapshot):
    nets = native.get('net_rules')
    pairs = native.get('net_pair_rules')
    regions = native.get('region_rules')
    classes = native.get('net_classes')
    differential = native.get('differential_pairs')
    if not (isinstance(nets, list) and isinstance(pairs, dict) and
            isinstance(regions, list) and isinstance(classes, list) and isinstance(differential, list)):
        return None
    if not {'Safe Spacing', 'Creepage Distance'} <= pairs.keys() or not all(isinstance(v, list) for v in pairs.values()):
        return None
    custom = []
    names = set()
    for net in nets:
        if not isinstance(net, dict) or not isinstance(net.get('name'), str) or net['name'] in names:
            return None
        names.add(net['name'])
        if net.get('type') != 'net' or not all(isinstance(net.get(k), str) and net[k] for k in ('Track', 'Safe Spacing', 'Via Size')):
            return None
        if any(value not in (None, 'default') for key, value in net.items() if key not in ('type', 'name')):
            custom.append(net.get('name'))
    assigned = {name for pins in mapping(snapshot.get('schematic_pins')).values()
                for name in mapping(pins).values() if isinstance(name, str) and name}
    for part in mapping(snapshot.get('components')).values():
        assigned.update(name for name in mapping(mapping(part).get('pins')).values() if isinstance(name, str) and name)
    geometry = mapping(snapshot.get('geometry'))
    for key in ('net_lines', 'via_sizes', 'pours'):
        for item in geometry.get(key) or []:
            name = mapping(item).get('net')
            if isinstance(name, str) and name:
                assigned.add(name)
    return {'missing_net_rules': sorted(assigned - names), 'custom_nets': custom, 'net_pair_entries': sum(map(len, pairs.values())),
            'regions': len(regions), 'net_classes': len(classes), 'differential_pairs': len(differential)}


def evaluate(process, edge, snapshot=None, baseline=None):
    report = {'schema': 1, 'process': process, 'outline': edge, 'units': 'mm',
              'sources': [SOURCE, GUIDE, SILK_GUIDE], 'sources_checked': '2026-12-09',
              'checks': [], 'status': 'needs_review'}
    if process not in PROFILES or edge not in ('routed', 'vcut', 'mixed'):
        report['reason'] = '请确认普通刚性 FR-4 的层数、成品铜厚、机械通孔和铣边/V 割工艺。特殊板或未覆盖组合按订单复核。'
        return report
    layers, oz, line, drill, diameter = PROFILES[process]
    border = 0.40 if edge == 'vcut' else 0.20
    report['layout_targets_mm'] = {
        'track_width_min': line, 'track_to_track_min': line, 'copper_edge_target': border,
        'through_via_starting_min_drill': drill, 'through_via_starting_min_diameter': diameter,
        'through_via_min_diameter_minus_drill': 0.10,
    }
    if oz == 1:
        report['layout_targets_mm']['ordinary_pad_to_track_min'] = 0.10
    if edge in ('vcut', 'mixed'):
        report['layout_targets_mm']['vcut_centerline_to_copper'] = 0.40
    report['scope'] = '按申报的订单条件核布局几何规则。实际下单叠层与各层成品铜厚另行确认，特殊网络、电流或绝缘要求需单独设置。'
    report['manual_layout_targets_mm'] = {'standard_silk_height': 1.0, 'standard_silk_stroke': 0.15,
                                          'silk_to_exposed_pad': 0.15}
    report['editor_steps'] = [
        '摆件前确认订单层叠和成品铜厚，在设计规则中核对线宽、安全间距、过孔和板边，保留更严的电气与装配要求。',
        '交互布局布线时在编辑器开启实时 DRC，选择阻挡布线或推挤模式。保存、重开、重铺铜后运行完整 DRC。',
        '在最终输出核对字符笔画、露铜、钢网与实际分板线。报告只判定 checks 中的项目。']
    if oz == 2:
        report['editor_steps'].append('2 oz 焊盘到铜的专项间距按订单复核；本表自动核线到线。')
    if snapshot is None:
        report['status'] = 'plan'
        return report
    if not isinstance(snapshot, dict) or snapshot.get('schema') != 1:
        raise ValueError('需要 extract.py 生成的 schema 1 快照')
    native = mapping(snapshot.get('native_rules'))
    config = mapping(native.get('config'))
    report['native_template'] = native.get('name')
    report['real_time_drc_in_extraction_session'] = native.get('real_time_drc')
    report['editor_copper_stackup_observed'] = native.get('stackup_copper')
    checks = report['checks']

    def add(key, target, actual, valid=None):
        status = 'needs_review' if valid is None else 'pass' if valid else 'fail'
        checks.append({'id': key, 'target': target, 'actual': actual, 'status': status})

    def minimum(key, limit, actual):
        add(key, limit, actual, actual + ROUND_TRIP_MM >= limit if number(actual) else None)

    ids = native.get('copper_layer_ids')
    valid_ids = (isinstance(ids, list) and all(type(x) is int and (x in (1, 2) or x >= 15) for x in ids)
                 and len(set(ids)) == len(ids) and {1, 2} <= set(ids))
    add('copper_layer_count', layers, ids, len(ids) == layers if valid_ids else None)
    add('dielectric_material', 'FR-4', native.get('stackup_materials'), fr4_materials(native))
    add('board_rule_template', '对应层数的原生预设，或可追溯到同一板预设且仅收紧两项的配置',
        native.get('name'), board_family(native, layers, baseline))
    scope = default_scope(native, snapshot)
    add('default_scope', '全板共享；存在网络、网络对或区域专用规则时另核', scope,
        True if scope is not None and not any(scope.values()) else None)
    track_form = mapping(default_rule(config, 'Physics', 'Track').get('form'))
    track_layers = mapping(track_form.get('data'))
    track = mapping(track_layers.get('1')) if track_form.get('status') == 1 and set(track_layers) == {'1'} else {}
    minimum('track_width_min', line, track.get('minValue'))
    minimum('starting_track_width', line, track.get('defaultValue'))
    spacing = default_rule(config, 'Spacing', 'Safe Spacing')
    minimum('track_to_track_min', line, matrix_cell(spacing, 'Track', 'Track'))
    if oz == 1:
        for pad in ('SMD Pad', 'TH Pad'):
            minimum(pad + '_to_track_min', 0.10, matrix_cell(spacing, pad, 'Track'))
    for item in ('Track', 'SMD Pad', 'TH Pad', 'SMD Test Point', 'TH Test Point', 'Via',
                 'Fill Region/Teardrop', 'Copper/Plane Zone'):
        minimum('outline_to_' + item, border, matrix_cell(spacing, 'Board Outline', item))
    if edge in ('vcut', 'mixed'):
        add('vcut_centerlines', '另核每条 V 割中心线到铜；内部拼板线需单独禁布区', None)
    via = mapping(default_rule(config, 'Physics', 'Via Size').get('form'))
    minimum('through_via_min_drill', drill, via.get('viaInnerdiameterMin'))
    minimum('through_via_min_diameter', diameter, via.get('viaOuterdiameterMin'))
    inner, outer = via.get('viaInnerdiameterDefault'), via.get('viaOuterdiameterDefault')
    minimum('starting_via_drill', drill, inner)
    minimum('starting_via_diameter', diameter, outer)
    difference = outer - inner if number(outer) and number(inner) else None
    add('starting_via_diameter_minus_drill', 0.10, difference,
        difference + ROUND_TRIP_MM >= 0.10 if difference is not None else None)
    geometry = mapping(snapshot.get('geometry'))
    lines = geometry.get('net_lines')
    if (isinstance(lines, list) and valid_ids and
            all(isinstance(item, dict) and item.get('id') and number(item.get('width_mm'))
                and type(item.get('layer_id')) is int for item in lines)):
        narrow = [item for item in lines if item['layer_id'] in ids and item['width_mm'] + ROUND_TRIP_MM < line]
        add('named_straight_copper_track_width', line, narrow, not narrow)
    else:
        add('named_straight_copper_track_width', line, None)
    vias = geometry.get('via_sizes')
    via_count = geometry.get('vias')
    complete_vias = isinstance(vias, list) and type(via_count) is int and via_count == len(vias)
    add('via_inventory', via_count, len(vias) if isinstance(vias, list) else None,
        True if complete_vias else None)
    for item in vias if complete_vias else []:
        item = mapping(item)
        result = None
        hole, pad = item.get('drill_mm'), item.get('diameter_mm')
        if (type(item.get('type')) is int and item['type'] in (0, 2)
                and number(hole) and number(pad) and item.get('id')):
            result = (hole + ROUND_TRIP_MM >= drill and pad + ROUND_TRIP_MM >= diameter
                      and pad - hole + ROUND_TRIP_MM >= 0.10)
        add('via_geometry', {'min_drill': drill, 'min_diameter': diameter, 'min_difference': 0.10},
            item, result)
    drc = mapping(snapshot.get('drc'))
    count = drc.get('pcb_count')
    add('current_project_pcb_drc', 0, count, count == 0 if type(count) is int and count >= 0 else None)
    states = {c['status'] for c in checks}
    report['status'] = 'fail' if 'fail' in states else 'needs_review' if 'needs_review' in states else 'pass'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--process', help='、'.join(PROFILES))
    parser.add_argument('--edge', choices=('routed', 'vcut', 'mixed'))
    parser.add_argument('--snapshot', type=Path, help='省略时生成画板前的工艺约束')
    parser.add_argument('--baseline', type=Path, help='原生预设的同板快照，用来复核副本中自定义配置的来源')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        if any(p and p.resolve() == args.output.resolve() for p in (args.snapshot, args.baseline)):
            raise ValueError('输出路径不能覆盖输入快照')
        if args.baseline and not args.snapshot:
            raise ValueError('--baseline 需与当前 --snapshot 一起使用')
        snap = load(args.snapshot) if args.snapshot else None
        if args.snapshot and not isinstance(snap, dict):
            raise ValueError('需要原生快照对象')
        report = evaluate(args.process, args.edge, snap, load(args.baseline) if args.baseline else None)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', dir=args.output.parent, encoding='utf-8', delete=False) as f:
            temp = Path(f.name)
            try:
                json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
                f.write('\n')
                f.close()
                os.replace(temp, args.output)
            finally:
                temp.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        print(f'工艺预检输入或输出错误：{exc}', file=sys.stderr)
        return 2
    print(report['status'], args.output)
    return {'plan': 0, 'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
