"""Group native DRC findings, compare batches, and check SCH, PCB and ratlines for zero."""
import argparse
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

from review import InputError, load, mapping


# Only fields actually captured by read_board.js. Waivers and the selected checks
# still need independent verification before release.
RULE_FIELDS = {'pcb_id': str, 'name': str, 'config': dict, 'net_rules': list,
               'net_pair_rules': dict, 'region_rules': list, 'net_classes': list, 'differential_pairs': list,
               'copper_layer_ids': list, 'stackup_materials': list, 'stackup_copper': dict}
DOMAINS = {'schematic': ('sch_count', 'schematic_violations'), 'pcb': ('pcb_count', 'pcb_violations')}


def nonnegative(value):
    return type(value) is int and value >= 0


def label(value):
    return value if isinstance(value, str) and value.strip() else ''


def group_finding(domain, raw):
    """Match object sets with multiplicity. Volatile list indices and positions are display-only."""
    item = raw if isinstance(raw, dict) else {}
    if domain == 'pcb':
        rule, kind = label(item.get('ruleName')), label(item.get('errorType'))
        objects = [item[k] for k in ('obj1', 'obj2') if label(item.get(k))]
        layers = item.get('layerIds')
        valid_layers = isinstance(layers, list) and all(type(n) is int for n in layers)
        layers = tuple(sorted(layers)) if valid_layers else ()
        identified = bool(label(item.get('obj1')) and rule and kind and valid_layers)
    else:
        rule, kind, layers = label(item.get('rule')), label(item.get('type')), ()
        parts = item.get('primitives')
        objects = []
        if isinstance(parts, list):
            for part in parts:
                if not isinstance(part, dict) or not label(part.get('primitiveId')):
                    objects = []
                    break
                objects.append((label(part.get('sheet')), part['primitiveId']))
        identified = bool(rule and kind and objects)
    group = (domain, kind, rule, layers)
    key = (*group, tuple(sorted(objects))) if identified else None
    return group, key


def inspect(snapshot):
    mapping(snapshot, 'snapshot')
    if type(snapshot.get('schema')) is not int or snapshot['schema'] != 1:
        raise InputError('需要 schema 1 工程快照')
    drc = mapping({} if snapshot.get('drc') is None else snapshot['drc'], 'drc')
    geo = mapping({} if snapshot.get('geometry') is None else snapshot['geometry'], 'geometry')
    counts, issues, batches = {}, [], defaultdict(list)
    identities, unmatched, complete = {}, {}, {}
    blocked = False
    for domain, (count_key, details_key) in DOMAINS.items():
        count, details = drc.get(count_key), geo.get(details_key)
        counts[domain] = count if nonnegative(count) else None
        rows = details if isinstance(details, list) else []
        complete[domain] = nonnegative(count) and isinstance(details, list) and count == len(rows)
        if not complete[domain]:
            issues.append(f'{domain}: 计数或完整明细缺失，或两者不一致')
        blocked |= bool(rows) or (nonnegative(count) and count > 0)
        identities[domain], unmatched[domain] = Counter(), Counter()
        for row in rows:
            group, key = group_finding(domain, row)
            batches[group].append(row)
            if key is None:
                unmatched[domain][group] += 1
            else:
                identities[domain][key] += 1
        if any(not kind or not rule for _, kind, rule, _ in unmatched[domain]):
            complete[domain] = False
            issues.append(f'{domain}: 存在未知的原生明细结构，请核对原始记录')
    if 'run' in drc:
        run = mapping(drc['run'], 'drc.run') if drc['run'] is not None else {}
        if (not nonnegative(run.get('pcb_failed_items')) or run['pcb_failed_items'] != 0
                or run.get('pcb_state') != ('passed' if counts['pcb'] == 0 else 'failed')):
            issues.append('pcb: 原生运行未完成或运行状态和明细不符')
            complete['pcb'] = False
        if run.get('sch_strict_pass') is not (counts['schematic'] == 0):
            issues.append('schematic: 原生严格检查未确认或布尔结论与明细不符')
            complete['schematic'] = False
    else:
        issues.append('缺少原生完成状态 drc.run，请重提快照')
        complete = dict.fromkeys(DOMAINS, False)
    ratlines = geo.get('ratlines')
    counts['ratlines'] = ratlines if nonnegative(ratlines) else None
    if counts['ratlines'] is None:
        issues.append('ratlines: 飞线数量不可核实')
    else:
        blocked |= ratlines > 0
    nets = {obj['id']: obj.get('net') for field in ('net_lines', 'via_sizes')
            for obj in geo.get(field) or [] if isinstance(obj, dict) and label(obj.get('id'))}
    groups = []
    for (d, k, rule, layers), rows in sorted(batches.items()):
        hits = Counter()
        for row in rows:
            _, key = group_finding(d, row)
            if key is not None:
                hits.update(set(key[-1]))
        shared = [{'object': obj, 'count': n, 'net': nets.get(obj) if d == 'pcb' else None}
                  for obj, n in sorted(hits.items(), key=lambda item: (-item[1], item[0])) if n > 1]
        groups.append({'domain': d, 'type': k, 'rule': rule, 'layers': list(layers),
                       'count': len(rows), 'shared_objects': shared, 'records': rows})
    status = 'fail' if blocked else 'needs_review' if issues else 'pass'
    return {'status': status, 'counts': counts, 'groups': groups, 'issues': issues}, identities, unmatched, complete


