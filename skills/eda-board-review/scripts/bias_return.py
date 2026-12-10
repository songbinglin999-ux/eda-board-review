"""Check a specified passive DC bias branch against two netlists and assembly records."""
import hashlib
import json
import re
from urllib.parse import quote

from review import InputError, mapping, name


def assembly_rows(report):
    if report is None:
        return {}
    mapping(report, 'assembly report')
    if type(report.get('schema')) is not int or report['schema'] != 1 or not isinstance(report.get('checks'), list):
        raise InputError('装配证据需要 schema 1 的 stencil.py 报告')
    rows = {}
    for row in report['checks']:
        mapping(row, 'assembly check')
        ref = name(row.get('ref'), 'assembly check.ref')
        if row.get('kind') != 'stencil' or row.get('id') != 'stencil/' + ref or ref in rows:
            raise InputError('装配证据含非钢网记录、重复位号或身份不一致')
        rows[ref] = row
    return rows


def check(rule, nets, assembly=None):
    mapping(rule, 'bias_return', ('id', 'kind', 'conditions', 'source', 'input', 'reference', 'path', 'assembly_sha256'))
    ident = name(rule.get('id'), 'bias_return.id')
    if rule.get('kind') != 'bias_return':
        raise InputError('偏置支路规则类型无效')
    unknown, opened = [], []
    for field in ('conditions', 'source'):
        if rule.get(field) is None:
            unknown.append('缺少台架输入、偏置参考及适用工况的独立依据：' + field)
        else:
            name(rule[field], field)

    def observe(ref, pin):
        actual = {doc: nets[doc].get(ref, {}).get(pin) for doc in ('schematic', 'pcb')}
        if not actual['schematic'] or actual['schematic'] != actual['pcb']:
            unknown.append(f'{ref}.{pin} 图板网络缺失或不一致')
        return {'ref': ref, 'pin': pin, **actual}

    ends = {}
    for role in ('input', 'reference'):
        end = mapping(rule.get(role), role, ('ref', 'pin', 'net'))
        ref = name(end.get('ref'), role + '.ref')
        pin = name(end.get('pin'), role + '.pin')
        net = name(end.get('net'), role + '.net')
        ends[role] = observe(ref, pin)
        if ends[role]['schematic'] != net or ends[role]['pcb'] != net:
            unknown.append(f'{ref}.{pin} 无法在图板同时确认所声明的 {net}')
    if rule['input']['net'] == rule['reference']['net']:
        raise InputError('电阻偏置支路的起点和终点应是不同网络')

    rows = assembly_rows(assembly)
    fingerprint = None
    if assembly is not None:
        canonical = json.dumps(assembly, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
        fingerprint = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    wanted = rule.get('assembly_sha256')
    if wanted is not None and (not isinstance(wanted, str) or not re.fullmatch('[0-9a-f]{64}', wanted)):
        raise InputError('assembly_sha256 应为 64 位小写十六进制摘要')
    if not wanted or wanted != fingerprint:
        unknown.append('需核实装配报告与工程、变体一致并匹配独立确认的 assembly_sha256')
        rows = {}
    path = rule.get('path')
    if path is not None and not isinstance(path, list):
        raise InputError('bias_return.path 应为按输入到参考排列的数组')
    if not path:
        unknown.append('缺少指定的被动支路，需补充电路或板外连接资料')
    observed, used = [], set()
    previous = ends['input']
    visited_nets = {previous['schematic']}
    for part in path or []:
        mapping(part, 'path element', ('ref', 'pins', 'kind', 'source'))
        ref = name(part.get('ref'), 'path.ref')
        pins = part.get('pins')
        if ref in used or not isinstance(pins, list) or len(pins) != 2 or pins[0] == pins[1]:
            raise InputError(f'{ref} 需要唯一的串联位号和两个不同针脚')
        used.add(ref)
        first, last = [observe(ref, name(pin, ref + '.pin')) for pin in pins]
        if previous['schematic'] != first['schematic']:
            unknown.append(f'{previous["ref"]}.{previous["pin"]} 与 {ref}.{pins[0]} 未确认同网')
        if last['schematic'] in visited_nets:
            unknown.append(f'{ref} 两侧短接或路径重复经过已访问网络，需复核实际拓扑')
        visited_nets.add(last['schematic'])
        previous = last
        kind = part.get('kind')
        if kind is not None:
            name(kind, ref + '.kind')
        if part.get('source') is None or kind not in ('resistor', 'capacitor'):
            unknown.append(f'{ref} 缺少可核实的电阻或电容类型资料')
        if part.get('source') is not None:
            name(part['source'], ref + '.source')

        row = rows.get(ref, {})
        expected = mapping(row.get('expected', {}), ref + '.expected')
        actual = mapping(row.get('actual', {}), ref + '.actual')
        role, layer = expected.get('role'), expected.get('layer')
        populated = 'unknown'
        if layer in ('top', 'bottom') and 'bom_layer' in actual and 'cpl_layer' in actual:
            if role == 'fitted' and actual['bom_layer'] == actual['cpl_layer'] == layer:
                populated = 'fitted'
            elif role == 'dnp' and actual['bom_layer'] is None and actual['cpl_layer'] is None:
                populated = 'dnp'
        observed.append({'ref': ref, 'pins': [first, last], 'kind': kind, 'assembly': populated,
                         'assembly_role': role, 'bom_layer': actual.get('bom_layer'), 'cpl_layer': actual.get('cpl_layer'),
                         'stencil_check_status': row.get('status'),
                         'paste_flashes': {side: actual.get(side) for side in ('top', 'bottom')}})
        if populated == 'unknown':
            unknown.append(f'{ref} 需要同一变体明确的装配要求、BOM 与 CPL 一致记录')
        elif populated == 'dnp':
            opened.append(f'{ref} 为确认空贴，指定串联支路在此断开')
        elif kind == 'capacitor' and part.get('source') is not None:
            opened.append(f'{ref} 为串联电容，稳态下阻断此支路的直流偏置电流')
    if observed and previous['schematic'] != ends['reference']['schematic']:
        unknown.append('指定路径末端与偏置参考未确认同网')
    status = 'needs_review' if unknown else 'fail' if opened else 'pass'
    return {'id': 'electrical/' + quote(ident, safe=''), 'kind': 'bias_return', 'status': status,
            'expected': rule, 'actual': {**ends, 'path': observed, 'open_elements': opened,
                                         'assembly_sha256': fingerprint},
            'unverified': unknown,
            'scope': '按独立指定的输入、参考及装配变体判断此串联支路的设计直流连通性。'
                     '其他偏置路径、参考电位或阻抗是否合适、实物焊接和导通需另行核实。'}
