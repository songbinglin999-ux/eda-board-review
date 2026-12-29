"""Check independent pin and harness definitions across two or more board snapshots."""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote

from review import InputError, load, mapping, name, number, review


def key(*parts):
    return '/'.join(quote(p, safe='') for p in parts)


def board_checks(board, spec, snapshot, pins, checks):
    mapping(spec, board, ('components', 'roles', 'i2c'))
    roles = mapping(spec.get('roles', {}), board + '.roles')
    for net, role in roles.items():
        name(net, board + ' 网络')
        if role is not None:
            name(role, board + ' 信号角色')
    components = {}
    for ref, rule in mapping(spec.get('components'), board + '.components').items():
        mapping(rule, ref, ('pins', 'mounting', 'pin_layout', 'orientation'))
        if not mapping(rule.get('pins'), ref + '.pins'):
            raise InputError(f'{board}.{ref} 需要针网定义')
        components[ref] = {'mounting': {}, 'pin_layout': {}, **rule}
    result = review(snapshot, dict(schema=1, components=components))
    for row in result['checks']:
        if row['kind'] == 'drc':
            continue  # Run whole-board closure separately, including ratlines and reopen.
        ref = row['ref']
        part = snapshot['components'].get(ref, {})
        location = dict(board=board, ref=ref)
        if row['kind'] == 'pin':
            pin = row['pin']
            net = row['expected']
            if net is not None:
                name(net, '针脚网络')
            pads = [p for p in part.get('pads') or [] if p['pin'] == pin]
            if len(pads) == 1:
                part = pads[0]
            location.update(pin=pin, net=net, role=roles.get(net))
        if part.get('x_mm') is not None and part.get('y_mm') is not None:
            location['position_mm'] = [part['x_mm'], part['y_mm']]
        if row['kind'] == 'pin':
            pins[board, ref, pin] = dict(location, actual=row['actual'], status=row['status'])
        checks.append(dict(row, **location, id=key('board', board) + '/' + row['id'],
                           message=f"{board}.{ref} {row['evidence']}"))
    for ref, rule in components.items():
        layout = rule['pin_layout']
        located = {layout.get('anchor_pin'), *(layout.get('offsets_mm') or {})}
        part = snapshot['components'].get(ref, {})
        pads = {p['pin'] for p in part.get('pads') or []}
        schematic = (snapshot.get('schematic_pins') or {}).get(ref) or {}
        observed = pads | set(part.get('pins') or {}) | set(schematic)
        extra = sorted(observed - rule['pins'].keys())
        missing = sorted(rule['pins'].keys() - located)
        if missing or extra:
            checks.append(dict(id=key('coverage', board, ref), board=board, ref=ref,
                               status='needs_review', message=f'{board}.{ref} 缺针位 {missing}，未定义用途 {extra}'))


def wire_checks(wires, pins, checks, source):
    used, edges = defaultdict(list), defaultdict(list)
    for wire, ends in mapping(wires, 'wires').items():
        name(wire, '线号')
        if not isinstance(ends, list) or len(ends) != 2:
            raise InputError(f'{wire} 必须有两端')
        points, labels = [], []
        for endpoint in ends:
            if endpoint is None:
                points.append(None)
                labels.append('未知针位')
                continue
            if not isinstance(endpoint, list) or len(endpoint) != 3:
                raise InputError(f'{wire} 端点应为 [板号, 位号, 针号]')
            point = tuple(name(s, wire) for s in endpoint)
            used[point].append(wire)
            info = pins.get(point)
            points.append(info)
            labels.append('.'.join(point) + (f" ({info['net']} / {info['role']})" if info else ' 未定义'))
        left, right = points
        if not source or None in ends:
            state, reason = 'needs_review', '缺接线依据或针号，按线号核对两端'
        elif not left or not right or left['board'] == right['board']:
            state, reason = 'fail', '端点未定义或两端属于同一板'
        elif not left['role'] or not right['role']:
            state, reason = 'needs_review', '缺跨板信号角色'
        elif left['role'] != right['role']:
            state, reason = 'fail', '信号角色冲突'
        elif any(p['status'] != 'pass' for p in points):
            state, reason = 'needs_review', '先核实两端原理图和 PCB 针网'
        else:
            state, reason = 'pass', '两端针网与约定信号相符'
            edges[left['role']].append((left['board'], right['board']))
        checks.append(dict(id=key('wire', wire), status=state, ends=points, terminals=ends,
                           message=f"{wire} {' → '.join(labels)}，{reason}"))
    for pin, info in pins.items():
        if len(used[pin]) != 1:
            duplicate = bool(used[pin])
            checks.append(dict(info, id=key('terminal', *pin),
                               status='fail' if duplicate and source else 'needs_review',
                               message='.'.join(pin) + (f' 重复接线 {used[pin]}' if duplicate else ' 缺线序记录')))
    return edges


def connected(members, links):
    seen = {members[0]}
    neighbors = defaultdict(set)
    for a, b in links:
        if a in members and b in members:
            neighbors[a].add(b)
            neighbors[b].add(a)
    pending = list(seen)
    while pending:
        for board in neighbors[pending.pop()] - seen:
            seen.add(board)
            pending.append(board)
    return seen == set(members)


