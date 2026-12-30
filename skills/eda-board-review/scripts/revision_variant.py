"""Check delivered placement lists and X2 paste presence against a selected variant."""
from collections import Counter
import csv
from pathlib import Path

from review import InputError, mapping, name, number
from stencil import LAYERS, Unsupported, _paste_layer, reference


def _placements(path, kind):
    entries = {}
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.DictReader(stream, strict=True)
        fields = rows.fieldnames or []
        required = {'Designator', 'Layer'}
        if kind == 'bom':
            required.add('MPN')
        if len(set(fields)) != len(fields) or not required.issubset(fields):
            raise InputError(f'{kind} 缺列或重复列，必需列为 {sorted(required)}')
        for row in rows:
            if None in row or None in row.values():
                raise InputError(f'{kind} 行宽错误')
            side = row['Layer'].strip().lower()
            if side not in LAYERS:
                raise InputError(f'{kind} 未知面别 {side!r}')
            refs = row['Designator'].split(',')
            if kind == 'cpl' and len(refs) != 1:
                raise InputError('CPL 每行须为单一位号')
            if 'Quantity' in row and row['Quantity'].strip() != str(len(refs)):
                raise InputError(f'{kind} 数量与位号数不符')
            pose = None
            if kind == 'cpl' and all(row.get(k) for k in ('Mid X', 'Mid Y', 'Rotation')):
                pose = [number(float(row[k]), k) for k in ('Mid X', 'Mid Y', 'Rotation')]
            for value in refs:
                ref = reference(value.strip())
                if ref in entries:
                    raise InputError(f'{kind} 重复位号 {ref}')
                entries[ref] = (side, row['MPN'].strip() if 'MPN' in row else None, pose)
    return entries


def audit_variant(parts, fitted, files=None):
    """Compare all fitted positions, SMT-only CPL, and attributed flashes on both sides."""
    lists = ('bom', 'cpl', 'assembly')
    files = mapping({} if files is None else files, 'files', lists + LAYERS)
    if not parts or not fitted <= parts.keys():
        raise InputError('装配变体含未知位号或设计为空')
    for ref, part in parts.items():
        if part.get('mount') not in ('smd', 'tht') or part.get('side') not in LAYERS:
            raise InputError(f'{ref} 未知贴装类型或面别')
    smd = {ref for ref in fitted if parts[ref]['mount'] == 'smd'}
    issues, counts, flashes, headers, regions = [], {}, {}, {}, {}
    sources = {}

    def issue(code, refs, detail, status='fail'):
        issues.append(dict(code=code, status=status, refs=sorted(refs), detail=detail))

    for kind in lists + LAYERS:
        path = files.get(kind)
        if path is not None and not isinstance(path, Path):
            path = Path(name(path, kind))
        if path is None or not path.is_file():
            issue(kind + '_unavailable', [], f'缺少 {kind} 文件', 'needs_review')
            continue
        if kind in lists:
            for other, source in sources.items():
                if source.samefile(path):
                    issue('shared_list', [], f'{kind} 与 {other} 为同一文件，需独立确认', 'needs_review')
            sources[kind] = path
            actual = _placements(path, kind)
            counts[kind] = len(actual)
            expected = smd if kind == 'cpl' else fitted
            if expected - actual.keys():
                issue(kind + '_missing', expected - actual.keys(), f'{kind} 遗漏应装位号')
            if actual.keys() - expected:
                issue(kind + '_extra', actual.keys() - expected, f'{kind} 多出非本变体应装位号')
            unverified = []
            for ref in sorted(expected & actual.keys()):
                side, mpn, pose = actual[ref]
                target = parts[ref]
                if kind == 'cpl' and 'rotation_deg' in target:
                    wanted = [target.get(k) for k in ('x_mm', 'y_mm', 'rotation_deg')]
                    if pose is None or None in wanted:
                        unverified.append(ref)
                    else:
                        if any(abs(pose[i] - wanted[i]) > 1e-6 for i in (0, 1)):
                            issue('cpl_position', [ref], f'封装原点应为 {wanted[:2]}，实际 {pose[:2]} mm')
                        if abs((pose[2] - wanted[2] + 180) % 360 - 180) > 1e-6:
                            issue('cpl_rotation', [ref], f'旋转应为 {wanted[2]}°，实际 {pose[2]}°')
                if side != target['side']:
                    issue(kind + '_side', [ref], f"{kind} 应为 {target['side']}，实际 {side}")
                if mpn is not None:
                    if not mpn or not target.get('mpn'):
                        issue(kind + '_mpn_unknown', [ref], f'{kind} 缺料号依据', 'needs_review')
                    elif mpn != target['mpn']:
                        issue(kind + '_mpn', [ref], f"{kind} 应为 {target['mpn']}，实际 {mpn}")
            if unverified:
                issue('cpl_pose', unverified, '缺少同一顶视基准下的封装原点或转角', 'needs_review')
            continue

        expected = {ref for ref in smd if parts[ref]['side'] == kind}
        skipped = Counter()
        try:
            actual, headers[kind] = _paste_layer(path, kind, parts, allow_empty=not expected, regions=skipped)
        except Unsupported as exc:
            issue(kind + '_unsupported', [], str(exc), 'needs_review')
            continue
        flashes[kind] = dict(actual)
        counts[kind] = sum(actual.values())
        if skipped:
            regions[kind] = dict(skipped)
            issue('paste_regions', skipped, f'{kind} 另有区域图形，闪绘数不代表总开口数', 'needs_review')
        missing = expected - actual.keys() - skipped.keys()
        if missing:
            issue('paste_missing', missing, f'{kind} 应贴片位号无闪绘')
        if actual.keys() - fitted:
            issue('paste_extra', actual.keys() - fitted, f'{kind} 空贴或未知位号仍有闪绘')
        if actual.keys() & (fitted - smd):
            issue('paste_tht', actual.keys() & (fitted - smd), f'{kind} 插件存在锡膏，核对通孔回流', 'needs_review')
        wrong = (actual.keys() & smd) - expected
        if wrong:
            issue('paste_side', wrong, f'贴片位号在 {kind} 错面闪绘')

    if len(headers) == 2:
        top, bottom = headers['top'], headers['bottom']
        for key in ('TF.ProjectId', 'TF.SameCoordinates'):
            if key in top and key in bottom and top[key] != bottom[key]:
                issue('paste_pair', [], f'顶底层 {key} 声明不一致', 'needs_review')
        if not flashes['top'] or not flashes['bottom']:
            if not smd or not top.get('TF.ProjectId') or not bottom.get('TF.ProjectId'):
                issue('paste_control', [], '空白面需两面同工程标识和另一面应装对照', 'needs_review')

    status = 'fail' if any(i['status'] == 'fail' for i in issues) else 'needs_review' if issues else 'pass'
    return dict(status=status, issues=issues, fitted=len(fitted), smd=len(smd),
                dnp=sorted(parts.keys() - fitted), counts=counts, flashes=flashes, regions=regions)
