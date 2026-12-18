"""Check measured rectangular copper, mask openings and stencil windows in one local frame."""
import argparse
from decimal import Decimal
from itertools import combinations
import json
from pathlib import Path
import sys

from review import InputError, load, mapping, name, number, side


def rectangle(values):
    if not isinstance(values, list) or len(values) != 4:
        raise InputError('矩形按 [中心 X, 中心 Y, 宽, 高] 提供，单位 mm')
    rect = tuple(Decimal(str(number(x, '矩形尺寸或坐标'))) for x in values)
    if min(rect[2:]) <= 0:
        raise InputError('矩形宽高须为正数')
    return rect


def area(*rects):
    result = 1
    for axis in (0, 1):
        low = max(r[axis] - r[axis + 2] / 2 for r in rects)
        high = min(r[axis] + r[axis + 2] / 2 for r in rects)
        result *= max(0, high - low)
    return result


def measure(pad, issues):
    if pad.get('registered') is not True:
        issues.append('未确认同面同基准的矩形实测数据')
        return None
    if any(pad.get(k) is None for k in ('copper', 'mask', 'paste')):
        issues.append('铜、阻焊窗或钢网明细缺失')
        return None
    copper, mask = rectangle(pad['copper']), rectangle(pad['mask'])
    if not isinstance(pad['paste'], list):
        raise InputError('paste 须为钢网矩形数组')
    windows = [rectangle(w) for w in pad['paste']]
    if any(area(a, b) for a, b in combinations(windows, 2)):
        issues.append('锡膏窗口重叠，须核实真实轮廓')
        return None

    def offset(rect):
        return [rect[i] - copper[i] for i in (0, 1)]

    actual = dict(copper_mm2=area(copper), mask_mm2=area(mask), exposed_mm2=area(copper, mask),
                  paste_windows=len(windows), paste_mm2=sum(area(w) for w in windows),
                  effective_paste_mm2=sum(area(copper, mask, w) for w in windows),
                  mask_offset_mm=offset(mask), paste_offsets_mm=[offset(w) for w in windows])
    if pad.get('lead') is not None:
        lead = rectangle(pad['lead'])
        contact = area(copper, mask, lead)
        actual.update(lead_offset_mm=offset(lead), lead_contact_mm2=contact,
                      lead_coverage=contact / area(lead))
    return actual


def assess(actual, issues):
    if not actual:
        return False
    if not actual['paste_windows']:
        issues.append('应上膏焊盘没有锡膏窗口')
    if not actual['exposed_mm2']:
        issues.append('铜面与阻焊窗无有效交集')
    elif actual['exposed_mm2'] < actual['copper_mm2']:
        issues.append('阻焊限制露铜，核对负开窗与对位公差')
    if actual['effective_paste_mm2'] < actual['paste_mm2']:
        issues.append('钢网开口超出可焊区')
    if actual.get('lead_coverage', 1) < 1:
        issues.append('焊脚未完全落在可焊区')
    return not actual['effective_paste_mm2'] or not actual.get('lead_contact_mm2', 1)


def index(data):
    mapping(data, '输入', ('schema', 'board', 'source', 'pads'))
    if type(data.get('schema')) is not int or data['schema'] != 1:
        raise InputError('需要 schema 1 的实测数据')
    name(data.get('board'), 'board')
    if not isinstance(data.get('pads'), list) or not data['pads']:
        raise InputError('pads 须列出应上膏的焊盘')
    pads = {}
    for pad in data['pads']:
        mapping(pad, 'pad', ('ref', 'pin', 'side', 'registered', 'copper', 'mask', 'paste', 'lead'))
        side(pad.get('side'), 'side')
        key = (name(pad.get('ref'), 'ref'), name(pad.get('pin'), 'pin'), pad['side'])
        if key in pads:
            raise InputError(f'同面同号焊盘不唯一 {key}')
        pads[key] = pad
    return pads


def coverage(current, baseline=None):
    new = index(current)
    old = index(baseline) if baseline is not None else {}
    if old and current['board'] != baseline['board']:
        raise InputError('两轮板型或装配变体不同')
    checks = []
    for key in sorted(old.keys() | new.keys()):
        issues = []
        check = dict(zip(('ref', 'pin', 'side'), key), issues=issues)
        actual = measure(new[key], issues) if key in new else None
        check['actual'] = actual
        failed = assess(actual, issues)
        if old:
            if key not in new or key not in old:
                issues.append('位号、针号或面别未在两版同时出现')
            elif actual:
                before = measure(old[key], issues)
                check['before'] = before
                if before:
                    compare(check, before, actual)
        if any(not isinstance(item.get('source'), str) or not item['source'].strip()
               for item in (current, baseline) if item is not None):
            issues.append('缺实测来源')
        check['status'] = 'fail' if failed else 'needs_review' if issues else 'pass'
        checks.append(check)
    states = {row['status'] for row in checks}
    status = 'fail' if 'fail' in states else 'needs_review' if 'needs_review' in states else 'pass'
    return dict(schema=1, board=current['board'], source=current.get('source'), status=status, checks=checks,
                baseline_source=baseline.get('source') if old else None,
                scope='仅核已配准矩形的名义交集，未提供焊脚时不判断焊脚覆盖，须另核公差、制程和首件。')


def compare(check, before, after):
    issues = check['issues']
    delta = {k: after[k] - before[k] for k in ('copper_mm2', 'exposed_mm2', 'effective_paste_mm2', 'paste_windows')}
    check['delta'] = delta
    if delta['copper_mm2'] > 0 and delta['exposed_mm2'] <= 0:
        issues.append('扩铜未增加实际露铜面积')
    for key, label in [('exposed_mm2', '露铜面积'), ('effective_paste_mm2', '有效锡膏面积'), ('paste_windows', '钢网窗口数')]:
        if delta[key] < 0:
            issues.append(label + '减少')
    if 'lead_coverage' in before:
        if 'lead_coverage' not in after:
            issues.append('本轮缺少修前曾提供的焊脚包络')
        elif after['lead_coverage'] < before['lead_coverage'] or after['lead_contact_mm2'] < before['lead_contact_mm2']:
            issues.append('焊脚覆盖减少')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('current', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        report = coverage(load(args.current), load(args.baseline) if args.baseline else None)
        content = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False, default=float)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(content + '\n')
    except (ValueError, OSError, OverflowError, RecursionError) as error:
        print(f'焊盘复核错误：{error}', file=sys.stderr)
        return 2
    print(report['status'], args.output)
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
