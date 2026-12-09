"""Reopen each native project and check the published fault-injection contract."""
import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
SCRIPTS = ROOT / 'skills/eda-board-review/scripts'
CASES = {
    'pins': {'pin/J1/2', 'pin/J1/3'},
    'orientation': {'orientation/J1'},
    'silk': {'silkscreen/J1/0'},
    'bioports': {'pin/J3/1', 'pin/J4/1'},
}


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_report(report, expected):
    by_id = {row['id']: row for row in report['checks']}
    require(len(by_id) == len(report['checks']), '报告含重复检查编号')
    actual = {key for key, row in by_id.items() if row['status'] != 'pass'}
    require(actual == set(expected), f'异常项 {sorted(actual)} 与预期 {sorted(expected)} 不符')
    for key, status in expected.items():
        require(by_id[key]['status'] == status, f'{key} 应为 {status}')
    for key in ('drc/pcb_count', 'drc/sch_count'):
        require(by_id[key]['actual'] == 0, key + ' 未取得零违规结果')
    return by_id


def run_review(snapshot, constraints, output, expected_code):
    result = subprocess.run([sys.executable, str(SCRIPTS / 'review.py'), str(snapshot),
                             str(constraints), '--output', str(output)])
    require(result.returncode == expected_code, f'{output.name} 退出码 {result.returncode}，预期 {expected_code}')
    return read(output)


def check_objects(case, version, snap, rows):
    faulty = version == 'faulty'
    if case == 'pins':
        for ref in ('J1', 'J2'):
            for pin, target in zip('1234', ('GND', 'SDA', 'SCL', 'VDD')):
                actual = target
                if faulty and ref == 'J1' and pin in '23':
                    actual = {'2': 'SCL', '3': 'SDA'}[pin]
                row = rows[f'pin/{ref}/{pin}']
                require(row['expected'] == target and row['actual'] == {'schematic': actual, 'pcb': actual},
                        f'{ref}.{pin} 实测值或约束不符')
    elif case == 'orientation':
        row = rows['orientation/J1']
        require(row['expected']['expected_entry_deg'] == 270, '方向约束应朝下')
        require(row['actual']['side'] == 'top', 'J1 应在顶面')
        require(row['actual']['entry_deg'] == (0 if faulty else 270), '实测入口方向不符')
        require(row['actual']['error_deg'] == (90 if faulty else 0), '相对角度不符')
        nets = dict(zip('123456', ('GND', 'VDD', 'CLK', 'DATA', 'ALERT', 'SENSE')))
        for pin, net in nets.items():
            require(snap['components']['J1']['pins'][pin] == snap['schematic_pins']['J1'][pin] == net,
                    f'旋转对照样例 J1.{pin} 的针序发生变化')
    elif case == 'bioports':
        for i, target in enumerate(('CH1', 'CH2', 'CH3', 'CH4', 'REF', 'DRL'), 1):
            ref = f'J{i}'
            actual = {3: 'CH4', 4: 'CH3'}.get(i, target) if faulty else target
            row = rows[f'pin/{ref}/1']
            require(row['expected'] == target and row['actual'] == {'schematic': actual, 'pcb': actual},
                    f'{ref}.1 导联网络不符')
    else:
        top_marks = [m for m in snap['silkscreen'] if m['side'] == 'top' and m['text'] == 'SENSOR']
        require(len(top_marks) == (1 if faulty else 2), '顶面用途文字计数不符')
        for ref in ('J1', 'J2'):
            row = rows[f'silkscreen/{ref}/0']
            require(row['expected']['text'] == 'SENSOR', '用途丝印约束不符')
            require(len(row['actual']['marks']) == (0 if faulty and ref == 'J1' else 1),
                    f'{ref} 的用途标识归属不符')
            require(any(m['text'] == ref and m['side'] == 'top' for m in snap['silkscreen']),
                    f'{ref} 自身位号必须保留')


