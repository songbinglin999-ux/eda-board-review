"""Compare an assembly variant with component-attributed, positive X2 paste flashes."""
import argparse
from collections import Counter
import csv
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from review import InputError, load, mapping


LAYERS = ('top', 'bottom')
REF = r'[A-Za-z]+[0-9]+[A-Za-z]?'
TOKEN = re.compile(r'\s*(%[^%]*%|[^%*]+\*)')
NUMBER = r'[+-]?(?:\d+\.\d+|\d+|\.\d+)'


class Unsupported(ValueError):
    """The file does not give sufficient evidence for this check."""


def reference(value):
    if not isinstance(value, str) or not re.fullmatch(REF, value):
        raise InputError(f'无效位号 {value!r}')
    return value


def requirements(rules):
    mapping(rules, 'rules', ('schema', 'dnp', 'fitted'))
    if type(rules.get('schema')) is not int or rules['schema'] != 1:
        raise InputError('钢网约束仅支持 schema 1')
    dnp, fitted = mapping(rules.get('dnp'), 'dnp'), mapping(rules.get('fitted'), 'fitted')
    if not dnp or set(dnp) & set(fitted):
        raise InputError('需要明确空贴位号，且空贴和对照位号必须互斥')
    expected = {}
    for ref, layer in dnp.items():
        if layer not in LAYERS:
            raise InputError(f'{ref} 面别无效')
        expected[reference(ref)] = {'role': 'dnp', 'layer': layer, 'top': 0, 'bottom': 0}
    control_layers = set()
    for ref, spec in fitted.items():
        mapping(spec, ref, ('layer', 'openings'))
        layer, count = spec.get('layer'), spec.get('openings')
        if layer not in LAYERS or type(count) is not int or count < 1:
            raise InputError(f'{ref} 对照需给出面别及正整数开口数')
        spec = {'role': 'fitted', 'layer': layer, 'top': 0, 'bottom': 0}
        spec[layer] = count
        expected[reference(ref)] = spec
        control_layers.add(layer)
    if control_layers != set(LAYERS):
        raise InputError('顶底面各需至少一个应有锡膏开口的已贴装对照')
    return expected


def read_placement(path):
    """Accept grouped BOM references and individual placements in assembly CSV."""
    entries = {}
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.DictReader(stream, strict=True)
        names = rows.fieldnames or []
        if len(set(names)) != len(names) or not {'Designator', 'Layer'} <= set(names):
            raise InputError('装配 CSV 需要唯一的 Designator、Layer 列')
        for row in rows:
            if None in row or row['Designator'] is None or row['Layer'] is None:
                raise InputError('装配 CSV 行宽或字段无效')
            side = row['Layer'].strip().lower()
            if side not in LAYERS:
                raise InputError(f'装配 CSV 未知层 {side!r}')
            for value in row['Designator'].split(','):
                ref = reference(value.strip())
                if ref in entries:
                    raise InputError(f'装配 CSV 重复位号 {ref}')
                entries[ref] = side
    return entries


def tokens(text):
    offset = 0
    text = text.strip()
    while offset < len(text):
        match = TOKEN.match(text, offset)
        if not match:
            raise Unsupported('Gerber 指令截断或无法分词')
        yield match[1].strip()
        offset = match.end()


def paste_flashes(path, side, scope):
    """Count only attributed D03 records in the supported KiCad X2 subset."""
    return _paste_layer(path, side, scope)[0]


def _skip_region(records):
    """Skip one closed linear contour without treating its area as a flash."""
    first = last = None
    edges = 0
    for token in records:
        if token == 'G01*':
            continue
        if token == 'G37*' and edges >= 3 and first == last:
            return
        point = re.fullmatch(r'(X[+-]?\d+Y[+-]?\d+)D0([12])\*', token)
        if not point or (point[2] == '2') != (first is None):
            raise Unsupported('锡膏区域含多轮廓、非直线、未闭合或未知操作')
        if first is None:
            first = point[1]
        else:
            edges += 1
            last = point[1]
    raise Unsupported('锡膏区域截断')


