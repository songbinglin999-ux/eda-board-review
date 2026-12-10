import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills' / 'eda-board-review' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from compare import compare
from review import InputError


def pin(number, status, expected='SDA'):
    return dict(id=f'pin/J1/{number}', ref='J1', pin=str(number), kind='pin',
                expected=expected, status=status)


def report(*rows):
    statuses = [row['status'] for row in rows]
    status = 'fail' if 'fail' in statuses else 'needs_review' if 'needs_review' in statuses else 'pass'
    return dict(schema=1, status=status, checks=list(rows))


class CompareTests(unittest.TestCase):
    def test_transitions_match_id_across_reordered_rows(self):
        before = report(pin(1, 'fail'), pin(2, 'fail'), pin(3, 'pass'), pin(4, 'fail'),
                        pin(5, 'needs_review'), pin(6, 'needs_review'), pin(7, 'pass'))
        after = report(pin(7, 'pass'), pin(6, 'fail'), pin(5, 'pass'), pin(4, 'needs_review'),
                       pin(3, 'fail'), pin(2, 'fail'), pin(1, 'pass'))
        result = compare(before, after)
        ids = {k: [c['id'] for c in rows] for k, rows in result['groups'].items()}
        self.assertEqual(ids, dict(recovered=['pin/J1/1'], remaining=['pin/J1/2'],
                                  new_findings=['pin/J1/3', 'pin/J1/6'], needs_review=['pin/J1/4'],
                                  confirmed=['pin/J1/5'], constraint_changes=[]))
        self.assertEqual(result['summary']['unchanged_pass'], 1)

    def test_changed_or_missing_requirement_never_counts_as_recovered(self):
        before = report(pin(1, 'fail'), pin(2, 'fail'))
        after = report(pin(1, 'pass', 'SCL'), pin(3, 'fail'))
        groups = compare(before, after)['groups']
        self.assertEqual(groups['recovered'], [])
        changed, removed, added = groups['constraint_changes']
        self.assertEqual((changed['reason'], removed['reason'], added['reason']),
                         ('expected_changed', 'removed', 'added'))
        self.assertEqual((changed['before']['expected'], changed['after']['expected']), ('SDA', 'SCL'))
        self.assertIsNone(removed['after'])
        self.assertEqual(added['after']['status'], 'fail')

    def test_invalid_reports_rejected(self):
        item = pin(1, 'pass')
        valid = report(item)
        for bad in (report(item, item), dict(valid, status='unknown'),
                    report(dict(item, status='unknown')), report(dict(item, id=[])),
                    report(dict(item, id='pin/J1/2')), report(dict(item, id='')),
                    report(dict(item, kind='silkscreen', id='silkscreen/J1/-1'))):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                compare(valid, bad)

    def test_electrical_supply_change_is_a_constraint_change(self):
        evidence = ROOT / 'evidence' / 'electrical'
        before = json.loads((evidence / 'out-of-spec.json').read_text())
        after = json.loads((evidence / 'nominal.json').read_text())
        summary = compare(before, after)['summary']
        self.assertEqual((summary['constraint_changes'], summary['recovered']), (2, 0))
        after['checks'][0]['expected']['id'] = 'unrelated'
        with self.assertRaises(InputError):
            compare(before, after)

    def test_cli_writes_comparison_and_refuses_input_aliases(self):
        with tempfile.TemporaryDirectory() as folder:
            before, after, delta = (Path(folder) / name for name in ('before.json', 'after.json', 'delta.json'))
            before.write_text(json.dumps(report(pin(2, 'fail'), pin(3, 'fail'))))
            after.write_text(json.dumps(report(pin(2, 'pass'), pin(3, 'pass'))))
            cli = [sys.executable, str(SCRIPTS / 'compare.py'), str(before), str(after), '--output']
            run = subprocess.run(cli + [str(delta)], capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(delta.read_text())
            self.assertEqual([item['id'] for item in result['groups']['recovered']], ['pin/J1/2', 'pin/J1/3'])
            alias = Path(folder) / 'alias.json'
            os.link(before, alias)
            for target in (before, after, alias):
                original = target.read_bytes()
                self.assertEqual(subprocess.run(cli + [str(target)], capture_output=True).returncode, 2)
                self.assertEqual(target.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