def check_stencil(source, version, folder, snap):
    manufacturing = source / 'manufacturing'
    output = folder / 'stencil-report.json'
    command = [sys.executable, str(SCRIPTS / 'stencil.py'), '--rules', str(source / 'stencil.json'),
               '--bom', str(manufacturing / 'bom.csv'), '--cpl', str(manufacturing / 'cpl.csv'),
               '--top', str(manufacturing / version / 'top.gtp'),
               '--bottom', str(manufacturing / version / 'bottom.gbp'), '--output', str(output)]
    faulty = version == 'faulty'
    code = subprocess.run(command).returncode
    require(code == int(faulty), f'{version} 钢网核查退出码 {code}')
    report = read(output)
    rows = {row['ref']: row for row in report['checks']}
    require(len(rows) == len(report['checks']) == 15, '钢网应有 13 个空贴位号及 2 个应装对照')
    for i in range(1, 16):
        ref = f'R{i}'
        row = rows[ref]
        side = 'bottom' if i == 15 else 'top'
        require(snap['components'][ref]['side'] == side, f'{ref} 原生装配面不符')
        require(row['expected']['layer'] == side, f'{ref} 钢网约束面别不符')
        dnp = i <= 13
        expected_status = 'fail' if faulty and dnp else 'pass'
        require(row['status'] == expected_status, f'{ref} 钢网判断应为 {expected_status}')
        top = 2 if i == 14 or (faulty and dnp) else 0
        bottom = 2 if i == 15 else 0
        listed = None if dnp else side
        require(row['actual'] == {'top': top, 'bottom': bottom, 'bom_layer': listed, 'cpl_layer': listed},
                f'{ref} 的钢网证据与装配清单不符')
    alerts = [row['id'] for row in rows.values() if row['status'] != 'pass']
    openings = sum(rows[f'R{i}']['actual']['top'] for i in range(1, 14))
    print(f'已核对 13 个空贴电阻，顶层空贴位号开口 {openings} 个；顶、底面应贴对照均通过', flush=True)
    return {'checks': report['summary'], 'alerts': alerts, 'dnp_top_openings': openings}


def run_case(case, directory, cli):
    source = ROOT / 'examples' / case
    rules = source / 'constraints.json'
    results = []
    for version in ('correct', 'faulty', 'fixed'):
        indexes = list((source / version).rglob('*.eprj3'))
        require(len(indexes) == 1, f'{case}/{version} 应含一个原生工程')
        folder = directory / case / version
        folder.mkdir(parents=True, exist_ok=True)
        snapshot = folder / 'snapshot.json'
        print(f'打开原生工程 {case}/{version}/{indexes[0].name}', flush=True)
        command = [sys.executable, str(SCRIPTS / 'extract.py'), str(indexes[0]), '--output', str(snapshot)]
        if cli:
            command.extend(['--cli', cli])
        subprocess.run(command, check=True)
        expected = {key: 'fail' for key in CASES[case]} if version == 'faulty' else {}
        report = run_review(snapshot, rules, folder / 'report.json', int(bool(expected)))
        rows = check_report(report, expected)
        snap = read(snapshot)
        check_objects(case, version, snap, rows)
        results.append({'case': case, 'version': version, 'status': report['status'],
                        'drc': snap['drc'], 'ratlines': snap['geometry']['ratlines'],
                        'checks': report['summary'], 'alerts': sorted(expected)})
        require(snap['geometry']['ratlines'] == 0, f'{case}/{version} 存在飞线或缺少飞线实测')
        if case == 'bioports':
            results[-1]['stencil'] = check_stencil(source, version, folder, snap)
        print('已核对 ' + (', '.join(sorted(expected)) or '全部对象通过'), flush=True)
    if case == 'orientation':
        changed = copy.deepcopy(read(rules))
        del changed['components']['J1']['orientation']['expected_entry_deg']
        reduced = directory / case / 'missing-direction.json'
        write(reduced, changed)
        output = directory / case / 'missing-direction-report.json'
        report = run_review(directory / case / 'faulty/snapshot.json', reduced, output, 3)
        check_report(report, {'orientation/J1': 'needs_review'})
        results.append({'case': case, 'version': 'missing-direction', 'status': report['status'],
                        'checks': report['summary'], 'alerts': ['orientation/J1']})
        print('已核对 缺少预期进线方向 → 需确认', flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=CASES, help='只复现指定案例')
    parser.add_argument('--cli', help='嘉立创 EDA 专业版 CLI，可改用 EDA_CLI 环境变量')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'results')
    args = parser.parse_args()
    cases = [args.case] if args.case else CASES
    directory = args.output_dir.resolve()
    require(not directory.is_relative_to(ROOT / 'examples'), '输出目录须在工程示例之外')
    for case in cases:
        results = run_case(case, directory, args.cli)
        write(directory / case / 'benchmark.json', results)
    print(f'验收通过，共 {len(cases)} 个案例。', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f'验收中断：{exc}')
