import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'
sys.path.insert(0, str(SCRIPTS))
from land_coverage import coverage
from review import InputError


def fixture(**changes):
    pad = dict(ref='R1', pin='1', side='top', registered=True, copper=[0, 0, 2, 1], mask=[0, 0, 2, 1],
               paste=[[-0.5, 0, 0.8, 1], [0.5, 0, 0.8, 1]], lead=[0, 0, 1.6, 1])
    pad.update(changes)
    return dict(schema=1, board='fixture', source='synthetic', pads=[pad])


class LandTests(unittest.TestCase):
    def test_registered_split_paste_and_lead(self):
        report = coverage(fixture())
        self.assertEqual(report['status'], 'pass')
        actual = report['checks'][0]['actual']
        self.assertEqual(actual['lead_coverage'], 1)
        self.assertEqual(actual['exposed_mm2'], 2)
        self.assertEqual(float(actual['effective_paste_mm2']), 1.6)
        self.assertNotIn('lead_coverage', coverage(fixture(lead=None))['checks'][0]['actual'])

    def test_copper_growth_with_fixed_mask_is_not_exposure_growth(self):
        report = coverage(fixture(copper=[0, 0, 2.2, 1.2]), fixture())
        row = report['checks'][0]
        self.assertEqual(report['status'], 'needs_review')
        self.assertEqual(row['delta']['exposed_mm2'], 0)
        self.assertEqual(row['delta']['effective_paste_mm2'], 0)
        self.assertIn('扩铜未增加实际露铜面积', row['issues'])

    def test_offset_clips_paste_and_lead(self):
        row = coverage(fixture(mask=[1, 0, 2, 1]), fixture())['checks'][0]
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['actual']['mask_offset_mm'], [1, 0])
        self.assertEqual(row['actual']['lead_coverage'], 0.5)
        self.assertEqual(row['actual']['exposed_mm2'], 1)
        self.assertIn('有效锡膏面积减少', row['issues'])
        self.assertIn('焊脚覆盖减少', row['issues'])

    def test_window_loss_even_with_equal_area(self):
        row = coverage(fixture(paste=[[0, 0, 1.6, 1]]), fixture())['checks'][0]
        self.assertEqual(row['status'], 'needs_review')
        self.assertIn('钢网窗口数减少', row['issues'])
        self.assertEqual(row['delta']['effective_paste_mm2'], 0)

    def test_absent_paste_and_zero_contact(self):
        for changes in (dict(paste=[]), dict(paste=[[2, 0, 2, 1]]),
                        dict(mask=[3, 0, 1, 1]), dict(lead=[2, 0, 2, 1])):
            with self.subTest(changes=changes):
                self.assertEqual(coverage(fixture(**changes))['status'], 'fail')

    def test_unknown_is_not_absent_or_a_pass(self):
        for changes in (dict(paste=None), dict(registered=1), dict(registered=False),
                        dict(copper=None), dict(paste=[[0, 0, 1, 1]] * 2)):
            row = coverage(fixture(**changes))['checks'][0]
            self.assertIsNone(row['actual'])
            self.assertEqual(row['status'], 'needs_review')
        for data in (fixture(lead=None), fixture(side='bottom'), fixture(pin='2'), dict(fixture(), source='')):
            self.assertEqual(coverage(data, fixture())['status'], 'needs_review')

    def test_ambiguous_or_invalid_inputs(self):
        for data in (fixture(copper=[0, 0, 0, 1]), fixture(mask=[0, 0, True, 1]),
                     fixture(paste=[[0, 0]]), fixture(shape='oval'), dict(fixture(), board='variant'),
                     dict(fixture(), pads=fixture()['pads'] * 2)):
            with self.assertRaises(InputError):
                coverage(data, fixture())

    def test_exit_codes_and_output_protection(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / 'before.json'
            current = Path(temp) / 'now.json'
            output = Path(temp) / 'result.json'
            base.write_text(json.dumps(fixture()))
            for data, expected in ((fixture(), 0), (fixture(paste=[]), 1), (fixture(registered=False), 3)):
                current.write_text(json.dumps(data))
                command = [sys.executable, '-B', SCRIPTS / 'land_coverage.py', current, '--baseline', base,
                           '--output', output]
                self.assertEqual(subprocess.run(command, capture_output=True).returncode, expected)
                original = output.read_bytes()
                self.assertEqual(subprocess.run(command, capture_output=True).returncode, 2)
                self.assertEqual(output.read_bytes(), original)
                output.unlink()
