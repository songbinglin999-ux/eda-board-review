"""Reconcile JLC PCB/SMT web tables with independently transcribed report tables."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

from review import InputError, load, mapping
from stencil import read_placement, reference


# Observed table layout. A changed template needs review, not an inferred zero.
PCB = """锐角拐线 BGA焊盘 走线距板边 走线间距 同网络走线间距 线距铜皮 裸线头 线宽 mark点 焊盘距外型线
盘到线 焊盘距焊盘 盘到铜皮 PTH孔到线 焊盘孔环 插件焊盘距贴片焊盘 VIA孔到焊盘 阻焊桥 开窗露线 碎线填充
焊盘负开窗 丝印距焊盘 丝印距孔 丝印线条宽度 不同网络盲埋孔间距 丢失PTH孔 不同层盲埋孔近孔 PTH孔间距
Pth无Pad 短槽检测 测量槽宽 过孔与插件孔的间距 Via无Pad 无连接过孔""".split()
SMT = """元件插件尺寸过大预警 元件碰撞预警 元件距元件 元件距板边的距离 元件焊脚到孔的距离 元件遮挡丝印
元件焊盘间距 元件与板框相交 PIN脚内边界 PIN脚左边界 PIN脚无焊盘 PIN脚外边界 PIN脚右边界
元件插件尺寸过小预警 元件插件孔对齐 元件插件孔重叠预警 元件插脚无孔 焊脚和焊盘相交区域""".split()
HOLE = '孔落在焊盘上'
HEADINGS = {'分析项目', '统计', '操作', '详情', '线路层分析', '阻焊层分析', '丝印层分析', '钻孔层分析', '元件组装分析'}
ROW = re.compile(r'^([^\s,]+)\s+([0-9]+)\s*,\s*([0-9]+)\s*,\s*([0-9]+)$', re.MULTILINE)
SOURCES = ('web', 'pdf')
DOMAINS = ('pcb', 'smt')
FILES = ('gerber', 'bom', 'cpl', 'pdf')


def table(path, domain, source, expected_hash):
    expected = set(PCB if domain == 'pcb' else SMT)
    if domain == 'pcb' and source == 'pdf':
        expected.add(HOLE)
    rows, issues = {}, []
    if path.is_file():
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            issues.append('转录表摘要缺失或与本轮记录不同')
        text = raw.decode('utf-8-sig')
        # The copied web table may break even the commas onto separate lines.
        lines = [s.strip() for s in text.splitlines() if s.strip() and s.strip() not in HEADINGS]
        body = '\n'.join(lines)
        end = 0
        for match in ROW.finditer(body):
            if body[end:match.start()].strip():
                issues.append('含无法解析的行或未完成状态')
            rule = match[1]
            if rule in rows:
                raise InputError(f'{path.name} 重复项目 {rule}')
            rows[rule] = list(map(int, match.groups()[1:]))
            end = match.end()
        if body[end:].strip():
            issues.append('末行不完整或含额外内容')
    if missing := expected - rows.keys():
        issues.append('缺项：' + '、'.join(sorted(missing)))
    extra = rows.keys() - expected
    if domain == 'pcb':
        extra.discard(HOLE)
    if extra:
        issues.append('新增项目需核对模板：' + '、'.join(sorted(extra)))
    counts = [sum(row[i] for row in rows.values()) for i in range(3)]
    if not any(counts):
        issues.append('无有效统计，可能是加载中的全零占位表')
    return dict(rows=rows, counts=counts if rows else None, issues=issues)


def capture(folder):
    run = mapping(load(folder / 'run.json'), 'run')
    if type(run.get('schema')) is not int or run['schema'] != 1:
        raise InputError('需要 schema 1 的 DFM 记录')
    hashes = mapping(run.get('table_sha256', {}), 'table_sha256')
    tables = {domain: {src: table(folder / f'{src}-{domain}.txt', domain, src, hashes.get(f'{src}-{domain}'))
                       for src in SOURCES} for domain in DOMAINS}
    return run, tables


def assembly(bom, cpl, matched):
    refs = set()
    with bom.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if 'Designator' not in fields or len(set(fields)) != len(fields):
            raise InputError('BOM 需要唯一的 Designator 列')
        for row in reader:
            if None in row or None in row.values():
                raise InputError('BOM 行宽错误')
            group = [reference(ref.strip()) for ref in row['Designator'].split(',')]
            if len(set(group)) != len(group) or refs.intersection(group):
                raise InputError('BOM 位号重复')
            if 'Quantity' in row and row['Quantity'].strip() != str(len(group)):
                raise InputError('BOM 数量和位号数不符')
            refs.update(group)
    placements = read_placement(cpl)
    return {'bom_only': sorted(refs - placements.keys()), 'cpl_only': sorted(placements.keys() - refs),
            'bom': len(refs), 'cpl': len(placements), 'matched_smt': matched,
            'verified': bool(refs) and refs == placements.keys() and type(matched) is int and matched == len(refs)}


def digest(path):
    if not path.is_file() or not path.stat().st_size:
        raise InputError(f'{path} 缺失或为空')
    with path.open('rb') as stream:
        return stream_hash(stream)


def stream_hash(stream):
    sha = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        sha.update(chunk)
    return sha.hexdigest()


def members(path):
    result = {}
    with zipfile.ZipFile(path) as archive:
        for item in archive.infolist():
            if item.is_dir():
                continue
            if item.filename in result or item.flag_bits & 1:
                raise InputError('制板包有重名或加密文件')
            with archive.open(item) as stream:
                result[item.filename] = stream_hash(stream)
    if not result:
        raise InputError('制板包为空')
    return result


def compare_rows(old, new):
    # Counts are per rule. Equal counts do not identify individual pins.
    delta = {}
    for rule in sorted(old.keys() & new.keys()):
        a, b = old[rule][:2], new[rule][:2]
        if any(a + b):
            state = ('new' if not any(a) else 'now_zero' if not any(b) else
                     'unchanged' if a == b else 'changed')
            delta[rule] = {'before': a, 'after': b, 'state': state}
    return delta


def joint_delta(tables, source):
    # Track both directions even when danger becomes warning, or totals cancel.
    result = {'increased': [], 'decreased': [], 'missing': []}
    for domain in DOMAINS:
        delta = tables[domain][source].get('delta')
        if delta is None:
            result['missing'].append(domain)
            continue
        for rule, item in delta.items():
            for i, level in enumerate(('danger', 'warning')):
                change = item['after'][i] - item['before'][i]
                if change:
                    result['increased' if change > 0 else 'decreased'].append(
                        dict(domain=domain, rule=rule, level=level, change=change))
    result['opposite_changes'] = any(a['domain'] != b['domain'] for a in result['increased']
                                     for b in result['decreased'])
    return result


def drc_status(check):
    counts = mapping(check.get('counts', {}), 'DRC.counts')
    values = [counts.get(k) for k in ('schematic', 'pcb', 'ratlines')]
    if check.get('status') == 'fail' or any(type(n) is int and n > 0 for n in values):
        return 'fail'
    if (check.get('status') == 'pass' and check.get('native_zero') is True
            and type(check.get('schema')) is int and check['schema'] == 1
            and all(type(n) is int and n == 0 for n in values)):
        return 'pass'
    return 'needs_review'


def closure(folder, files, baseline=None, drc=None, baseline_gerber=None, land_report=None, thermal_report=None):
    if baseline_gerber and not (baseline and files.get('gerber')):
        raise InputError('逐文件对比需要 --baseline 和 --gerber')
    run, tables = capture(folder)
    issues = []
    changes = None
    if run.get('completed') is not True:
        issues.append('未确认网页本轮分析完成')
    for key in ('task', 'board', 'process', 'pdf_process'):
        if not isinstance(run.get(key), str) or not run[key].strip():
            issues.append(f'缺少 {key}')
    if run.get('process') != run.get('pdf_process'):
        issues.append('目标工艺与报告表头不同，需按目标工艺复检')
    expected = mapping(run.get('sha256', {}), 'sha256', FILES)
    hashes = {key: digest(path) for key, path in files.items() if path}
    for key in FILES:
        if not hashes.get(key) or hashes[key] != expected.get(key):
            issues.append(f'{key} 缺少上传记录或文件摘要不一致')
    if len(hashes) != len(set(hashes.values())):
        issues.append('不同用途的输入文件内容相同')
    placement = None
    if files.get('bom') and files.get('cpl'):
        placement = assembly(files['bom'], files['cpl'], run.get('matched_smt'))
        if not placement['verified']:
            issues.append('BOM、CPL 位号或在线匹配位数不一致')
    if baseline:
        previous, old = capture(baseline)
        comparable = (run.get('completed') is True and previous.get('completed') is True and
                      previous.get('task') and run.get('task') and
                      previous['task'] != run.get('task') and
                      all(run.get(k) and run[k] == previous.get(k) for k in ('board', 'process', 'pdf_process', 'matched_smt')))
        if not comparable:
            issues.append('基线任务、板卡变体或工艺不可比')
        if baseline_gerber and comparable:
            prior_hashes = mapping(previous.get('sha256', {}), 'baseline.sha256')
            if digest(baseline_gerber) != prior_hashes.get('gerber') or hashes['gerber'] != expected.get('gerber'):
                issues.append('两轮制板包未通过摘要核验，跳过逐文件对比')
            else:
                before, after = members(baseline_gerber), members(files['gerber'])
                common = before.keys() & after.keys()
                changes = dict(added=sorted(after.keys() - common), removed=sorted(before.keys() - common),
                               changed=sorted(k for k in common if before[k] != after[k]),
                               identical=sorted(k for k in common if before[k] == after[k]))
    for domain, data in tables.items():
        web, pdf = data['web']['rows'], data['pdf']['rows']
        data['differences'] = {k: dict(web=web.get(k), pdf=pdf.get(k)) for k in sorted(web.keys() | pdf.keys())
                               if web.get(k) != pdf.get(k)}
        data['open_rules'] = sorted(k for k in web.keys() | pdf.keys()
                                   if any(web.get(k, [])[:2]) or any(pdf.get(k, [])[:2]))
        # Some web builds omit the PDF-only drill-on-land rule. Keep it
        # visible; a clean supplementary PDF row is not a conflicting count.
        incomplete = any(rule in web and rule in pdf for rule in data['differences'])
        for src in SOURCES:
            part = data[src]
            incomplete |= bool(part['issues'])
            if baseline:
                prior = old[domain][src]
                if comparable and not prior['issues'] and not part['issues'] and prior['rows'].keys() == part['rows'].keys():
                    part['delta'] = compare_rows(prior['rows'], part['rows'])
                else:
                    part['issues'].append('该来源无法完整对比基线')
                    incomplete = True
        data['status'] = 'fail' if data['open_rules'] else 'needs_review' if incomplete or issues else 'pass'
    states = {data['status'] for data in tables.values()}
    report = dict(schema=1, task=run.get('task'), board=run.get('board'), process=run.get('process'),
                  pdf_process=run.get('pdf_process'), sha256=hashes, assembly=placement, issues=issues,
                  domains=tables, scope='嘉立创 PCB 和 SMT 的网页及报告转录统计，不代表整板放行')
    if baseline:
        report['baseline_task'] = previous.get('task')
        report['joint_delta'] = {src: joint_delta(tables, src) for src in SOURCES}
        if changes is not None:
            report['gerber_delta'] = changes
    if drc is not None:
        native = mapping(load(drc), 'DRC')
        reopened = mapping(native.get('reopened', {}), 'DRC.reopened')
        states.update((drc_status(native), drc_status(reopened)))
        report['drc'] = {'status': drc_status(native), 'counts': native.get('counts'),
                         'reopened': drc_status(reopened), 'reopened_counts': reopened.get('counts')}
    for kind, path in (('land', land_report), ('thermal', thermal_report)):
        if not path:
            continue
        extra = mapping(load(path), kind)
        checks = extra.get('checks')
        if type(extra.get('schema')) is not int or extra['schema'] != 1 or not checks or not isinstance(
                checks, list if kind == 'land' else dict):
            raise InputError(f'{kind} 专项报告格式错误或缺少检查项')
        items = checks if kind == 'land' else checks.values()
        statuses = [extra.get('status')] + [mapping(row, kind).get('status') for row in items]
        if kind == 'land' and extra.get('board') != run.get('board'):
            statuses.append('needs_review')
            issues.append('焊盘报告与 DFM 板型或装配变体不同')
        status = 'fail' if 'fail' in statuses else 'pass' if all(s == 'pass' for s in statuses) else 'needs_review'
        states.add(status)
        report[kind] = dict(status=status, items=len(checks), sha256=digest(path))
    report['status'] = 'fail' if 'fail' in states else 'needs_review' if 'needs_review' in states else 'pass'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='本轮 run.json 和四份统计表所在目录')
    for key in FILES:
        parser.add_argument('--' + key, type=Path)
    parser.add_argument('--baseline', type=Path, help='修前记录目录')
    parser.add_argument('--baseline-gerber', type=Path, help='修前制板 ZIP，逐文件比对实际内容')
    parser.add_argument('--drc', type=Path, help='另计入 drc_closure.py 的原生重开结果')
    parser.add_argument('--land-report', type=Path, help='同版 land_coverage.py 结果')
    parser.add_argument('--thermal-report', type=Path, help='同版 thermal_review.py 结果')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    files = {k: getattr(args, k) for k in FILES}
    try:
        if args.output.exists():
            raise InputError('请使用新的报告路径，保留原始证据和历史轮次')
        report = closure(args.folder, files, args.baseline, args.drc, args.baseline_gerber,
                         args.land_report, args.thermal_report)
        payload = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(payload + '\n')
    except (ValueError, OSError, csv.Error, RecursionError, zipfile.BadZipFile, NotImplementedError) as error:
        print(f'DFM 复核输入或输出错误：{error}', file=sys.stderr)
        return 2
    for domain, data in report['domains'].items():
        print(domain.upper(), data['status'], '红/黄/良好', *(f"{src}={data[src]['counts']}" for src in SOURCES))
        for src in SOURCES:
            for issue in data[src]['issues']:
                print(src, issue)
        if data['differences']:
            print('来源差异', '、'.join(data['differences']))
        if data['open_rules']:
            print('未清零', '、'.join(data['open_rules']))
            stalled = sorted({k for src in SOURCES for k, item in data[src].get('delta', {}).items()
                              if item['state'] == 'unchanged'})
            if stalled:
                print('报告红黄数未变，核对实际对象并检查改法是否针对根因', '、'.join(stalled))
    for issue in report['issues']:
        print(issue)
    for src, delta in report.get('joint_delta', {}).items():
        if delta['missing']:
            print(src, '无法完成双项对比，资料不全或不可比', *delta['missing'])
        if delta['opposite_changes']:
            print(src, 'PCB 与 SMT 一项改善、另一项出现增加，须核对关联对象，禁止抵消')
        for item in delta['increased']:
            print(src, item['domain'].upper(), item['rule'], item['level'], '+' + str(item['change']))
    if 'gerber_delta' in report:
        print('制板包逐文件对比', report['gerber_delta'])
    if args.drc:
        print('DRC', report['drc'])
    else:
        print('未合并原生 DRC')
    for kind in ('land', 'thermal'):
        print(kind, report.get(kind, '未纳入专项结果'))
    print(report['status'], args.output)
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
