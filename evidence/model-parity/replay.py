"""Replay one untouched vendor answer against all four public board cases."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

CASES = ('pins', 'orientation', 'silk', 'bioports')
VERSIONS = ('correct', 'faulty', 'fixed')


def load(path):
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f'Duplicate JSON key: {key}')
            result[key] = value
        return result
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def by_check(report):
    checks = {row['id']: row for row in report['checks']}
    if len(checks) != len(report['checks']):
        raise ValueError('Duplicate check IDs')
    return {**report, 'checks': checks}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('repo', type=Path, help='Contest repository that contains the pinned tools and public cases')
    p.add_argument('snapshots', type=Path, help='Native snapshot root from verify_examples.py or archived evidence')
    p.add_argument('answer', type=Path, help='Original vendor text containing JSON')
    p.add_argument('output', type=Path, help='Destination for the compact replay record')
    args = p.parse_args()
    repo = args.repo
    evidence = repo / 'evidence'
    scripts = repo / 'skills/eda-board-review/scripts'
    examples = repo / 'examples'
    model = load(args.answer)
    expected_keys = {*CASES, 'stencil'}
    golds = {key: load(examples / ('bioports/stencil.json' if key == 'stencil'
                                    else f'{key}/constraints.json')) for key in expected_keys}
    matched = {key: isinstance(model, dict) and model.get(key) == gold for key, gold in sorted(golds.items())}
    result = {'answer_sha256': sha(args.answer), 'validator_sha256': {
              name: sha(scripts / name) for name in ['review.py', 'stencil.py']},
              'exact_rule_match': matched, 'runs': [], 'pass': False}
    if not isinstance(model, dict) or set(model) != expected_keys:
        result['input_error'] = 'Expected exactly pins, orientation, silk, bioports and stencil at the top level'
        result['received_keys'] = sorted(model) if isinstance(model, dict) else None
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        return 1
    results = result['runs']
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for code, rules in model.items():
            target = stage / (code + '.json')
            target.write_text(json.dumps(rules, ensure_ascii=False), encoding='utf-8')
        for check in (*CASES, 'stencil'):
            case = 'bioports' if check == 'stencil' else check
            for version in VERSIONS:
                directory = args.snapshots / case / version
                out = stage / 'report.json'
                rules = stage / (check + '.json')
                if check == 'stencil':
                    title = 'stencil-report.json'
                    manufacturing = examples / case / 'manufacturing'
                    cmd = [scripts / 'stencil.py', '--rules', rules, '--bom', manufacturing / 'bom.csv',
                           '--cpl', manufacturing / 'cpl.csv', '--top', manufacturing / version / 'top.gtp',
                           '--bottom', manufacturing / version / 'bottom.gbp']
                else:
                    title = 'report.json'
                    cmd = [scripts / 'review.py', directory / 'snapshot.json', rules]
                baseline = by_check(load(evidence / case / version / title))
                expected_code = {'pass': 0, 'fail': 1, 'needs_review': 3}[baseline['status']]
                code = subprocess.run([sys.executable, *cmd, '--output', out], stdout=subprocess.DEVNULL).returncode
                if code not in (0, 1, 3):
                    results.append({'case': check, 'version': version, 'exit_code': code, 'expected_exit_code': expected_code,
                                    'input_error': 'Validator rejected this input', 'identical_to_published': False})
                    continue
                new = by_check(load(out))
                alerts = sorted(key for key, row in new['checks'].items() if row['status'] != 'pass')
                record = {'case': check, 'version': version, 'exit_code': code, 'expected_exit_code': expected_code,
                          'summary': new['summary'], 'alerts': alerts, 'identical_to_published': new == baseline}
                if check != 'stencil':
                    record['snapshot_sha256'] = sha(directory / 'snapshot.json')
                results.append(record)
    result['pass'] = all(matched.values()) and all(
        r['identical_to_published'] and r['exit_code'] == r['expected_exit_code'] for r in results)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