def i2c_checks(config, boards, edges, checks):
    mapping(config, 'i2c', ('source', 'min_ohm', 'max_ohm', 'assemblies'))
    setups = mapping(config.get('assemblies'), 'i2c.assemblies')
    if not setups:
        raise InputError('i2c 至少需要一个装配组合')
    low, high = config.get('min_ohm'), config.get('max_ohm')
    if low is not None and high is not None and not 0 < number(low, 'min_ohm') <= number(high, 'max_ohm'):
        raise InputError('上拉电阻范围无效')
    if config.get('source') is not None:
        name(config['source'], 'i2c.source')
    for label, members in setups.items():
        name(label, '装配组合')
        if (not isinstance(members, list) or len(members) < 2 or
                any(not isinstance(b, str) or b not in boards for b in members) or len(set(members)) != len(members)):
            raise InputError(f'{label} 需要至少两个有效且不同的板号')
        prefix = key('i2c', label)
        # Board-level traversal is valid only when each participant has one net per role.
        missing = [role for role in ('SDA', 'SCL', 'GND')
                   if any(list(boards[b]['roles'].values()).count(role) != 1 for b in members)
                   or not connected(members, edges[role])]
        if missing or not config.get('source'):
            checks.append(dict(id=prefix, status='needs_review',
                               message=f'{label} 缺预算依据或无法证明这些信号直连 {missing}'))
            continue
        for signal in ('addresses', 'SDA', 'SCL'):
            values, unknown = [], []
            for b in members:
                local = mapping(boards[b].get('i2c', {}), b + '.i2c', ('addresses', 'SDA', 'SCL'))
                entries = local.get(signal)
                if entries is None:
                    unknown.append(b)
                elif not isinstance(entries, list):
                    raise InputError(f'{b}.{signal} 需要数组')
                else:
                    values.extend(entries)
            row = dict(id=prefix + '/' + signal, status='pass', source=config['source'],
                       inputs={b: boards[b].get('i2c', {}).get(signal) for b in members})
            if signal == 'addresses':
                if any(type(v) is not int or not 0 <= v <= 127 for v in values):
                    raise InputError('地址应为 7 位无符号整数')
                conflicts = [hex(v) for v, n in Counter(values).items() if n > 1]
                row['message'] = f'{label} 重复地址 {conflicts}'
                if conflicts:
                    row['status'] = 'fail'
            else:
                if any(number(v, signal) <= 0 for v in values):
                    raise InputError('每个上拉电阻必须为正数')
                equivalent = 1 / sum(1 / Fraction(str(v)) for v in values) if values else None
                row['equivalent_ohm'] = float(equivalent) if values else None
                row['message'] = f"{label} {signal} 并联值 {row['equivalent_ohm']} Ω，要求 [{low}, {high}] Ω"
                if low is None or high is None:
                    unknown.append('允许范围')
                elif not unknown and (not values or not Fraction(str(low)) <= equivalent <= Fraction(str(high))):
                    row['status'] = 'fail'
            if unknown:
                row['message'] += f'，缺 {signal} 数据 {unknown}'
                if row['status'] == 'pass':
                    row['status'] = 'needs_review'
            checks.append(row)


def check(spec, snapshots):
    mapping(spec, 'harness', ('schema', 'source', 'boards', 'wires', 'i2c'))
    boards = mapping(spec.get('boards'), 'boards')
    if type(spec.get('schema')) is not int or spec['schema'] != 1 or len(boards) < 2 or boards.keys() != snapshots.keys():
        raise InputError('需要 schema 1 且至少两个板号，须与所有快照一一对应')
    source = spec.get('source')
    if source is not None:
        name(source, 'source')
    pins, checks = {}, []
    for board, rule in boards.items():
        board_checks(name(board, '板号'), rule, snapshots[board], pins, checks)
        if 'i2c' in rule and 'i2c' not in spec:
            raise InputError('给出了板级 I²C 参数，缺少组合与预算约束')
    edges = wire_checks(spec.get('wires', {}), pins, checks, source)
    if 'i2c' in spec:
        if any(c['status'] != 'pass' for c in checks):
            checks.append(dict(id='i2c', status='needs_review', message='先确认装配、针网和线序，再核算总线'))
        else:
            i2c_checks(spec['i2c'], boards, edges, checks)
    counts = Counter(row['status'] for row in checks)
    status = 'fail' if counts['fail'] else 'needs_review' if counts['needs_review'] else 'pass'
    return dict(schema=1, status=status, summary=dict(counts), checks=checks, source=source,
                scope='指定接口与直连线束。I²C 仅核算给定组合、标称阻值与地址。各板 DRC 和实物另验。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('--board', nargs=2, action='append', required=True, metavar=('ID', 'SNAPSHOT'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        paths = {b: Path(path) for b, path in args.board}
        if len(paths) != len(args.board):
            raise InputError('板号不得重复')
        if args.output.resolve() in {p.resolve() for p in [args.spec, *paths.values()]}:
            raise InputError('输出与输入文件相同')
        report = check(load(args.spec), {b: load(p) for b, p in paths.items()})
        data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.output.parent, delete=False) as output:
            tmp = Path(output.name)
            try:
                output.write(data)
                output.close()
                os.replace(tmp, args.output)
            finally:
                tmp.unlink(missing_ok=True)
    except (ValueError, OSError, RecursionError, OverflowError) as exc:
        print(f'线束核验输入或输出错误：{exc}', file=sys.stderr)
        return 2
    print(f"{report['status']}  {report['summary']}  {args.output}")
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
