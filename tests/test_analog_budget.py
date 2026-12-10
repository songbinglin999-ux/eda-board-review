import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills' / 'eda-board-review' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from electrical import review
from review import InputError


def specified(**values):
    return {'source': 'Test interface limits', 'basis': 'design_limit', **values}


class AnalogBudgetTest(unittest.TestCase):
    def setUp(self):
        self.snapshot = json.loads((ROOT / 'evidence/orientation/correct/snapshot.json').read_text())
        self.pins = {name: {'ref': 'J2', 'pin': pin, 'net': net}
                     for name, pin, net in [('plus', '6', 'SENSE'), ('minus', '5', 'ALERT'), ('out', '4', 'DATA')]}
        self.opamp = {'id': 'A', 'kind': 'opamp_headroom', 'conditions': 'Test external linear stage',
                      'topology': 'linear_opamp_independent_limits', 'pins': self.pins,
                      'demand': specified(cm_min_v=0.5, cm_max_v=2.5, out_min_v=0.2, out_max_v=2.9),
                      'limits': specified(cm_min_v=0.5, cm_max_v=2.5, out_min_v=0.2, out_max_v=2.9)}
        self.leak = {'id': 'L', 'kind': 'leakage_error', 'conditions': 'Test input DC budget',
                     'topology': 'single_node_dc', 'pins': {'input': self.pins['plus']},
                     'sources_complete': True,
                     'currents': [specified(label='input bias', max_abs_na=1.5),
                                  specified(label='protection', max_abs_na=8.5)],
                     'resistance': specified(max_ohm=1_000_000), 'budget': specified(max_mv=10)}

    def evaluate(self, rule):
        return review(self.snapshot, {'schema': 1, 'checks': [rule]})['checks'][0]

    def test_each_opamp_boundary_and_zero(self):
        row = self.evaluate(self.opamp)
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(row['actual']['margins_v'], dict.fromkeys(['cm_low', 'cm_high', 'out_low', 'out_high'], 0))
        for field, margin, beyond in [('cm_min_v', 'cm_low', 0.49), ('cm_max_v', 'cm_high', 2.51),
                                      ('out_min_v', 'out_low', 0.19), ('out_max_v', 'out_high', 2.91)]:
            with self.subTest(field=field):
                rule = copy.deepcopy(self.opamp)
                rule['demand'][field] = beyond
                row = self.evaluate(rule)
                self.assertEqual((row['status'], row['actual']['margins_v'][margin]), ('fail', -0.01))

    def test_partial_headroom_and_unknown_domain(self):
        del self.opamp['demand']['cm_min_v']
        self.assertEqual(self.evaluate(self.opamp)['status'], 'needs_review')
        self.opamp['demand']['out_max_v'] = 3
        row = self.evaluate(self.opamp)
        self.assertEqual(row['status'], 'fail')
        self.assertEqual(row['missing_values'], ['demand.cm_min_v'])
        for group, key, value in [(self.opamp['limits'], 'basis', 'typical'),
                                  (self.opamp, 'topology', 'coupled_domain')]:
            old = group[key]
            group[key] = value
            row = self.evaluate(self.opamp)
            self.assertEqual(row['status'], 'needs_review')
            self.assertTrue(all(v is None for v in row['actual']['margins_v'].values()))
            group[key] = old

    def test_leakage_worst_case_units_and_budget(self):
        for budget, expected, margin in [(10, 'pass', 0), (9.99, 'fail', -0.01), (11, 'pass', 1)]:
            self.leak['budget']['max_mv'] = budget
            row = self.evaluate(self.leak)
            self.assertEqual((row['status'], row['actual']['total_max_na'],
                              row['actual']['error_bound_mv'], row['actual']['margin_mv']),
                             (expected, 10, 10, margin))

    def test_leakage_requires_covered_sources_pins_and_conditions(self):
        self.leak['budget']['max_mv'] = 1
        for key, value in [('sources_complete', False), ('currents', []), ('conditions', None),
                           ('resistance', None), ('budget', specified(max_mv=None)), ('pins', {'input': None}),
                           ('topology', 'differential'), ('currents', [specified(label='D1', max_abs_na=10,
                                                                                basis='measured')])]:
            with self.subTest(key=key):
                row = self.evaluate(dict(self.leak, **{key: value}))
                self.assertEqual((row['status'], row['actual']['margin_mv']), ('needs_review', None))
        for document in ('schematic_pins', 'components'):
            snapshot = copy.deepcopy(self.snapshot)
            part = snapshot[document]['J2']
            (part['pins'] if document == 'components' else part)['6'] = 'WRONG'
            rows = review(snapshot, {'schema': 1, 'checks': [self.opamp, self.leak]})['checks']
            self.assertEqual([row['status'] for row in rows], ['needs_review'] * 2)
            self.assertTrue(all(any('WRONG' in msg for msg in row['unverified']) for row in rows))

    def test_inverted_bounds_repeated_inputs_and_negative_currents(self):
        self.opamp['limits']['out_min_v'] = 3.0
        with self.assertRaises(InputError):
            self.evaluate(self.opamp)
        self.opamp['limits']['out_min_v'] = 0.2
        self.pins['plus'] = self.pins['minus']
        with self.assertRaises(InputError):
            self.evaluate(self.opamp)
        self.leak['currents'].append(self.leak['currents'][0])
        with self.assertRaises(InputError):
            self.evaluate(self.leak)
        self.leak['currents'].pop()
        self.leak['currents'][0]['max_abs_na'] = -1.5
        with self.assertRaises(InputError):
            self.evaluate(self.leak)

    def test_optional_assembly_report_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            proof = Path(folder) / 'proof.json'
            proof.write_text('{}')
            proc = subprocess.run([sys.executable, str(SCRIPTS / 'electrical.py'),
                                   str(ROOT / 'evidence/orientation/correct/snapshot.json'),
                                   str(ROOT / 'examples/electrical/nominal.json'),
                                   '--assembly-report', str(proof), '--output', str(proof)], capture_output=True)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proof.read_text(), '{}')
