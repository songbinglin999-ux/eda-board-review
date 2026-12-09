import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills' / 'eda-board-review' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from review import InputError, review


def rules(case):
    return json.loads((ROOT / 'examples' / case / 'constraints.json').read_text())


def snapshot():
    pins = {'1': 'GND', '2': 'SDA', '3': 'SCL', '4': 'VDD'}
    return {
        'schema': 1,
        'components': {ref: dict(x_mm=x, y_mm=-16, side='top', rotation_deg=0, pins=pins.copy())
                       for ref, x in [('J1', 10), ('J2', 28)]},
        'schematic_pins': {ref: pins.copy() for ref in ('J1', 'J2')},
        'silkscreen': [dict(x_mm=x, y_mm=-12, side='top', text='SENSOR') for x in (10, 28)],
        'drc': {'pcb_count': 0, 'sch_count': 0}
    }


def checks(data, config, kind):
    return [row for row in review(data, config)['checks'] if row['kind'] == kind]


class ReviewTests(unittest.TestCase):
    def test_positive_controls_then_matching_board_and_schematic_swap(self):
        source = snapshot()
        for case in ('pins', 'orientation', 'silk'):
            self.assertEqual(review(source, rules(case))['status'], 'pass')
        for pins in (source['components']['J1']['pins'], source['schematic_pins']['J1']):
            pins['2'], pins['3'] = pins['3'], pins['2']
        findings = [row for row in checks(source, rules('pins'), 'pin') if row['status'] != 'pass']
        self.assertEqual([row['id'] for row in findings], ['pin/J1/2', 'pin/J1/3'])
        self.assertEqual(findings[0]['actual'], {'schematic': 'SCL', 'pcb': 'SCL'})

    def test_rotation_missing_evidence_and_mirror(self):
        source, config = snapshot(), rules('orientation')
        requirement = config['components']['J1']['orientation']
        source['components']['J1']['rotation_deg'] = 90
        row, = checks(source, config, 'orientation')
        self.assertEqual((row['status'], row['actual']['entry_deg']), ('fail', 0))
        del requirement['expected_entry_deg']
        self.assertEqual(review(source, config)['status'], 'needs_review')
        source['components']['J1'].update(side='bottom', rotation_deg=29)
        requirement.update(footprint_entry_deg=30, expected_entry_deg=1, expected_side='bottom', tolerance_deg=2)
        row, = checks(source, config, 'orientation')
        self.assertEqual((row['status'], row['actual']['entry_deg'], row['actual']['error_deg']), ('pass', 359, 2))

    def test_backside_model_matches_editor_pad_measurements(self):
        # JLCEDA Pro 4.1.126. PCB component.modify and getAllPins measured
        # the USB A5 and B5 centers before/after flipping. Values are offsets
        # from the unchanged footprint origin, in mil, in top-view axes.
        def bearing(vector):
            return math.degrees(math.atan2(vector[1], vector[0])) % 360
        top = [(-19.7087, 121.2504), (19.6913, 121.2504)]
        bottom = [(0, [(-19.7087, -121.2496), (19.6913, -121.2496)]),
                  (90, [(121.2913, -19.6496), (121.2913, 19.6504)]),
                  (35, [(53.3913, -110.6496), (85.6913, -88.0496)])]
        source, config = snapshot(), rules('orientation')
        for angle, observed in bottom:
            source['components']['J1'].update(side='bottom', rotation_deg=angle)
            for original, flipped in zip(top, observed):
                config['components']['J1']['orientation'].update(footprint_entry_deg=bearing(original), expected_entry_deg=bearing(flipped),
                                                               expected_side='bottom', tolerance_deg=0.05)
                row, = checks(source, config, 'orientation')
                self.assertEqual(row['status'], 'pass', row)

    def test_adjacent_identical_silkscreen_cannot_cover_two_connectors(self):
        source, config = snapshot(), rules('silk')
        source['components']['J2']['x_mm'] = 11
        source['silkscreen'] = [dict(x_mm=11, y_mm=-12, side='top', text='SENSOR'),
                                dict(x_mm=10, y_mm=-12, side='bottom', text='SENSOR')]
        self.assertEqual([r['status'] for r in checks(source, config, 'silkscreen')], ['fail', 'pass'])
        source['silkscreen'][0]['x_mm'] = 10.5
        self.assertEqual([r['status'] for r in checks(source, config, 'silkscreen')], ['needs_review', 'needs_review'])

    def test_missing_evidence_and_missing_object_are_distinct(self):
        source = snapshot()
        del source['drc']
        del source['components']['J1']['pins']
        del source['components']['J2']
        result = review(source, rules('pins'))
        self.assertEqual(result['summary'], {'pass': 0, 'fail': 1, 'needs_review': 6})
        self.assertEqual([r['id'] for r in result['checks'] if r['status'] == 'fail'], ['component/J2'])

    def test_invalid_inputs_and_failed_cli_leave_existing_report_intact(self):
        for field, value in [('rotation_deg', float('nan')), ('side', 'left'), ('pins', {'1': False})]:
            source = snapshot()
            source['components']['J1'][field] = value
            with self.assertRaises(InputError):
                review(source, rules('pins'))
        with tempfile.TemporaryDirectory() as folder:
            config = ROOT / 'examples/pins/constraints.json'
            src, dest = (Path(folder) / n for n in ('snapshot.json', 'report.json'))
            src.write_text('{"schema":1,"schema":1}')
            dest.write_text('existing')
            process = subprocess.run([sys.executable, str(SCRIPTS / 'review.py'), str(src), str(config), '--output', str(dest)], capture_output=True)
            self.assertEqual(process.returncode, 2)
            self.assertIn('重复', process.stderr.decode())
            self.assertEqual(dest.read_text(), 'existing')

    def test_cli_exit_codes_match_written_verdicts(self):
        with tempfile.TemporaryDirectory() as folder:
            src, dst = (Path(folder) / n for n in ('source.json', 'report.json'))
            config = ROOT / 'examples/orientation/constraints.json'
            for angle, code, status in [(0, 0, 'pass'), (90, 1, 'fail'), (None, 3, 'needs_review')]:
                data = snapshot()
                data['components']['J1']['rotation_deg'] = angle
                src.write_text(json.dumps(data))
                result = subprocess.run([sys.executable, str(SCRIPTS / 'review.py'), str(src), str(config), '--output', str(dst)], capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(dst.read_text())['status'], status)


if __name__ == '__main__':
    unittest.main()