def _paste_layer(path, side, scope, *, allow_empty=False, regions=None):
    text = path.read_text(encoding='utf-8-sig')
    fields, apertures = {}, set()
    active = owner = pad_owner = None
    dark = ended = roundrect = False
    count = Counter()
    locations = {}
    required_side = 'Paste,' + ('Top' if side == 'top' else 'Bot')
    zero_tools = set()
    records = tokens(text)
    for token in records:
        if ended:
            raise Unsupported('M02 后仍有数据')
        if token.startswith('G04 ') and token.endswith('*'):
            continue
        if token.startswith('%AM'):
            parts = [p.strip() for p in token[1:-1].split('*') if p.strip()]
            # KiCad RoundRect is a dark outline, circles and vector lines.
            shapes = [p for p in parts[1:] if not p.startswith('0 ')]
            primitives = [p.partition(',')[0] for p in shapes]
            dark_shapes = all(re.fullmatch(r'(1|4|20),1,[0-9$+.,-]+', p) for p in shapes)
            if (parts[0] != 'AMRoundRect' or primitives != ['4'] + ['1'] * 4 + ['20'] * 4
                    or not dark_shapes):
                raise Unsupported('不支持当前光圈宏或含清除图元')
            roundrect = True
            continue
        if token.startswith('%'):
            if not token.endswith('*%') or '*' in token[1:-2]:
                raise Unsupported('不支持该扩展指令块')
            command = token[1:-2]
            if command.startswith('TF.'):
                key, _, value = command.partition(',')
                if key in fields:
                    raise Unsupported('Gerber 重复文件属性')
                fields[key] = value
            elif re.fullmatch(r'FSLAX[1-6][1-7]Y[1-6][1-7]|MO(?:MM|IN)', command):
                key = command[:2]
                if key in fields:
                    raise Unsupported('重复或切换坐标与单位格式')
                fields[key] = command
            elif command == 'LPD':
                dark = True
            elif command.startswith('ADD'):
                match = re.fullmatch(r'ADD([1-9]\d+)(RoundRect|[CRO]),(.+)', command)
                if not match:
                    raise Unsupported('不支持该光圈定义')
                number, shape, raw = match.groups()
                params = raw.split('X')
                if not all(re.fullmatch(NUMBER, p) for p in params):
                    raise Unsupported('不支持该光圈参数')
                if regions is not None and shape == 'C' and len(params) == 1 and float(raw) == 0:
                    zero_tools.add(number)  # KiCad placeholder for regions, never a valid flash.
                    valid = True
                elif shape == 'RoundRect':
                    valid = roundrect and len(params) == 10 and float(params[0]) > 0
                else:
                    valid = len(params) == (1 if shape == 'C' else 2) and all(float(p) > 0 for p in params)
                if not valid or number in apertures:
                    raise Unsupported('光圈几何、宏或光圈编号不支持')
                apertures.add(number)
            elif command.startswith('TO.C,'):
                owner = command[5:]
            elif command.startswith('TO.P,'):
                parts = command.split(',')
                if len(parts) < 3 or not parts[1] or not parts[2]:
                    raise Unsupported('Gerber 焊盘归属不完整')
                pad_owner = parts[1]
            elif command == 'TD':
                owner = pad_owner = None
            elif command == 'TD.C':
                owner = None
            elif command == 'TD.P':
                pad_owner = None
            else:
                raise Unsupported('不支持该扩展操作（包括反相、重复、变换或未知属性）')
            continue
        if token == 'G01*':
            continue
        if token == 'M02*':
            ended = True
            continue
        select = re.fullmatch(r'D([1-9]\d+)\*', token)
        if select and select[1] in apertures:
            active = select[1]
            continue
        flash = re.fullmatch(r'X([+-]?\d+)Y([+-]?\d+)D03\*', token)
        region = regions is not None and token == 'G36*'
        if not flash and not region:
            raise Unsupported('只支持标注位号、完整坐标的 D03 闪绘；线段、区域和模态坐标须复核')
        if (not fields.get('FS') or not fields.get('MO')
                or fields.get('TF.FileFunction') != required_side
                or fields.get('TF.FilePolarity') != 'Positive'):
            raise Unsupported('闪绘之前缺少坐标单位、正确面别或正片 X2 声明')
        ref = pad_owner or owner
        if (not dark or not active or not ref or not re.fullmatch(REF, ref)
                or (owner and pad_owner and owner != pad_owner)):
            raise Unsupported('闪绘缺少有效暗色光圈或唯一归属位号')
        if region:
            _skip_region(records)
            regions[ref] += 1
            continue
        if active in zero_tools:
            raise Unsupported('零直径光圈不能作为锡膏闪绘')
        position = tuple(map(int, flash.groups()))
        if position in locations and (ref in scope or locations[position] in scope):
            raise Unsupported('目标位号有同中心重复或与其他位号重叠的闪绘')
        locations[position] = ref
        count[ref] += 1
    # A deliberately depopulated side still needs a complete positive X2 file.
    if not ended or (not locations and not (
            allow_empty and fields.get('FS') and fields.get('MO')
            and fields.get('TF.FileFunction') == required_side
            and fields.get('TF.FilePolarity') == 'Positive')):
        raise Unsupported('缺少有效闪绘或文件结束符')
    return count, fields


