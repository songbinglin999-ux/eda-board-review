"""Check declared analog and digital operating limits against a pin-matched snapshot."""
import argparse
from collections import Counter
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote

import analog
import bias_return
from review import InputError, load, mapping, name, number, pin_map


# Each pair is ordered from the low to the high voltage limit.
LIMITS = {
    'adc_range': (('min_v', 'max_v'), ('min_v', 'max_v')),
    'logic_levels': (('vol_max_v', 'voh_min_v'), ('vil_max_v', 'vih_min_v')),
}
SCOPE = {
    'adc_range': '核对同一参考地、单端 ADC 引脚的信号包络与约定工作量程。'
                 '绝对最大额定值、源阻抗、采样建立及瞬态需另外核实。',
    'logic_levels': '核对同一参考地、单向推挽数字接口的直流高低电平识别裕量。'
                    '接收端允许的最高和最低输入电压、时序及瞬态需另核。开漏和差分接口不适用。',
}


def schema(data, label):
    mapping(data, label)
    if type(data.get('schema')) is not int or data['schema'] != 1:
        raise InputError(f'{label}.schema 仅支持整数 1')


def snapshot_nets(snapshot):
    schema(snapshot, 'snapshot')
    result = {}
    for label, field in [('schematic', 'schematic_pins'), ('pcb', 'components')]:
        by_ref = snapshot.get(field)
        result[label] = {}
        if by_ref is None:
            continue
        for ref, entry in mapping(by_ref, field).items():
            name(ref, field + ' 位号')
            if entry is None:
                continue
            pins = mapping(entry, field + '.' + ref).get('pins') if label == 'pcb' else entry
            if pins is not None:
                pin_map(pins, field + '.' + ref)
                result[label][ref] = pins
    return result


def voltage_difference(left, right):
    if left is None or right is None:
        return None
    # Preserve readable decimal voltages such as 0.1 V without masking a small negative margin.
    return number(float(Decimal(str(left)) - Decimal(str(right))), '计算裕量')


def check(rule, nets, assembly=None):
    mapping(rule, 'check')
    ident = name(rule.get('id'), 'check.id')
    kind = name(rule.get('kind'), ident + '.kind')
    if kind in analog.TOPOLOGIES:
        return analog.check(rule, nets)
    if kind == 'bias_return':
        return bias_return.check(rule, nets, assembly)
    if kind not in LIMITS:
        raise InputError(f'{ident}: 未知电气检查类型 {kind}')
    mapping(rule, 'check', ('id', 'kind', 'net', 'conditions', 'driver', 'receiver'))
    net = name(rule.get('net'), ident + '.net')
    blockers, missing_numbers, observed = [], [], {}
    conditions = rule.get('conditions')
    if conditions is None:
        blockers.append('未确认共同适用工况')
    else:
        name(conditions, ident + '.conditions')

    low_high = []
    for role, fields in zip(('driver', 'receiver'), LIMITS[kind]):
        path = ident + '.' + role
        end = mapping(rule.get(role), path, ('ref', 'pin', 'source', 'basis', *fields))
        ref = name(end.get('ref'), path + '.ref')
        pin = name(end.get('pin'), path + '.pin')
        actual = {doc: parts.get(ref, {}).get(pin) for doc, parts in nets.items()}
        observed[role] = {'ref': ref, 'pin': pin, **actual}
        for doc, found in actual.items():
            if found != net:
                blockers.append(f'{ref}.{pin} 的 {doc} 网络为 {found!r}，期望 {net!r}')
        if end.get('source') is None:
            blockers.append(f'{role} 缺少数值来源')
        else:
            name(end['source'], path + '.source')
        basis = end.get('basis')
        if basis not in (None, 'guaranteed', 'design_limit', 'typical', 'measured'):
            raise InputError(f'{path}.basis 不支持 {basis!r}')
        if basis not in ('guaranteed', 'design_limit'):
            blockers.append(f'{role} 缺少保证值或设计边界（basis={basis!r}）')
        lo, hi = (end.get(k) for k in fields)
        for k, value in zip(fields, (lo, hi)):
            if value is None:
                missing_numbers.append(f'{role}.{k}')
            else:
                number(value, path + '.' + k)
        if lo is not None and hi is not None and (lo > hi or (kind == 'logic_levels' and lo == hi)):
            raise InputError(f'{path}: 请核实 {fields[0]}、{fields[1]} 的大小和顺序')
        low_high.append((lo, hi))

    if (rule['driver']['ref'], rule['driver']['pin']) == (rule['receiver']['ref'], rule['receiver']['pin']):
        raise InputError(f'{ident}: 发送端和接收端不能是同一引脚')
    (driver_lo, driver_hi), (receiver_lo, receiver_hi) = low_high
    margins = {'low': None, 'high': None}
    if not blockers:
        if kind == 'adc_range':
            margins = {'low': voltage_difference(driver_lo, receiver_lo),
                       'high': voltage_difference(receiver_hi, driver_hi)}
        else:
            margins = {'low': voltage_difference(receiver_lo, driver_lo),
                       'high': voltage_difference(driver_hi, receiver_hi)}
    if any(value is not None and value < 0 for value in margins.values()):
        status = 'fail'
    elif blockers or missing_numbers:
        status = 'needs_review'
    else:
        status = 'pass'
    return {'id': 'electrical/' + quote(ident, safe=''), 'kind': kind, 'status': status,
            'expected': rule, 'actual': {**observed, 'margins_v': margins},
            'scope': SCOPE[kind], 'unverified': blockers, 'missing_values': missing_numbers}


def review(snapshot, rules, assembly=None):
    nets = snapshot_nets(snapshot)
    schema(rules, 'rules')
    mapping(rules, 'rules', ('schema', 'checks'))
    if not isinstance(rules.get('checks'), list) or not rules['checks']:
        raise InputError('rules.checks 需要至少一条电气检查')
    rows = [check(rule, nets, assembly) for rule in rules['checks']]
    if len({row['id'] for row in rows}) != len(rows):
        raise InputError('rules.checks 存在重复 id')
    counts = Counter(row['status'] for row in rows)
    status = 'fail' if counts['fail'] else 'needs_review' if counts['needs_review'] else 'pass'
    return {'schema': 1, 'status': status, 'summary': {key: counts[key] for key in ('pass', 'fail', 'needs_review')},
            'checks': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('rules', type=Path)
    parser.add_argument('--assembly-report', type=Path, help='钢网检查生成的同版装配证据报告')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        inputs = [args.snapshot, args.rules]
        if args.assembly_report is not None:
            inputs.append(args.assembly_report)
        for src in inputs:
            if args.output.resolve() == src.resolve() or (args.output.exists() and args.output.samefile(src)):
                raise InputError('输出路径与输入文件相同')
        assembly = load(args.assembly_report) if args.assembly_report is not None else None
        result = review(load(args.snapshot), load(args.rules), assembly)
        content = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        out = tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=args.output.parent, delete=False)
        temp = Path(out.name)
        try:
            with out:
                out.write(content)
            os.replace(temp, args.output)
        finally:
            temp.unlink(missing_ok=True)
    except (ValueError, OSError, RecursionError, OverflowError) as exc:
        print(f'电气检查输入或输出错误：{exc}', file=sys.stderr)
        return 2
    print(f"{result['status']}  {result['summary']}  {args.output}")
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[result['status']]


if __name__ == '__main__':
    sys.exit(main())
