"""Replay published board snapshots and compare the public Markdown scorecard."""
import argparse
import hashlib
from pathlib import Path
import sys
import tempfile

from verify_examples import CASES, ROOT, SCRIPTS, check_objects, check_report, check_stencil, read, require

sys.path.insert(0, str(SCRIPTS))
from harness import check as harness_check
from review import review

EVIDENCE = ROOT / 'evidence'
CARD = EVIDENCE / 'scorecard/README.md'


def replay(case, tmp):
    source = ROOT / 'examples' / case
    rules = read(source / 'constraints.json')
    results = {}
    for version in ('correct', 'faulty', 'fixed'):
        snap = read(EVIDENCE / case / version / 'snapshot.json')
        expected = CASES[case] if version == 'faulty' else set()
        report = review(snap, rules)
        rows = check_report(report, dict.fromkeys(expected, 'fail'))
        check_objects(case, version, snap, rows)
        require(snap['geometry']['ratlines'] == 0, f'{case}/{version} 飞线未清零')
        require(report['status'] == ('fail' if expected else 'pass'), f'{case}/{version} 状态不符')
        alerts = [r['id'] for r in rows.values() if r['status'] == 'fail']
        if case == 'bioports':
            alerts.extend(check_stencil(source, version, tmp, snap)['alerts'])
        results[version] = alerts
    return results


def pair(label, right, failed):
    base = EVIDENCE / 'orientation/mounting'
    rule = read(ROOT / 'examples/harness/pair.json')
    report = harness_check(rule, {'A': read(base / 'top.json'), 'B': read(base / right)})
    errors = [r['id'] for r in report['checks'] if r['status'] == 'fail']
    pending = [r['id'] for r in report['checks'] if r['status'] == 'needs_review']
    require(errors == failed and pending == (['i2c'] if failed else []), f'{label} 线束告警不符')
    require(report['status'] == ('fail' if failed else 'pass'), f'{label} 线束状态不符')
    require(sum(r['id'].startswith('wire/') and r['status'] == 'pass' for r in report['checks']) == 6,
            f'{label} 应核对六根线的信号角色')
    return f"| {label} | {report['status']} | {', '.join(errors) or '无'} | {', '.join(pending) or '无'} |"


def dashboard():
    for filename, digest in read(EVIDENCE / 'input-sha256.json').items():
        path = (ROOT / filename).resolve()
        require(path.is_relative_to(ROOT / 'examples'), '输入清单只能引用公开示例')
        require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, f'{filename} 与已登记输入不符')

    lines = ['# 审板复验看板', '',
             '## 离线已跑 · 四组受控案例', '',
             '逐项重算 [12 份快照](../README.md)，核对检查编号、预期值和实测值。钢网另读 BOM、CPL 和两面锡膏文件。',
             '故障数按检查项统计。空贴的 13 个位号属于同一类问题，共 26 个多余开口。', '',
             '| 案例 | 正确版告警 | 注入项 | 命中项 | 修正版残留 |',
             '|---|---:|---:|---:|---:|']
    labels = {'pins': '工作站针序', 'orientation': '排线入口', 'silk': '用途丝印', 'bioports': '导联与空贴钢网'}
    totals = [0, 0, 0, 0]
    with tempfile.TemporaryDirectory() as directory:
        for case in CASES:
            alerts = replay(case, Path(directory))
            expected = CASES[case].copy()
            if case == 'bioports':
                expected.update(f'stencil/R{i}' for i in range(1, 14))
            require(set(alerts['faulty']) == expected, f'{case} 注入项不符')
            row = [len(alerts['correct']), len(expected), len(alerts['faulty']), len(alerts['fixed'])]
            totals = [a + b for a, b in zip(totals, row)]
            lines.append(f"| [{labels[case]}](../{case}/benchmark.json) | " + ' | '.join(map(str, row)) + ' |')
    lines.append('| 合计 | ' + ' | '.join(map(str, totals)) + ' |')
    lines.extend(['', '## 离线已跑 · 两个教学模块', '',
                  '[同型号模块装配组合](../../examples/harness/pair.json)使用公开快照，线号及总线预算为演算输入。'
                  '两版的六根线信号均对应，翻面版需先纠正本体面再验总线。', '',
                  '| 装配 | 实际判定 | 不符编号 | 暂缓项 |', '|---|---|---|---|',
                  pair('A 顶装、B 顶装', 'top.json', []),
                  pair('A 顶装、B 翻面', 'back.json', ['board/B/mounting/J2'])])

    archive = read(EVIDENCE / 'external/sparkfun-sen15440/report.json')
    require(archive['summary'] == {'pass': 8, 'fail': 0, 'needs_review': 2}, '外部归档记录已变化')
    lines.extend(['', '## 其他证据与未跑项', '',
                  '| 范围 | 本看板状态 | 能说明什么 |', '|---|---|---|',
                  '| [SparkFun SEN-15440](../external/sparkfun-sen15440/README.md) | 已归档 | '
                  '参赛团队核对第三方公开板，8 针相符，2 项原生 DRC 待核。未植入故障，不计入上表。 |',
                  '| [嘉立创桌面 CLI](../../verify_examples.py) | 本轮离线未跑 | '
                  '只读取既有快照，原生重开需在安装了 EDA 的主机另验。 |',
                  '| 外部团队独立盲测、在线 PCB 与 SMT DFM、样机测量 | 本轮离线未跑 | 不从教学案例推算实际工程准确率。 |',
                  '', '## 本地复验', '',
                  '在仓库根目录用 Python 3.9 以上版本运行。仅需标准库，单元测试还会调用 Git。', '',
                  '```sh', 'python3 -B -m unittest discover -s tests', 'python3 -B verify_dashboard.py --check', '```', '',
                  '看板由 [verify_dashboard.py](../../verify_dashboard.py) 生成。修改公开基准后，核实结果再用 '
                  '`python3 -B verify_dashboard.py --write` 更新本页。提交前检查差异。', '',
                  '[提交脱敏反馈](https://github.com/songbinglin999-ux/eda-board-review/issues/new?template=feedback.yml)'
                  '时请只写公开样例或匿名文字。严禁上传原板或私有数据。', ''])
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    content = dashboard()
    if args.write:
        CARD.write_text(content, encoding='utf-8')
    else:
        require(CARD.read_text(encoding='utf-8') == content, '看板与重放结果不一致，请核实后更新')
    print('四组教学案例与两种线束装配均符合预期。')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f'看板复验失败：{exc}')