def review_stencil(expected, bom, cpl, paths):
    layers, headers, reasons = {}, {}, {}
    for layer, path in paths.items():
        try:
            layers[layer], headers[layer] = _paste_layer(path, layer, expected)
        except Unsupported as exc:
            reasons[layer] = str(exc)
    # A bare TF.SameCoordinates is a declaration, distinct from an absent attribute.
    top, bottom = headers.get('top', {}), headers.get('bottom', {})
    conflicts = [key for key in ('TF.ProjectId', 'TF.SameCoordinates')
                 if key in top and key in bottom and top[key] != bottom[key]]
    if conflicts:
        reasons['pair'] = '顶底层 ' + '、'.join(conflicts) + ' 声明不一致，请核对工程版本和坐标来源。'
    checks = []
    for ref, target in expected.items():
        actual = {'bom_layer': bom.get(ref), 'cpl_layer': cpl.get(ref)}
        actual.update({s: layers[s][ref] if s in layers else None for s in LAYERS})
        listed_layer = target['layer'] if target['role'] == 'fitted' else None
        mismatch = actual['bom_layer'] != listed_layer or actual['cpl_layer'] != listed_layer
        mismatch |= any(actual[s] != target[s] for s in layers)
        status = 'fail' if mismatch else 'needs_review' if reasons else 'pass'
        checks.append({'id': 'stencil/' + ref, 'kind': 'stencil', 'ref': ref,
                       'expected': target, 'actual': actual, 'status': status})
    # A missing positive control prevents declaring the absence of unpopulated pad flashes proven.
    failed_controls = {r['expected']['layer'] for r in checks
                       if r['expected']['role'] == 'fitted' and r['status'] != 'pass'}
    for row in checks:
        if row['status'] == 'pass' and row['expected']['role'] == 'dnp' and failed_controls:
            row['status'] = 'needs_review'
            row['evidence'] = '贴装对照未通过，顶底层空贴证据待复核。'
    summary = Counter(row['status'] for row in checks)
    status = 'fail' if summary['fail'] else 'needs_review' if summary['needs_review'] else 'pass'
    return {'schema': 1, 'status': status, 'summary': {s: summary[s] for s in ('pass', 'fail', 'needs_review')},
            'measurement': '按 X2 归属计数的正片 D03 闪绘，未评估实际钢网加工、几何相交面积或焊接状况。',
            'layer_issues': reasons, 'checks': checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('rules', 'bom', 'cpl', 'top', 'bottom', 'output'):
        parser.add_argument('--' + arg, type=Path, required=True)
    args = parser.parse_args()
    try:
        inputs = (args.rules, args.bom, args.cpl, args.top, args.bottom)
        if args.output.resolve() in {p.resolve() for p in inputs}:
            raise InputError('输出路径与输入相同')
        report = review_stencil(requirements(load(args.rules)), read_placement(args.bom),
                                read_placement(args.cpl), {'top': args.top, 'bottom': args.bottom})
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=args.output.parent, delete=False) as out:
            path = Path(out.name)
            try:
                json.dump(report, out, ensure_ascii=False, indent=2)
                out.write('\n')
                out.close()
                os.replace(path, args.output)
            finally:
                path.unlink(missing_ok=True)
    except (ValueError, OSError, csv.Error) as exc:
        print(f'钢网输入或输出错误：{exc}', file=sys.stderr)
        return 2
    print(f"{report['status']}  {report['summary']}")
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