def context(before, after):
    old, new = [mapping({} if s.get('native_rules') is None else s['native_rules'], 'native_rules')
                for s in (before, after)]
    missing = []
    for field, kind in RULE_FIELDS.items():
        for snapshot in (old, new):
            value = snapshot.get(field)
            if (not isinstance(value, kind) or (kind is str and not value.strip()) or
                    (field in ('config', 'copper_layer_ids', 'stackup_materials', 'stackup_copper') and not value)):
                missing.append(field)
                break
    changed = [k for k in RULE_FIELDS if k not in missing and old[k] != new[k]]
    return {'status': 'needs_review' if missing or changed else 'comparable',
            'missing_fields': missing, 'changed_fields': changed}


def entries(counts):
    return [{'domain': domain, 'type': kind, 'rule': rule, 'layers': list(layers),
             'objects': list(objects), 'count': n}
            for (domain, kind, rule, layers, objects), n in sorted(counts.items())]


def spacing_delta(before, after):
    """Match repeated pairs by descending deficit, preserving raw editor units."""
    def groups(snapshot):
        result = defaultdict(list)
        for row in snapshot['geometry']['pcb_violations']:
            _, key = group_finding('pcb', row)
            actual, required = row.get('minDistance'), row.get('clearance')
            if 'spacing' not in key[1].lower() and 'clearance' not in row and 'minDistance' not in row:
                continue
            valid = all(type(v) in (int, float) and math.isfinite(v) for v in (actual, required))
            result[key].append((required - actual, actual, required) if valid else None)
        return result

    old, new = groups(before), groups(after)
    worse, uncertain = [], []
    for key in sorted(old.keys() & new.keys()):
        a, b = old[key], new[key]
        identity = entries({key: 1})[0]
        if (len(key[-1]) != 2 or None in a + b
                or len({r[2] for r in a + b}) != 1):
            uncertain.append(dict(identity, count=min(len(a), len(b))))
            continue
        for prev, now in zip(sorted(a, reverse=True), sorted(b, reverse=True)):
            if now[0] > prev[0] + 1e-9:
                worse.append(dict(identity, required=now[2], before_distance=prev[1],
                                  after_distance=now[1], before_deficit=prev[0], after_deficit=now[0]))
    return {'worsened': worse, 'unverified_spacing': uncertain, 'measurement_unit': 'native'}


def pin_changes(before, after):
    def pin_maps(snapshot):
        parts = mapping(snapshot.get('components', {}), 'components')
        return {'schematic': mapping(snapshot.get('schematic_pins', {}), 'schematic_pins'),
                'pcb': {ref: mapping(item, ref).get('pins') for ref, item in parts.items()}}

    old, new = pin_maps(before), pin_maps(after)
    changes = {}
    for domain in DOMAINS:
        a, b = old[domain], new[domain]
        if not a or not b or any(not isinstance(pins, dict) for pins in (*a.values(), *b.values())):
            changes[domain] = None
        else:
            changes[domain] = sorted(ref for ref in a.keys() | b.keys() if a.get(ref) != b.get(ref))
    return changes


