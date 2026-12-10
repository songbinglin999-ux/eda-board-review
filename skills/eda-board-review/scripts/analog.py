"""Check a declared linear op-amp window or input-referred DC leakage budget."""
from decimal import Decimal
from urllib.parse import quote

from review import InputError, mapping, name, number


TOPOLOGIES = {'opamp_headroom': 'linear_opamp_independent_limits',
              'leakage_error': 'single_node_dc'}
SCOPE = {
    'opamp_headroom': '同一参考电位下的线性运放直流工作范围。共模取两输入同时刻电压的平均值。'
                      '要求输入共模与输出保证窗口在所述供电、温度和负载下可独立比较。'
                      '负裕量表示所需工作点超出声明窗口。耦合工作域、差模限制和动态稳定性需另核。',
    'leakage_error': '单个高阻节点折算到输入端的直流误差上界。所有可能同时作用的漏电和输入偏置'
                     '按绝对值累加，按同一工况的戴维南源电阻上界折算。负裕量表示该误差预算无法保证。'
                     '多节点、差分抵消和动态电流需另核。',
}


def observed_pins(rule, roles, nets, blockers):
    declared = {} if rule.get('pins') is None else mapping(rule['pins'], 'pins', roles)
    observed, used = {}, set()
    for role in roles:
        pin_def = {} if declared.get(role) is None else mapping(declared[role], 'pins.' + role, ('ref', 'pin', 'net'))
        ref, pin, net = (pin_def.get(k) for k in ('ref', 'pin', 'net'))
        for key, value in pin_def.items():
            if value is not None:
                name(value, f'pins.{role}.{key}')
        if ref is None or pin is None or net is None:
            blockers.append(f'pins.{role} 缺位号、针号或网络')
        if ref is not None and pin is not None:
            if (ref, pin) in used:
                raise InputError('不同引脚角色不能重复使用同一位号和针号')
            used.add((ref, pin))
        actual = {doc: parts.get(ref, {}).get(pin) for doc, parts in nets.items()}
        observed[role] = {'ref': ref, 'pin': pin, **actual}
        for doc, found in actual.items():
            if net is not None and found != net:
                blockers.append(f'{role} {ref}.{pin} 的 {doc} 网络为 {found!r}，期望 {net!r}')
    return observed


def evidence(group, label, fields, blockers, missing, nonnegative=False):
    if group is None:
        group = {}
    mapping(group, label, ('source', 'basis', *fields))
    if group.get('source') is None:
        blockers.append(label + ' 缺少数值来源')
    else:
        name(group['source'], label + '.source')
    basis = group.get('basis')
    if basis not in (None, 'guaranteed', 'design_limit', 'typical', 'measured'):
        raise InputError(f'{label}.basis 不支持 {basis!r}')
    if basis not in ('guaranteed', 'design_limit'):
        blockers.append(label + ' 缺少保证值或已确认的设计边界')
    values = {}
    for field in fields:
        key = label + '.' + field
        value = group.get(field)
        if value is None:
            missing.append(key)
            values[field] = None
        else:
            number(value, key)
            if nonnegative and value < 0:
                raise InputError(key + ' 应为非负上界')
            values[field] = Decimal(str(value))
    return values


def report_number(value):
    result = number(float(value), '模拟校核结果')
    if value and not result:
        raise InputError('模拟校核结果超出可报告的数值范围')
    return result


def headroom(rule, blockers, missing):
    fields = ('cm_min_v', 'cm_max_v', 'out_min_v', 'out_max_v')
    demand, limits = (evidence(rule.get(group, {}), group, fields, blockers, missing)
                      for group in ('demand', 'limits'))
    margins = {}
    for node in ('cm', 'out'):
        lower, upper = node + '_min_v', node + '_max_v'
        for label, window in (('demand', demand), ('limits', limits)):
            if window[lower] is not None and window[upper] is not None and window[lower] > window[upper]:
                raise InputError(f'{label}: {lower} 不得高于 {upper}')
        for side, a, b in (('low', demand[lower], limits[lower]), ('high', limits[upper], demand[upper])):
            margins[node + '_' + side] = None if blockers or a is None or b is None else report_number(a - b)
    return {'margins_v': margins}, any(value is not None and value < 0 for value in margins.values())


def leakage(rule, blockers, missing):
    complete = rule.get('sources_complete')
    if complete is not None and type(complete) is not bool:
        raise InputError('sources_complete 应为布尔值')
    if complete is not True:
        blockers.append('尚未确认该节点的漏电和偏置电流来源已列全')
    resistance = evidence(rule.get('resistance', {}), 'resistance', ('max_ohm',),
                          blockers, missing, nonnegative=True)['max_ohm']
    budget = evidence(rule.get('budget', {}), 'budget', ('max_mv',),
                      blockers, missing, nonnegative=True)['max_mv']
    currents = [] if rule.get('currents') is None else rule['currents']
    if not isinstance(currents, list):
        raise InputError('currents 应为电流源列表')
    if not currents:
        blockers.append('尚无已列明的漏电或偏置电流源')
    labels, total = set(), Decimal(0)
    for i, item in enumerate(currents):
        path = f'currents[{i}]'
        mapping(item, path, ('label', 'source', 'basis', 'max_abs_na'))
        if item.get('label') is None:
            blockers.append(path + ' 缺少电流源标识')
        else:
            label = name(item['label'], path + '.label')
            if label in labels:
                raise InputError('currents 中的同名电流源重复')
            labels.add(label)
        current = evidence({k: v for k, v in item.items() if k != 'label'}, path, ('max_abs_na',),
                           blockers, missing, nonnegative=True)['max_abs_na']
        if current is not None:
            total += current
    if blockers or missing:
        return {'total_max_na': None, 'error_bound_mv': None, 'margin_mv': None}, False
    error = total * resistance / Decimal(1_000_000)
    return {'total_max_na': report_number(total), 'error_bound_mv': report_number(error),
            'margin_mv': report_number(budget - error)}, error > budget


def check(rule, nets):
    kind = rule['kind']
    is_opamp = kind == 'opamp_headroom'
    extra = ('demand', 'limits') if is_opamp else ('resistance', 'budget', 'currents', 'sources_complete')
    mapping(rule, 'check', ('id', 'kind', 'conditions', 'topology', 'pins', *extra))
    blockers, missing = [], []
    if rule.get('conditions') is None:
        blockers.append('未确认共同适用工况')
    else:
        name(rule['conditions'], 'conditions')
    if rule.get('topology') != TOPOLOGIES[kind]:
        blockers.append('请确认拓扑和工作域适用 ' + TOPOLOGIES[kind])
    pins = observed_pins(rule, ('plus', 'minus', 'out') if is_opamp else ('input',), nets, blockers)
    actual, exceeded = headroom(rule, blockers, missing) if is_opamp else leakage(rule, blockers, missing)
    status = 'fail' if exceeded else 'needs_review' if blockers or missing else 'pass'
    return {'id': 'electrical/' + quote(rule['id'], safe=''), 'kind': kind, 'status': status,
            'expected': rule, 'actual': {'pins': pins, **actual}, 'scope': SCOPE[kind],
            'unverified': blockers, 'missing_values': missing}
