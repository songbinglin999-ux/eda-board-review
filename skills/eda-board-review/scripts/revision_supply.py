"""Compare fitted MPN demand against eligible stock and one purchasing plan."""
from collections import defaultdict
from decimal import Decimal
import re

from review import InputError, mapping, name


def _parts(bom):
    refs = defaultdict(list)
    for ref, mpn in sorted(mapping(bom, '实装物料').items()):
        refs[name(mpn, 'MPN')].append(name(ref, '位号'))
    return refs


def _count(value, key, minimum=0):
    if value is not None and (type(value) is not int or value < minimum):
        raise InputError(f'{key} 应为不小于 {minimum} 的整数')
    return value


def _price(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value):
        raise InputError('unit_price 应为非负十进制字符串')
    return Decimal(value)


def _order(shortage, moq):
    if shortage == 0:
        return 0
    if shortage is not None and moq is not None:
        return max(shortage, moq)
    return None


def _cost(qty, price):
    if qty == 0:
        return '0'
    if qty is not None and price is not None:
        return format(qty * price, 'f')
    return None


def audit_supply(old, new, supply=None):
    """Use stock once per MPN. Attribute only marginal minimum-order cost to changes."""
    before, after = _parts(old), _parts(new)
    data = mapping({} if supply is None else supply, 'supply', ('boards', 'max_lead_days', 'currency', 'items', 'checked_list'))
    boards = _count(data.get('boards'), 'boards', 1)
    deadline = _count(data.get('max_lead_days'), 'max_lead_days')
    currency = data.get('currency')
    if currency is not None:
        name(currency, 'currency')
    items = mapping(data.get('items', {}), 'items')
    checked = mapping(data.get('checked_list', {}), 'checked_list')
    issues, rows = [], {}
    if boards is None or not new:
        issues.append(dict(code='supply_scope', status='needs_review', refs=sorted(new),
                           detail='缺少本批板数或实装物料清单'))

    for mpn in sorted(before.keys() | after.keys() | items.keys() | checked.keys()):
        name(mpn, 'MPN')
        item = mapping(items.get(mpn, {}), mpn, ('stock', 'estimated', 'available', 'moq', 'lead_days', 'unit_price',
                                                 'source', 'alternate', 'planned'))
        if type(item.get('estimated', False)) is not bool:
            raise InputError('estimated 应为布尔值')
        stock = _count(item.get('stock'), 'stock')
        available = _count(item.get('available'), 'available')
        moq = _count(item.get('moq'), 'moq', 1)
        days = _count(item.get('lead_days'), 'lead_days')
        planned = _count(item.get('planned'), 'planned')
        counted = _count(checked.get(mpn), 'checked_list.' + mpn)
        price = _price(item.get('unit_price'))
        for key in ('source', 'alternate'):
            if item.get(key) is not None:
                name(item[key], key)
        refs = after[mpn]
        replaced = sorted(set(before[mpn]) - set(refs))
        changed = sorted(set(refs) - set(before[mpn]))
        if not refs and not replaced and not planned and mpn not in checked:
            continue

        def issue(code, detail, status='needs_review'):
            issues.append(dict(code=code, status=status, refs=refs or replaced, detail=f'{mpn} {detail}'))

        required = normal = shortage = leftover = None
        if not refs:
            required = normal = shortage = 0
            leftover = stock
        elif boards is not None:
            required = len(refs) * boards
            if stock is not None:
                shortage = max(0, required - stock)
                normal = max(0, (len(refs) - len(changed)) * boards - stock)
                leftover = max(0, stock - required)
        minimum = _order(shortage, moq)
        base = _order(normal, moq)
        extra = minimum - base if minimum is not None and base is not None else None
        if item.get('estimated'):
            issue('stock_estimate', '使用账面假设，须盘点本批可用量')
        if stock is None or not item.get('source'):
            issue('stock_evidence', '需确认本批可用库存及来源')
        if mpn in checked or (planned and 'checked_list' in data):
            if planned is None or counted is None:
                issue('plan_unverified', '计划与独立清单缺少可比数量')
            elif counted != planned:
                issue('plan_mismatch', f'计划 {planned}，独立清单 {counted}', 'fail')
        if (planned or counted) and not refs:
            issue('unused_order', '采购清单中存在本版未装物料')
        if shortage or planned or (refs and shortage is None):
            missing = [k for k, v in dict(available=available, moq=moq, lead_days=days, max_lead_days=deadline,
                                           unit_price=price, currency=currency, planned=planned).items() if v is None]
            if changed and not item.get('alternate'):
                missing.append('alternate')
            if missing:
                issue('supply_evidence', '需补充 ' + ', '.join(missing))
            if planned is not None and shortage is not None and planned < shortage:
                issue('plan_shortage', f'计划 {planned}，净缺 {shortage}', 'fail')
            if planned and moq is not None and planned < moq:
                issue('below_moq', f'计划 {planned} 低于最小起订量 {moq}', 'fail')
            if available is not None and available < max(minimum or 0, planned or 0, shortage or 0):
                issue('unavailable', f'供应商可供量 {available} 不足', 'fail')
            if (planned or shortage) and days is not None and deadline is not None and days > deadline:
                issue('late', f'交期 {days} 天超过 {deadline} 天', 'fail')
        rows[mpn] = dict(item, refs=refs, changed_refs=changed, replaced_refs=replaced,
                         required=required, stock=stock, leftover=leftover, shortage=shortage,
                         minimum_order=minimum, planned=planned, checked=counted, normal_cost=_cost(base, price),
                         change_cost=_cost(extra, price), estimated_cost=_cost(minimum, price),
                         planned_cost=_cost(planned, price))

    totals = dict(currency=currency)
    for key in ('normal_cost', 'change_cost', 'estimated_cost'):
        costs = [row[key] for row in rows.values()]
        totals[key] = format(sum(map(Decimal, costs)), 'f') if new and currency and None not in costs else None
    status = 'fail' if any(i['status'] == 'fail' for i in issues) else 'needs_review' if issues else 'pass'
    return dict(status=status, boards=boards, max_lead_days=deadline, issues=issues, rows=rows, totals=totals)
