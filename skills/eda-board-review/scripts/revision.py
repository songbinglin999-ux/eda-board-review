"""Compare a released build with a proposed PCB, assembly variant and buying plan."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

from review import InputError, load, mapping, name, number, pin_map, side
from revision_supply import audit_supply
from revision_variant import audit_variant


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def refs(values, key):
    if not isinstance(values, list) or len({name(v, key) for v in values}) != len(values):
        raise InputError(f'{key} 应为无重复的数组')
    return set(values)


def read_build(snapshot, spec, label, issue):
    mapping(spec, label, ('id', 'source', 'design_sha256', 'parts', 'non_bom', 'dnp'))
    name(spec.get('id'), label + '.id')
    if type(mapping(snapshot, label).get('schema')) is not int or snapshot['schema'] != 1:
        raise InputError('仅支持 schema 1 快照')
    board = mapping(snapshot.get('components'), label + '.components')
    parts = mapping(spec.get('parts'), label + '.parts')
    if not board or not parts:
        raise InputError('两版均须有 PCB 器件和装配选料')
    expected = spec.get('design_sha256')
    actual = mapping(snapshot.get('capture', {}), 'capture').get('design_sha256')
    if not expected or not actual or not spec.get('source'):
        issue('build_evidence', [], label + ' 缺少装配版来源或板文件摘要')
    if expected and actual and expected != actual:
        issue('wrong_snapshot', [], label + ' 与指定板文件摘要不一致', 'fail')
    for field in ('source', 'design_sha256'):
        if spec.get(field) is not None:
            name(spec[field], label + '.' + field)
    if actual and not re.fullmatch('[0-9a-f]{64}', name(actual, 'design_sha256')):
        raise InputError('板文件摘要格式无效')
    excluded = refs(spec.get('non_bom', []), 'non_bom')
    dnp = refs(spec.get('dnp', []), 'dnp')
    if excluded & parts.keys() or not dnp <= parts.keys():
        raise InputError('非物料对象与装配位重叠或空贴位号不在设计清单')
    if 'dnp' not in spec:
        issue('variant_unknown', [], label + ' 未确认空贴范围')
    mismatch = (parts.keys() | excluded) ^ board.keys()
    if mismatch:
        issue('coverage', mismatch, label + ' 清单和 PCB 覆盖不一致', 'fail')
    fitted, missing = {}, []
    for ref, part in parts.items():
        name(ref, '位号')
        mapping(part, ref, ('mpn', 'design_mpn', 'footprint', 'mount'))
        if part.get('mount') not in ('smd', 'tht'):
            raise InputError(f'{ref} 需明确 smd 或 tht')
        for field in ('mpn', 'design_mpn', 'footprint'):
            if part.get(field) is not None:
                name(part[field], ref + '.' + field)
        if ref not in dnp:
            if part.get('mpn'):
                fitted[ref] = part['mpn']
            else:
                missing.append(ref)
    if missing:
        issue('mpn_unknown', missing, label + ' 实装料号未知，采购统计不完整')
    incomplete = []
    for ref, obj in board.items():
        mapping(obj, name(ref, '位号'))
        for key in ('x_mm', 'y_mm', 'rotation_deg'):
            if obj.get(key) is not None:
                number(obj[key], key)
        if obj.get('side') is not None:
            side(obj['side'], ref)
        if obj.get('pins') is not None:
            pin_map(obj['pins'], ref)
        pads = obj.get('pads')
        if pads is not None:
            if not isinstance(pads, list):
                raise InputError(f'{ref}.pads 应为数组')
            for pad in pads:
                name(mapping(pad, ref).get('pin'), ref + '.pin')
                for key in ('x_mm', 'y_mm'):
                    number(pad.get(key), ref + '.' + key)
            if obj.get('pins') is not None and set(obj['pins']) != {p['pin'] for p in pads}:
                issue('pad_pin_conflict', [ref], label + ' 针号与实体焊盘编号不一致', 'fail')
            if (parts.get(ref, {}).get('mount') == 'tht' and pads and obj.get('holes') == []
                    and all(p.get('through_hole') is False for p in pads)):
                issue('mount_conflict', [ref], label + ' 标为插件但板上仅有表贴焊盘且无安装孔', 'fail')
        if ref in parts and (not pads or not obj.get('pins') or None in (obj.get('x_mm'), obj.get('y_mm'),
                obj.get('side'), obj.get('rotation_deg')) or None in obj['pins'].values()
                or not footprint(obj, parts[ref])):
            incomplete.append(ref)
        if obj.get('footprint') and parts.get(ref, {}).get('footprint') and (
                obj['footprint'] != parts[ref]['footprint']):
            issue('footprint_conflict', [ref], label + ' 清单封装与板图不一致', 'fail')
    if incomplete:
        issue('geometry_unknown', incomplete, label + ' 焊盘、针网、坐标、封装或装配方向不完整')
    return board, parts, fitted, parts.keys() - dnp


def footprint(obj, part):
    return obj.get('footprint') or part.get('footprint') or obj.get('footprint_uuid')


def geometry(obj, part):
    holes = obj.get('holes')
    if holes is not None:
        if not isinstance(holes, list):
            raise InputError('holes 应为数组')
        holes = sorted(holes, key=digest)
    else:
        # Legacy and native snapshots expose numbered pad drilling only.
        holes = sorted([(p.get('pin'), p.get('x_mm'), p.get('y_mm'), p.get('drill_mm'))
                        for p in (obj.get('pads') or []) if mapping(p, 'pad').get('through_hole')],
                       key=digest)
    angle = obj.get('rotation_deg')
    # Relative centres retain duplicate pin numbers, including shell pads.
    layout = []
    if obj.get('x_mm') is not None and obj.get('y_mm') is not None:
        layout = sorted((p['pin'], round(p['x_mm'] - obj['x_mm'], 6), round(p['y_mm'] - obj['y_mm'], 6))
                        for p in obj.get('pads') or [])
    return dict(side=obj.get('side'), rotation_deg=None if angle is None else angle % 360,
                position_mm=[obj.get('x_mm'), obj.get('y_mm')], footprint=footprint(obj, part),
                mount=part.get('mount'), holes=holes, pad_layout=layout)


def compare(old, new, a, b, fitted_a, fitted_b, issue):
    changes = defaultdict(dict)
    for ref in sorted((old.keys() ^ new.keys()) - (a.keys() | b.keys())):
        changes['non_bom'][ref] = [ref in old, ref in new]
    for ref in sorted(old.keys() & new.keys()):
        left, right = geometry(old[ref], a.get(ref, {})), geometry(new[ref], b.get(ref, {}))
        for key in left:
            if left[key] != right[key]:
                changes[key][ref] = [left[key], right[key]]
        x, y = old[ref].get('pins') or {}, new[ref].get('pins') or {}
        for pin in sorted(x.keys() | y.keys()):
            if pin not in x or pin not in y or x[pin] != y[pin]:
                changes['pins'].setdefault(ref, {})[pin] = [x.get(pin), y.get(pin)]
    for ref in sorted(a.keys() | b.keys()):
        if ref not in a or ref not in b:
            changes['added' if ref in b else 'removed'][ref] = (b if ref in b else a)[ref]
            continue
        if (ref in fitted_a) != (ref in fitted_b):
            changes['fitted'][ref] = [ref in fitted_a, ref in fitted_b]
        old_mpn, new_mpn = a[ref].get('mpn'), b[ref].get('mpn')
        if not old_mpn or not new_mpn or old_mpn == new_mpn:
            continue
        original = a[ref].get('design_mpn')
        if not original:
            issue('previous_selection', [ref], '缺旧版设计料号，不能判断是否撤销上批替代')
        kind = 'restored' if original == new_mpn else 'changed' if original else 'unclassified'
        changes[kind][ref] = [old_mpn, new_mpn]
    return changes


def check_interfaces(rules, old, new, fitted, changes, issue):
    for ref, rule in mapping(rules, 'interfaces').items():
        mapping(rule, ref, ('source', 'pins', 'old_contact', 'new_contact', 'expected_contact',
                            'entry_zero_deg', 'expected_entry_deg'))
        if ref not in new or ref not in fitted:
            issue('interface_missing', [ref], '要求的接口不在新版 PCB 或本次实装范围', 'fail')
            continue
        if not rule.get('source'):
            issue('interface_source', [ref], '缺少线端定义、手册或装配依据')
        else:
            name(rule['source'], ref)
        pins = rule.get('pins', {})
        pin_map(pins, ref)
        for pin, net in pins.items():
            actual = (new[ref].get('pins') or {}).get(pin)
            if new[ref].get('pins') and pin not in new[ref]['pins']:
                issue('wire_missing', [ref], f'要求的 {pin} 脚在针表中缺失', 'fail')
            elif not net or actual is None:
                issue('wire_unknown', [ref], f'{pin} 脚缺少接线依据')
            elif actual != net:
                issue('wire_mismatch', [ref], f'{pin} 脚要求 {net}，实测 {actual}', 'fail')
        if any(k.endswith('_contact') for k in rule):
            previous, current, wanted = (rule.get(k + '_contact') for k in ('old', 'new', 'expected'))
            if any(c is not None and c not in ('upper', 'lower') for c in (previous, current, wanted)):
                raise InputError('接触面仅支持 upper、lower 或 null')
            if previous and current and previous != current:
                changes['contact'][ref] = [previous, current]
            if not current or not wanted or (ref in old and not previous):
                issue('contact_unknown', [ref], '需核对排线金手指、观察面与接触方向')
            if current and wanted and current != wanted:
                issue('contact_mismatch', [ref], f'要求 {wanted}，选型 {current}', 'fail')
        if 'expected_entry_deg' in rule or 'entry_zero_deg' in rule:
            zero, wanted = rule.get('entry_zero_deg'), rule.get('expected_entry_deg')
            rotation = new[ref].get('rotation_deg')
            if None in (zero, wanted, rotation) or new[ref].get('side') != 'top':
                issue('entry_unknown', [ref], '入口参数缺失或需复核底面镜像')
            elif abs((number(zero, ref) + rotation - number(wanted, ref) + 180) % 360 - 180) > 1e-6:
                issue('entry_mismatch', [ref], '顶视进线方向与要求不符', 'fail')


def audit(before, after, plan, base=Path('.')):
    mapping(plan, 'plan', ('schema', 'before', 'after', 'last_build', 'smd_sides', 'interfaces',
                           'files', 'supply', 'signoff'))
    if type(plan.get('schema')) is not int or plan['schema'] != 1:
        raise InputError('仅支持 schema 1 改版清单')
    issues = []

    def issue(code, affected, detail, status='needs_review'):
        issues.append(dict(code=code, refs=sorted(affected), detail=detail, status=status))

    old, a, ma, fa = read_build(before, plan.get('before'), 'before', issue)
    new, b, mb, fb = read_build(after, plan.get('after'), 'after', issue)
    lock = mapping(plan.get('last_build', {}), 'last_build', ('id', 'design_sha256', 'source', 'selection_sha256'))
    selection = digest([a, sorted(fa)])
    expected = dict(id=plan['before']['id'], design_sha256=plan['before'].get('design_sha256'),
                    selection_sha256=selection)
    for key, value in lock.items():
        name(value, 'last_build.' + key)
    if not all(lock.get(k) for k in (*expected, 'source')):
        issue('baseline_unknown', [], '未锁定上次投板、实际选料和采购依据')
    if any(lock.get(k) and lock[k] != v for k, v in expected.items()):
        issue('wrong_baseline', [], '对照版本、板文件或选料与上次生产记录不一致', 'fail')
    changes = compare(old, new, a, b, fa, fb, issue)
    check_interfaces(plan.get('interfaces', {}), old, new, fb, changes, issue)
    allowed = refs(plan.get('smd_sides', []), 'smd_sides')
    for layer in allowed:
        side(layer, 'smd_sides')
    if not allowed:
        issue('process_unknown', [], '未确认允许回流面')
    process = {}
    for label, board, parts, fitted in [('before', old, a, fa), ('after', new, b, fb)]:
        smd = {ref: board.get(ref, {}).get('side') for ref in fitted if parts[ref]['mount'] == 'smd'}
        process[label] = dict(top=list(smd.values()).count('top'), bottom=list(smd.values()).count('bottom'),
                              tht=len(fitted) - len(smd))
        if label == 'after' and allowed:
            unexpected = [r for r, layer in smd.items() if layer and layer not in allowed]
            if unexpected:
                issue('smd_side', unexpected, '实装贴片超出允许回流面', 'fail')

    files = {k: base / name(v, k) for k, v in mapping(plan.get('files', {}), 'files').items()}
    pose = ('side', 'x_mm', 'y_mm', 'rotation_deg')
    target = {r: dict(part, **{k: new.get(r, {}).get(k) for k in pose}) for r, part in b.items()}
    supply = audit_supply(ma, mb, plan.get('supply'))
    if len(mb) != len(fb):
        supply['totals'] = None
    if any(p['side'] is None for p in target.values()):
        variant = dict(status='needs_review', issues=[dict(code='variant_unknown', refs=[],
                       status='needs_review', detail='新版缺少装配面，无法核对变体')])
    else:
        variant = audit_variant(target, fb, files)
    issues.extend(supply['issues'] + variant['issues'])

    # Bind human decisions to this exact scope; they cannot waive observed mismatches.
    hashes = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items() if p.is_file()}
    scope = digest([before, after, {k: v for k, v in plan.items() if k != 'signoff'}, hashes])
    gates = {'assembly': '核对生产包版次、贴装方向、工艺与空贴变体',
             'mechanical': '核对板框、外壳、固定孔、插拔与工具空间',
             'bench': '首件通电、接口功能与空贴固件须独立验证'}
    for key, detail in [('pins', '逐脚复核针序、极性及断电线束实测'),
                        ('pad_layout', '核对焊盘相对位置与观察面'),
                        ('mount', '复核贴片与插件工序变化'), ('side', '复核器件换面'),
                        ('rotation_deg', '复核器件旋转'), ('holes', '核对孔位、槽与固定脚'),
                        ('contact', '复核触点方向、排线插入与导通')]:
        if changes.get(key):
            gates[key] = detail
    material = set().union(*(changes.get(k, {}) for k in
                             ('added', 'removed', 'changed', 'restored', 'unclassified', 'fitted')))
    if material:
        gates['material'] = '逐位确认换料理由、旧料复用和替代资格'
    connectors = set(plan.get('interfaces', {})) | {r for r in fb if b[r]['mount'] == 'tht'
        or re.match(r'^(J|P|CN|CON|USB|FPC|FFC|HDR|TB)\d', r.upper())}
    if connectors:
        gates['harness'] = '逐口复核观察面、进线方向、针序、接触面及实物线束'
    signoff = mapping(plan.get('signoff', {}), 'signoff', ('scope', 'records'))
    records = mapping(signoff.get('records', {}), 'records')
    if records and signoff.get('scope') != scope:
        issue('stale_signoff', [], '版本、文件或核对范围有变，原结论不适用')
        records = {}
    mapping(records, 'records', gates)
    for key, detail in gates.items():
        if key in ('material', 'harness', 'pins', 'contact'):
            affected = {'material': material, 'harness': connectors}.get(key, changes.get(key, {}))
            per_ref = mapping(records.get(key, {}), key, affected)
            for ref, evidence in per_ref.items():
                name(evidence, ref)
            remaining = set(affected) - per_ref.keys()
            if remaining:
                issue('review_' + key, remaining, detail)
        elif key not in records:
            issue('review_' + key, changes.get(key, {}), detail)
        else:
            name(records[key], key)
    same = {r for r in ma.keys() & mb.keys() if ma[r] == mb[r]}
    counts = Counter(i['status'] for i in issues)
    status = 'fail' if counts['fail'] else 'needs_review' if issues else 'pass'
    summary = dict(before=len(fa), after=len(fb), same=len(same),
                   same_mpn_flipped=len(same.intersection(changes.get('side', {}))),
                   changes={k: len(v) for k, v in changes.items()}, fail=counts['fail'],
                   needs_review=counts['needs_review'])
    return dict(schema=1, status=status, summary=summary, baseline=expected, scope=scope,
                hold=status != 'pass', interfaces=plan.get('interfaces', {}), last_build=lock,
                target=plan['after']['id'], files=hashes, process=process, changes=changes,
                issues=issues, supply=supply, variant=variant, gates=gates, records=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('before', 'after', 'plan'):
        parser.add_argument(key, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        report = audit(load(args.before), load(args.after), load(args.plan), args.plan.resolve().parent)
        data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True)
        with args.output.open('x', encoding='utf-8') as out:
            out.write(data + '\n')
    except (ValueError, OSError, OverflowError, RecursionError, csv.Error) as exc:
        print(f'改版核验输入或输出错误：{exc}', file=sys.stderr)
        return 2
    print(report['status'], report['summary'], args.output)
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
