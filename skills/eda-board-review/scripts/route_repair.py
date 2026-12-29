"""在临时副本上给一条双端网络自动绕障或拉直，原生复验后交付。"""
import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

from drc_closure import closure
from extract import cli_binary, design_digest, extract, project_file, run_cli, validate_project
from preflight import default_scope, track_settings


MIL = 0.0254
MIN_SEGMENT = 0.5  # mm, local style guard for the proposed path only


def check(ok, message):
    if not ok:
        raise ValueError(message)


def bypass(start, end, obstacles, width, spacing):
    """Bound all offending segments in local coordinates and take the shorter 45-degree bypass."""
    axis = int(start[0] == end[0])
    cross = 1 - axis
    direction = 1 if end[axis] > start[axis] else -1
    length = abs(start[axis] - end[axis])
    check(start[cross] == end[cross] and length > 0 and obstacles, '需要非零水平或垂直线段及可定位障碍')
    margin = spacing + (width + max(o['width_mm'] for o in obstacles)) / 2 + 0.05
    corners = [line[key] for line in obstacles for key in ('start_mm', 'end_mm')]
    along = [(p[axis] - start[axis]) * direction for p in corners]
    across = [p[cross] - start[cross] for p in corners]
    left, right = min(along) - margin, max(along) + margin
    offsets = [max(MIN_SEGMENT, max(across) + margin), min(-MIN_SEGMENT, min(across) - margin)]
    offset = min(offsets, key=abs)
    rise = abs(offset)
    check(min(left - rise, right - left, length - right - rise) >= MIN_SEGMENT,
          '没有足够空间安排 45° 绕行，保留原走线')

    def point(s, t):
        coords = (start[axis] + direction * s, start[cross] + t)
        return coords[::-1] if axis else coords

    return [start, point(left - rise, 0), point(left, offset), point(right, offset), point(right + rise, 0), end]


def endpoints(target, junctions):
    # A single path with two pad ends. Refuse branches, loops and buried contacts.
    edges = [{tuple(t['start_mm']), tuple(t['end_mm'])} for t in target]
    degree = Counter(point for edge in edges for point in edge)
    ends = sorted(p for p, n in degree.items() if n == 1)
    check(len(ends) == 2 and max(degree.values()) <= 2,
          '仅支持一个无分支双端网络')
    current = ends[0]
    while edges:
        match = next((edge for edge in edges if current in edge), None)
        check(match and len(match) == 2, '走线不连续、零长或存在独立环路')
        edges.remove(match)
        current, = match - {current}
    pads = [p for p in junctions if p['net'] == target[0]['net']]
    check(len(pads) == 2 and all(p['kind'] == 'pad' and 'layer_id' in p
          and p['layer_id'] in (None, target[0]['layer_id']) for p in pads)
          and all(math.dist(a, b) < 0.005 for a, b in zip(ends, sorted(p['position_mm'] for p in pads))),
          '走线端点与两枚焊盘中心不吻合，或存在过孔、圆弧')
    return ends


def plan(snapshot, net, straighten):
    geo, native = snapshot['geometry'], snapshot['native_rules']
    scope = default_scope(native, snapshot)
    check(scope and not any(scope.values()) and native['copper_layer_ids'] == [1, 2]
          and geo['pours'] == [] and geo['filled_copper_primitive_count'] == 0,
          '仅处理无铺铜、无专用规则的双层板')
    check(snapshot['schematic_pins'] == {r: c['pins'] for r, c in snapshot['components'].items()},
          '原理图与 PCB 针网不一致')
    report = closure(snapshot)
    check(not report['issues'] and report['counts']['ratlines'] == report['counts']['schematic'] == 0,
          '原理图、飞线或检查状态未通过')
    traces = {t['id']: t for t in geo['net_lines']}
    target = [t for t in traces.values() if t['net'] == net]
    check(net.strip() and target and len(traces) == len(geo['net_lines'])
          and len({(t['layer_id'], t['width_mm']) for t in target}) == 1
          and target[0]['layer_id'] in (1, 2) and target[0]['width_mm'] > 0,
          '目标网络不存在，或线宽、图层、标识不唯一')
    start, end = endpoints(target, geo['route_junction_exclusions'])
    if straighten:
        check(report['status'] == 'pass' and len(target) > 1 and math.dist(start, end) >= MIN_SEGMENT,
              '合并碎线需要原生检查通过、多个同宽线段及足够长度')
        dx, dy = (abs(a - b) for a, b in zip(start, end))
        check(min(dx, dy) == 0 or abs(dx - dy) < 0.000002, '端点无法水平、垂直或 45° 直连')
        return target, [start, end]

    check(len(target) == 1, '绕障需要一条独立直线')
    main = target[0]
    obstacles = []
    for row in geo['pcb_violations']:
        ids = {row.get('obj1'), row.get('obj2')}
        check(row.get('errorType') == 'Safe Spacing' and row.get('layerIds') == [main['layer_id']]
              and row.get('obj1Type') == row.get('obj2Type') == 'Track'
              and len(ids) == 2 and main['id'] in ids and ids <= traces.keys(),
              '存在目标走线之外的告警或无法定位的对象')
        other = traces[(ids - {main['id']}).pop()]
        check(other['layer_id'] == main['layer_id'] and other['net'] != net, '无法确认同层异网障碍')
        obstacles.append(other)
    _, matrix_row, i = track_settings(native['config'])
    check(matrix_row[i] > 0, '缺少有效间距')
    return target, bypass(start, end, obstacles, main['width_mm'], matrix_row[i])


