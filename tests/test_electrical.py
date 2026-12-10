import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/eda-board-review/scripts'
SNAPSHOT = ROOT / 'evidence/orientation/correct/snapshot.json'
EXAMPLES = ROOT / 'examples/electrical'
sys.path.insert(0, str(SCRIPTS))
from electrical import review
from review import InputError


class ElectricalTest(unittest.TestCase):
    def setUp(self):
        self.snapshot = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
        self.rules = json.loads((EXAMPLES / 'nominal.json').read_text(encoding='utf-8'))
        self.adc, self.logic = self.rules['checks']

    def test_archived_cli_reports(self):
        cases = [
            ('nominal', 0, 'pass', [(0.125, 0.05), (0.4, 0.4)]),
            ('out-of-spec', 1, 'fail', [(0.125, -0.25), (1.1, -1.1)]),
            ('missing', 3, 'needs_review', [(0.125, None), (None, None)]),
        ]
        with tempfile.TemporaryDirectory() as directory:
            for case, code, status, margins in cases:
                with self.subTest(case=case):
                    output = Path(directory) / f'{case}.json'
                    cli = subprocess.run([sys.executable, str(SCRIPTS / 'electrical.py'),
                                          str(SNAPSHOT), str(EXAMPLES / output.name),
                                          '--output', str(output)], capture_output=True, text=True)
                    self.assertEqual(cli.returncode, code, cli.stderr)
                    self.assertEqual(output.read_bytes(), (ROOT / 'evidence/electrical' / output.name).read_bytes())
                    report = json.loads(output.read_text(encoding='utf-8'))
                    self.assertEqual(report['status'], status)
                    self.assertEqual([row['status'] for row in report['checks']], [status, status])
                    for row, (low, high) in zip(report['checks'], margins):
                        self.assertEqual(row['actual']['margins_v'], {'low': low, 'high': high})

    def test_inclusive_boundaries_and_low_side_failure(self):
        self.adc['driver'].update(min_v=0, max_v=3.3)
        self.logic['driver'].update(vol_max_v=0.8, voh_min_v=2.0)
        for row in review(self.snapshot, self.rules)['checks']:
            self.assertEqual(row['status'], 'pass')
            self.assertEqual(row['actual']['margins_v'], {'low': 0, 'high': 0})
        self.adc['driver']['min_v'] = -0.000001
        self.logic['driver']['vol_max_v'] = 0.800001
        for row in review(self.snapshot, self.rules)['checks']:
            self.assertEqual(row['status'], 'fail')
            self.assertEqual(row['actual']['margins_v'], {'low': -0.000001, 'high': 0})

    def test_analog_cli_reports_from_public_bioports(self):
        native = ROOT / 'evidence/bioports/correct'
        cases = [('nominal', 'nominal', 0, False), ('out-of-spec', 'out-of-spec', 1, False),
                 ('missing', 'missing', 3, False), ('bias-fitted', 'bias-fitted', 0, True),
                 ('bias-open', 'bias-open', 1, True), ('bias-fitted', 'bias-missing', 3, False)]
        with tempfile.TemporaryDirectory() as folder:
            for rules, archived, expected_code, include_assembly in cases:
                with self.subTest(archived=archived):
                    output = Path(folder) / (archived + '.json')
                    command = [sys.executable, str(SCRIPTS / 'electrical.py'), str(native / 'snapshot.json'),
                               str(ROOT / 'examples/analog' / (rules + '.json')), '--output', str(output)]
                    if include_assembly:
                        command.extend(['--assembly-report', str(native / 'stencil-report.json')])
                    run = subprocess.run(command, capture_output=True)
                    self.assertEqual(run.returncode, expected_code, run.stderr)
                    self.assertEqual(output.read_bytes(), (ROOT / 'evidence/analog' / output.name).read_bytes())

    def test_independent_known_violation_survives_missing_value(self):
        del self.adc['driver']['min_v']
        self.adc['driver']['max_v'] = 3.31
        del self.logic['driver']['voh_min_v']
        self.logic['driver']['vol_max_v'] = 0.81
        adc, logic = review(self.snapshot, self.rules)['checks']
        self.assertEqual([adc['status'], logic['status']], ['fail', 'fail'])
        self.assertEqual(adc['actual']['margins_v'], {'low': None, 'high': -0.01})
        self.assertEqual(logic['actual']['margins_v'], {'low': -0.01, 'high': None})
        self.assertEqual(adc['missing_values'], ['driver.min_v'])
        self.assertEqual(logic['missing_values'], ['driver.voh_min_v'])

    def test_mismatched_or_absent_pin_in_either_document_blocks_comparison(self):
        self.adc['driver']['max_v'] = 3.4
        for role in ('driver', 'receiver'):
            end = self.adc[role]
            for doc in ('schematic', 'pcb'):
                for observed in ('DATA', None):
                    with self.subTest(role=role, doc=doc, observed=observed):
                        snapshot = copy.deepcopy(self.snapshot)
                        pins = (snapshot['components'][end['ref']]['pins'] if doc == 'pcb'
                                else snapshot['schematic_pins'][end['ref']])
                        if observed is None:
                            del pins[end['pin']]
                        else:
                            pins[end['pin']] = observed
                        adc, logic = review(snapshot, self.rules)['checks']
                        self.assertEqual(adc['status'], 'needs_review')
                        self.assertEqual(adc['actual'][role][doc], observed)
                        self.assertEqual(adc['actual']['margins_v'], {'low': None, 'high': None})
                        self.assertEqual(logic['status'], 'pass')

    def test_source_conditions_and_basis_are_required_to_verify_a_margin(self):
        for role, field, value in [('driver', 'source', None), ('receiver', 'basis', None),
                                   ('driver', 'basis', 'measured'), ('receiver', 'basis', 'typical'),
                                   (None, 'conditions', None)]:
            with self.subTest(role=role, field=field, value=value):
                rule = copy.deepcopy(self.logic)
                target = rule[role] if role else rule
                if value is None:
                    del target[field]
                else:
                    target[field] = value
                row, = review(self.snapshot, {'schema': 1, 'checks': [rule]})['checks']
                self.assertEqual(row['status'], 'needs_review')
                self.assertTrue(row['unverified'])
                self.assertEqual(row['actual']['margins_v'], {'low': None, 'high': None})

    def test_inverted_bounds_bad_numbers_and_self_comparison(self):
        for rule, role, changes in [(self.adc, 'driver', {'min_v': 4.0}),
                                    (self.logic, 'receiver', {'vih_min_v': 0.2}),
                                    (self.adc, 'receiver', {'min_v': True}),
                                    (self.logic, 'driver', {'voh_min_v': '2.4'}),
                                    (self.logic, 'receiver', {'ref': 'J1'})]:
            with self.subTest(role=role, changes=changes):
                invalid = copy.deepcopy(rule)
                invalid[role].update(changes)
                with self.assertRaises(InputError):
                    review(self.snapshot, {'schema': 1, 'checks': [invalid]})
        with self.assertRaises(InputError):
            review(self.snapshot, {'schema': 1, 'checks': [self.adc, self.adc]})
