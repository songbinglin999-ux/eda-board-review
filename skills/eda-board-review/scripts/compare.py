"""Compare two review reports by stable check ID and expected requirement."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote

from review import InputError, load, mapping, name


STATUSES = ('pass', 'fail', 'needs_review')


def check_id(row):
    identifier = name(row.get('id'), 'check.id')
    kind = row.get('kind')
    if kind == 'drc':
        if identifier not in ('drc/sch_count', 'drc/pcb_count') or row.get('ref') is not None:
            raise InputError(f'无效 DRC id: {identifier}')
        return identifier
    if kind in ('adc_range', 'logic_levels', 'opamp_headroom', 'leakage_error', 'bias_return'):
        expected = mapping(row.get('expected'), 'check.expected')
        rule_id = name(expected.get('id'), 'check.expected.id')
        if expected.get('kind') != kind or identifier != 'electrical/' + quote(rule_id, safe=''):
            raise InputError(f'电气检查 id 或类型与规则不符: {identifier}')
        return identifier
    parts = [kind, name(row.get('ref'), 'check.ref')]
    if kind == 'pin':
        parts.append(name(row.get('pin'), 'check.pin'))
    elif kind == 'silkscreen':
        index = identifier.rsplit('/', 1)[-1]
        if not (index.isascii() and index.isdecimal()) or (len(index) > 1 and index.startswith('0')):
            raise InputError(f'无效丝印序号: {identifier}')
        parts.append(index)
    elif kind not in ('orientation', 'component', 'stencil', 'pin_mark', 'mounting', 'pin_layout', 'pad_polarity'):
        raise InputError(f'未知检查类型: {kind}')
    if identifier != '/'.join(quote(part, safe='') for part in parts):
        raise InputError(f'检查 id 与检查字段不符: {identifier}')
    return identifier


def index_checks(report):
    mapping(report, 'report')
    if type(report.get('schema')) is not int or report['schema'] != 1:
        raise InputError('仅支持 schema 1 报告')
    if report.get('status') not in STATUSES or not isinstance(report.get('checks'), list):
        raise InputError('报告缺少有效的 status 或 checks')
    indexed = {}
    for row in report['checks']:
        mapping(row, 'check')
        key = check_id(row)
        if key in indexed:
            raise InputError(f'重复检查 id: {key}')
        if row.get('status') not in STATUSES or 'expected' not in row:
            raise InputError(f'{key} 缺少有效的 status 或 expected')
        indexed[key] = row
    return indexed


def compare(before, after):
    old, new = index_checks(before), index_checks(after)
    groups = {k: [] for k in ('recovered', 'remaining', 'new_findings', 'needs_review',
                              'confirmed', 'constraint_changes')}
    unchanged = 0
    for key in sorted(old.keys() | new.keys()):
        left, right = old.get(key), new.get(key)
        entry = {'id': key, 'before': left, 'after': right}
        if left is None or right is None or left['expected'] != right['expected']:
            group = 'constraint_changes'
            entry['reason'] = 'added' if left is None else 'removed' if right is None else 'expected_changed'
        elif right['status'] == 'needs_review':
            group = 'needs_review'
        elif right['status'] == 'fail':
            group = 'remaining' if left['status'] == 'fail' else 'new_findings'
        elif left['status'] == 'fail':
            group = 'recovered'
        elif left['status'] == 'needs_review':
            group = 'confirmed'
        else:
            unchanged += 1
            continue
        groups[group].append(entry)
    summary = {k: len(v) for k, v in groups.items()}
    summary['unchanged_pass'] = unchanged
    return {'schema': 1, 'summary': summary, 'groups': groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        for source in (args.before, args.after):
            if args.output.resolve() == source.resolve() or (args.output.exists() and args.output.samefile(source)):
                raise InputError('输出路径与输入报告相同')
        delta = compare(load(args.before), load(args.after))
        content = json.dumps(delta, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        with tempfile.NamedTemporaryFile('w', dir=args.output.parent, encoding='utf-8', delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(content)
                stream.close()
                os.replace(temp, args.output)
            finally:
                temp.unlink(missing_ok=True)
    except (ValueError, OSError, RecursionError, OverflowError) as error:
        print(f'报告对比错误：{error}', file=sys.stderr)
        return 2
    print(json.dumps(delta['summary'], ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