def record_changes(pcb, board_id, target, points):
    """Append only LINE records to the final PCB document. Preserve every original byte."""
    data = pcb.read_bytes()
    check(data.endswith((b'|\n', b'|', b'}')), '不支持的记录结束符')
    bodies, selected = {}, {t['id'] for t in target}
    ticket = 0
    active = found = False
    for line in data.splitlines():
        head, raw = line.decode('utf-8').removesuffix('|').split('||', 1)
        header = json.loads(head)
        if header['type'] == 'DOCHEAD':
            doc = json.loads(raw)
            active = doc['docType'] == 'PCB' and doc['uuid'] == board_id
            check(not found, '目标 PCB 须为唯一且位于末尾的完整文档')
            found = active
        elif active:
            key = header['id']
            check(header.keys() == {'type', 'ticket', 'id'} and type(header['ticket']) is int,
                  '不支持协同或撤销状态')
            ticket = max(ticket, header['ticket'])
            if key in selected:
                check(key not in bodies and header['type'] == 'LINE' and raw, '走线记录缺失或有历史重写')
            bodies[key] = json.loads(raw) if raw else {}
    check(active and selected <= bodies.keys(), '未找到待修图元')
    first = target[0]
    layer = bodies[f'["LAYER",{first["layer_id"]}]']
    net = bodies[json.dumps(['NET', first['net']], ensure_ascii=False, separators=(',', ':'))]
    check(layer['locked'] is False and layer['use'] and net and not net.get('differentialName')
          and not net.get('equalLengthGroupName'), '图层不可写或网络有差分、等长约束')
    raw_points = {}
    for trace in target:
        body = bodies[trace['id']]
        check(body['locked'] is False and body['groupId'] == 0 and not body.get('partitionId')
              and body['netName'] == trace['net'] and body['layerId'] == trace['layer_id']
              and abs(body['width'] * MIL - trace['width_mm']) < 0.000001, '图元被锁定、分组或读回不一致')
        for side in ('start', 'end'):
            raw = body[side + 'X'], body[side + 'Y']
            xy = tuple(trace[side + '_mm'])
            check(math.dist(xy, [n * MIL for n in raw]) < 0.000002, '走线坐标与快照不一致')
            raw_points[xy] = raw
    vertices = [raw_points[points[0]], *[(x / MIL, y / MIL) for x, y in points[1:-1]], raw_points[points[-1]]]
    updates = {t['id']: None for t in target[1:]}
    expected = {}
    for i, (a, b) in enumerate(zip(vertices, vertices[1:])):
        key = uuid.uuid4().hex[:16] if i else first['id']
        check(not i or key not in bodies and key not in updates, '生成的图元 ID 冲突')
        updates[key] = dict(bodies[first['id']], startX=a[0], startY=a[1], endX=b[0], endY=b[1])
        expected[key] = dict(first, id=key, start_mm=points[i], end_mm=points[i + 1])

    def dump(item):
        return json.dumps(item, separators=(',', ':'), ensure_ascii=False, allow_nan=False) if item else ''

    with pcb.open('ab') as stream:
        if data.endswith(b'}'):
            stream.write(b'|')
        if not data.endswith(b'\n'):
            stream.write(b'\n')
        for key, value in updates.items():
            ticket += 1
            line = dump(dict(type='LINE', ticket=ticket, id=key)) + '||' + dump(value) + '|\n'
            stream.write(line.encode('utf-8'))
    return expected


def format_issues(binary, pcb):
    result = run_cli(binary, 'format', 'validate', '--file', str(pcb), '--max-problems', '1000')
    errors = [p for p in result['problems'] if p['severity'] == 'error']
    check(len(errors) == result['summary']['error'] and all(p['type'] in ('CANVAS', 'PART', 'PREFERENCE', 'PRIMITIVE')
          and p['code'] in ('SCHEMA_REQUIRED', 'TYPE_NOT_IN_DOC') for p in errors), '存在未核实的格式问题')
    return Counter(tuple(p.get(k) for k in ('docUuid', 'id', 'type', 'code', 'field', 'message')) for p in errors)


