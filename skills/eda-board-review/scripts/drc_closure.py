"""Group native DRC findings, compare batches, and check SCH, PCB and ratlines for zero."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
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


def closure(current, baseline=None):
    report, after, unknown_after, complete_after = inspect(current)
    report = {'schema': 1, **report, 'native_zero': report['status'] == 'pass',
              'scope': '仅核对本次原生计数、明细与飞线。投板还须确认检查范围、忽略项、订单工艺和重开工程复验。'}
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
        delta[d] = diff
    report.update(baseline_counts=old_report['counts'], baseline_issues=old_report['issues'],
                  rule_context=rules, delta=delta)
    if report['status'] == 'pass' and (rules['status'] != 'comparable' or not all(complete_before.values())):
        report['status'] = 'needs_review'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        for source in (args.snapshot, args.baseline):
            if source and args.output.exists() and args.output.samefile(source):
                raise InputError('输出路径与输入相同')
        report = closure(load(args.snapshot), load(args.baseline) if args.baseline else None)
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
    print(f"{report['status']}  {report['counts']}  {args.output}")
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