def batch_report(current, baseline):
    report, after, unknown_after, complete_after = inspect(current)
    report = {'schema': 1, **report, 'native_zero': report['status'] == 'pass',
              'scope': '本轮原生计数、明细与飞线。投板还须确认检查范围、忽略项与订单工艺，另用 dfm_closure.py 核对 PCB 和 SMT 的红黄项。'}
    if baseline is None:
        return report
    old_report, before, unknown_before, complete_before = inspect(baseline)
    rules = context(baseline, current)
    delta = {}
    for d in DOMAINS:
        comparable = complete_before[d] and complete_after[d] and rules['status'] == 'comparable'
        diff = {'comparable': comparable and not unknown_before[d] and not unknown_after[d]}
        for side, unmatched in [('before', unknown_before[d]), ('after', unknown_after[d])]:
            diff['unmatched_' + side] = sum(unmatched.values())
            if unmatched:
                diff['unmatched_groups_' + side] = [
                    {'type': k, 'rule': rule, 'layers': list(layers), 'count': n}
                    for (_, k, rule, layers), n in sorted(unmatched.items())]
        if diff['comparable']:
            diff.update(disappeared=entries(before[d] - after[d]), remaining=entries(before[d] & after[d]),
                        new=entries(after[d] - before[d]))
            if d == 'pcb':
                diff.update(spacing_delta(baseline, current))
                if diff['worsened']:
                    report['issues'].append(f"pcb: 残留间距恶化 {len(diff['worsened'])} 条，拒收本批")
                if diff['unverified_spacing']:
                    report['issues'].append('pcb: 残留间距的图元、量测或阈值无法比较，请复核')
        delta[d] = diff
    report.update(baseline_counts=old_report['counts'], baseline_issues=old_report['issues'],
                  rule_context=rules, delta=delta, pin_changes=pin_changes(baseline, current))
    for domain, changed in report['pin_changes'].items():
        if changed is None:
            report['issues'].append(f'{domain}: 缺少可比较的针脚网络表')
        elif changed:
            report['issues'].append(f'{domain}: 针脚网络或位号有变化，请按接口要求确认')
    if report['status'] == 'pass' and (rules['status'] != 'comparable' or report['baseline_issues'] or report['issues']):
        report['status'] = 'needs_review'
    return report


def closure(current, baseline=None, reopened=None):
    report = batch_report(current, baseline)
    if reopened is None:
        report['scope'] += '本报告未验证独立重开。'
        return report
    check = batch_report(reopened, current)
    captures = [mapping(s.get('capture', {}), 'capture') for s in (current, reopened)]
    ids = [label(c.get('id')) for c in captures]
    digests = [label(c.get('design_sha256')) for c in captures]
    if not all(re.fullmatch('[0-9a-f]{32}', i) for i in ids) or ids[0] == ids[1]:
        check['issues'].append('缺少独立提取记录，需另开会话重提快照')
    if not re.fullmatch('[0-9a-f]{64}', digests[0]) or digests[0] != digests[1]:
        check['issues'].append('修后与重开的工程文件摘要缺失或不同')
    if check['issues'] and check['status'] == 'pass':
        check['status'] = 'needs_review'
    report['scope'] += '已纳入重开快照，详见 reopened。'
    report['reopened'] = check
    states = {report['status'], check['status']}
    report['status'] = 'fail' if 'fail' in states else 'needs_review' if 'needs_review' in states else 'pass'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--reopened', type=Path, help='另开会话重提同一修后工程的快照')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        for source in (args.snapshot, args.baseline, args.reopened):
            if source and args.output.exists() and args.output.samefile(source):
                raise InputError('输出路径与输入相同')
        report = closure(load(args.snapshot), mapping(load(args.baseline), 'baseline') if args.baseline else None,
                         mapping(load(args.reopened), 'reopened') if args.reopened else None)
        payload = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=args.output.parent, delete=False) as out:
            temp = Path(out.name)
            try:
                out.write(payload + '\n')
                out.close()
                os.replace(temp, args.output)
            finally:
                temp.unlink(missing_ok=True)
    except (ValueError, OSError, RecursionError) as error:
        print(f'DRC 复核输入或输出错误：{error}', file=sys.stderr)
        return 2
    repeat = f"  重开 {report['reopened']['counts']}" if args.reopened else ""
    if args.baseline:
        delta = report['delta']['pcb']
        if delta['comparable']:
            print('PCB 新增', sum(e['count'] for e in delta['new']), '间距恶化', len(delta['worsened']),
                  '间距待核', sum(e['count'] for e in delta['unverified_spacing']))
        else:
            print('PCB 明细不可直接比较')
    print(f"{report['status']}  {report['counts']}{repeat}  {args.output}")
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