def verify(before, current, target, expected):
    for key in ('components', 'schematic_pins', 'silkscreen'):
        check(current[key] == before[key], '器件、针网或丝印发生意外变化')
    old, new = before['geometry'], current['geometry']
    for key in ('via_sizes', 'pours', 'filled_copper_primitive_count', 'route_junction_exclusions'):
        check(old[key] == new[key], '过孔、铺铜、焊盘或圆弧有变化')
    removed = {t['id'] for t in target}
    unchanged = {t['id']: t for t in old['net_lines'] if t['id'] not in removed}
    actual = {t['id']: t for t in new['net_lines']}
    check(len(actual) == len(new['net_lines']) and actual.keys() == unchanged.keys() | expected.keys()
          and all(actual[k] == v for k, v in unchanged.items())
          and new['line_primitive_count'] == old['line_primitive_count'] - len(target) + len(expected),
          '走线改动超出授权范围')
    for key, proposed in expected.items():
        check(all(actual[key][k] == proposed[k] for k in ('net', 'layer_id', 'width_mm'))
              and all(math.dist(actual[key][k], proposed[k]) < 0.000005 for k in ('start_mm', 'end_mm')),
              '重开后线宽、坐标、层或网络与计划不一致')


def repair(binary, index, output, net, straighten=False):
    check(not os.path.lexists(output) and not output.resolve().is_relative_to(index.parent),
          '输出必须是工程之外的全新目录')
    validate_project(index)
    root = index.parent
    original = design_digest(root)
    design = {}
    for file in root.rglob('*'):
        suffix = file.suffix.lower()
        if suffix in {'.eprj3', '.esch2', '.epcb2', '.ecfg', '.evar'}:
            check(file.is_file() and suffix not in design, '目录内有多份设计或无法确认的设计文件')
            design[suffix] = file
    check(original and design['.eprj3'] == index and all(design[k].parent == design['.esch2'].parent
          for k in ('.ecfg', '.evar') if k in design), '无法识别唯一的单板工程')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='trial-', dir=output.parent) as temp:
        candidate = Path(temp) / 'project'
        for source in design.values():
            dest = candidate / source.relative_to(root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest, follow_symlinks=False)
        validate_project(candidate / index.name)
        check(design_digest(candidate) == original, '基线已发生变动')
        before = extract(binary, candidate / index.name)
        check(original == before['capture']['design_sha256'], '读取期间工程有变动')
        target, points = plan(before, net, straighten)
        pcb = candidate / design['.epcb2'].relative_to(root)
        errors = format_issues(binary, pcb)
        expected = record_changes(pcb, before['native_rules']['pcb_id'], target, points)
        check(errors == format_issues(binary, pcb), '格式校验出现新增或变化的问题')
        digest = design_digest(candidate)
        current = extract(binary, candidate / index.name)
        reopened = extract(binary, candidate / index.name)
        report = closure(current, before, reopened)
        for capture in (current, reopened):
            check(digest == capture['capture']['design_sha256'], '复核时工程版本不一致')
            verify(before, capture, target, expected)
        check(design_digest(index.parent) == original and design_digest(candidate) == digest, '验收期间工程变化')
        report['repair'] = {'net': net, 'action': 'straighten' if straighten else 'bypass',
                            'points_mm': points, 'before_segments': len(target), 'after_segments': len(expected),
                            'unchanged_legacy_format_errors': sum(errors.values()), 'input_sha256': original,
                            'candidate_sha256': digest, 'accepted': report['status'] == 'pass'}
        output.mkdir()
        for name, value in [('before', before), ('after', current), ('reopened', reopened), ('report', report)]:
            (output / (name + '.json')).write_text(json.dumps(value, indent=2, ensure_ascii=False,
                                                               allow_nan=False) + '\n', encoding='utf-8')
        if report['repair']['accepted']:
            candidate.rename(output / 'project')
        return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--net', required=True)
    parser.add_argument('--straighten', action='store_true', help='确认无需等长、调谐或绕行后才可拉直')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--cli')
    args = parser.parse_args()
    try:
        result = repair(cli_binary(args.cli), project_file(args.project), args.output_dir, args.net, args.straighten)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.exit(f'未交付副本：{error}')
    print(result['status'], result['repair'], args.output_dir)
    sys.exit({'pass': 0, 'fail': 1, 'needs_review': 3}[result['status']])
