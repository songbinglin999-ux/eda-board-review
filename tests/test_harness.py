from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/eda-board-review/scripts'
EXAMPLE = ROOT / 'examples/harness/pair.json'
FIXTURES = ROOT / 'evidence/orientation/mounting'
sys.path.insert(0, str(SCRIPTS))
from harness import check
from review import InputError, load


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.rules = load(EXAMPLE)
        self.boards = {b: load(FIXTURES / 'top.json') for b in ('A', 'B')}
        self.left, self.right = self.rules['boards'].values()

    def rows(self, expected):
        report = check(self.rules, self.boards)
        rows = {r['id']: r for r in report['checks']}
        self.assertEqual(len(rows), len(report['checks']))
        self.assertEqual(report['status'], expected)
        return rows

    def test_same_pin_number_opposite_drawing_view(self):
        rows = self.rows('pass')
        self.assertEqual(rows['i2c/A%2BB/SCL']['equivalent_ohm'], 2350)
        self.assertEqual(rows['wire/W3']['ends'][1]['position_mm'], [18.07972, -7.00024])
        self.boards['B'] = load(FIXTURES / 'back.json')
        rows = self.rows('fail')
        self.assertEqual([k for k, r in rows.items() if r['status'] == 'fail'], ['board/B/mounting/J2'])
        self.assertEqual(rows['i2c']['status'], 'needs_review')

    def test_unlisted_pad_or_schematic_pin_blocks_bus_verdict(self):
        right = self.boards['B']
        pads = right['components']['J2']['pads']
        pads.append(dict(pin='7', x_mm=28.23972, y_mm=-7.00024, through_hole=True))
        self.assertEqual(self.rows('needs_review')['coverage/B/J2']['status'], 'needs_review')
        pads.pop()
        right['schematic_pins']['J2']['7'] = 'ALERT'
        rows = self.rows('needs_review')
        self.assertEqual(rows['coverage/B/J2']['status'], 'needs_review')
        self.assertEqual(rows['i2c']['status'], 'needs_review')

    def test_drawing_reversed_with_constant_side(self):
        self.right['components']['J2']['pin_layout']['view'] = 'top'
        self.assertEqual(self.rows('fail')['board/B/pin_layout/J2']['status'], 'fail')

    def test_line_swap_with_identical_local_nets_and_zero_drc(self):
        wires = self.rules['wires']
        wires['W3'][1], wires['W4'][1] = wires['W4'][1], wires['W3'][1]
        rows = self.rows('fail')
        self.assertEqual([k for k, r in rows.items() if r['status'] == 'fail'], ['wire/W3', 'wire/W4'])
        self.assertEqual([e['role'] for e in rows['wire/W3']['ends']], ['SCL', 'SDA'])

    def test_duplicate_terminal_and_unknown_crimp(self):
        self.rules['wires']['W7'] = self.rules['wires']['W3']
        self.assertEqual(self.rows('fail')['terminal/A/J2/3']['status'], 'fail')
        del self.rules['wires']['W7']
        self.rules['wires']['W3'][0] = None
        self.assertEqual(self.rows('needs_review')['wire/W3']['status'], 'needs_review')

    def test_different_names_one_role_and_schematic_change(self):
        self.right['components']['J2']['pins']['4'] = 'SDA_1'
        self.right['roles']['SDA_1'] = self.right['roles'].pop('DATA')
        self.boards['B']['components']['J2']['pins']['4'] = 'SDA_1'
        self.assertEqual(self.rows('fail')['board/B/pin/J2/4']['status'], 'fail')
        self.boards['B']['schematic_pins']['J2']['4'] = 'SDA_1'
        self.rows('pass')
        self.right['roles'].pop('SDA_1')
        self.rows('needs_review')

    def test_three_boards_only_fail_when_combined(self):
        self.rules['boards']['C'] = deepcopy(self.right)
        self.boards['C'] = deepcopy(self.boards['B'])
        self.left['components']['J3'] = deepcopy(self.left['components']['J2'])
        for group in ['components', 'schematic_pins']:
            self.boards['A'][group]['J3'] = deepcopy(self.boards['A'][group]['J2'])
        for pad in self.boards['A']['components']['J3']['pads']:
            pad['y_mm'] += 5
        for p in '123456':
            self.rules['wires']['X' + p] = [['A', 'J3', p], ['C', 'J2', p]]
        self.rules['i2c']['assemblies'] = {'AB': ['A', 'B'], 'AC': ['A', 'C'], 'ABC': ['A', 'B', 'C'],
                                           'BC': ['B', 'C']}
        rows = self.rows('fail')
        self.assertEqual(rows['i2c/AB/SCL']['status'], 'pass')
        self.assertEqual(rows['i2c/AC/addresses']['status'], 'pass')
        self.assertEqual(rows['i2c/ABC/addresses']['status'], 'fail')
        self.assertEqual(rows['i2c/ABC/SDA']['status'], 'fail')
        self.assertAlmostEqual(rows['i2c/ABC/SDA']['equivalent_ohm'], 4700 / 3)
        self.assertEqual(rows['i2c/BC']['status'], 'needs_review')

    def test_incomplete_evidence_never_passes(self):
        for section, key in [(self.rules, 'source'), (self.rules['i2c'], 'source'), (self.rules['i2c'], 'min_ohm'),
                             (self.left['components']['J2'], 'pin_layout'), (self.right, 'i2c'),
                             (self.right['i2c'], 'SDA'), (self.boards['A'], 'schematic_pins')]:
            with self.subTest(key=key):
                saved = section.pop(key)
                self.rows('needs_review')
                section[key] = saved
        self.right['roles']['OTHER'] = 'SCL'
        self.rows('needs_review')

    def test_sparkfun_saved_snapshot_unverified_supply(self):
        self.rules = load(EXAMPLE.with_name('qwiic.json'))
        self.boards = {'H': load(ROOT / 'evidence/pins/correct/snapshot.json'),
                       'Q': load(ROOT / 'evidence/external/sparkfun-sen15440/snapshot.json')}
        rows = self.rows('needs_review')
        self.assertEqual([rows['wire/W' + i]['status'] for i in '1234'], ['pass'] * 3 + ['needs_review'])
        self.assertTrue(all(rows[f'board/{b}/pin/J1/{i}']['status'] == 'pass' for b in 'HQ' for i in '1234'))

    def test_bad_inputs(self):
        for section, key, invalid in [(self.rules['i2c'], 'assemblies', {'test': ['A', 'A']}),
                                      (self.left['i2c'], 'addresses', [128]),
                                      (self.left['i2c'], 'SDA', [0]),
                                      (self.rules, 'schema', True), (self.rules, 'wires', {'X': 'A B'})]:
            old, section[key] = section[key], invalid
            with self.assertRaises(InputError):
                check(self.rules, self.boards)
            section[key] = old

    def test_cli_and_output_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'test.json'
            path.write_bytes(EXAMPLE.read_bytes())
            args = [sys.executable, '-B', str(SCRIPTS / 'harness.py'), str(path),
                    '--board', 'A', str(FIXTURES / 'top.json'), '--board', 'B', str(FIXTURES / 'back.json'), '--output']
            report = Path(tmp) / 'review.json'
            self.assertEqual(subprocess.run(args + [str(report)], capture_output=True).returncode, 1)
            self.assertEqual(load(report)['status'], 'fail')
            self.assertEqual(subprocess.run(args + [str(path)], capture_output=True).returncode, 2)
            self.assertEqual(path.read_bytes(), EXAMPLE.read_bytes())
