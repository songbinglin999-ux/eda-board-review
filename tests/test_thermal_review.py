import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'
sys.path.insert(0, str(SCRIPTS))
from thermal_review import review
from review import InputError


def snapshot(vias=(), plated=()):
    pad = dict(pin='7', x_mm=0, y_mm=0, shape='rect', size_mm=[2, 3], through_hole=False)
    pads = [pad] + [dict(pin='7', x_mm=x, y_mm=0, drill_mm=.2, through_hole=True) for x in plated]
    holes = [dict(x_mm=x, y_mm=0, drill_mm=.2, diameter_mm=.5, net='GND', type=0) for x in vias]
    return dict(schema=1, components={'U2': dict(pads=pads, pins={'7': 'GND'}, side='top', rotation_deg=0)},
                geometry=dict(vias=len(vias), via_sizes=holes))


def check(before, after):
    return review(before, after, ['U2.7'], 3)['checks']['U2.7']


class ThermalTests(unittest.TestCase):
    def test_added_vias_do_not_offset_removed_in_pad_hole(self):
        row = check(snapshot([0]), snapshot([-2, 2]))
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['before']['counts'], {'definite': 1})
        self.assertEqual(row['after']['counts'], {'outside': 2})
        self.assertEqual([p['x_mm'] for p in row['removed']], [0])
        self.assertEqual(len(row['added']), 2)

    def test_reordered_holes_and_regenerated_ids_do_not_change_geometry(self):
        before, after = snapshot([0, 2], [-.5, .5]), snapshot([2, 0, 4], [.5, -.5])
        after['geometry']['via_sizes'][0]['id'] = 'fresh'
        self.assertEqual(check(before, after)['status'], 'pass')

    def test_same_pin_and_ordinary_holes_remain_distinct(self):
        row = check(snapshot([], [-.5, .5]), snapshot([-.5], [.5]))
        self.assertEqual(row['removed'][0]['kind'], 'through_pad')
        self.assertEqual(row['added'][0]['kind'], 'via')
        self.assertEqual(row['status'], 'needs_review')

    def test_even_same_count_or_smaller_review_radius_cannot_hide_changes(self):
        for changes in (dict(net='VSS'), dict(drill_mm=.25), dict(x_mm=.01), dict(type=1)):
            after = snapshot([.5])
            after['geometry']['via_sizes'][0].update(changes)
            report = review(snapshot([.5]), after, ['U2.7'], .1)
            self.assertEqual(report['status'], 'needs_review')
            self.assertEqual(len(report['checks']['U2.7']['removed']), 1)

    def test_empty_ambiguous_incomplete_and_uncertain_stay_pending(self):
        for board in (snapshot(), snapshot([1.5])):
            self.assertEqual(check(board, board)['status'], 'needs_review')
        for changes in (dict(pads=None), dict(pins={}), dict(rotation_deg=None),
                        dict(pads=snapshot()['components']['U2']['pads'] * 2)):
            board = snapshot([0])
            board['components']['U2'].update(changes)
            self.assertEqual(check(board, board)['status'], 'needs_review')
        after = snapshot([0])
        after['geometry']['vias'] += 1
        row = check(snapshot([0]), after)
        self.assertEqual(row['status'], 'needs_review')
        self.assertNotIn('removed', row)
        with self.assertRaises(InputError):
            review(after, after, ['U2.7'], float('nan'))

    def test_missing_via_diameter_and_copied_capture_are_not_clean(self):
        before, after = snapshot([0]), snapshot([0])
        del after['geometry']['via_sizes'][0]['diameter_mm']
        self.assertEqual(check(before, after)['status'], 'needs_review')
        before['capture'] = {'id': 'same'}
        after = dict(before)
        self.assertEqual(review(before, after, ['U2.7'], 3)['status'], 'needs_review')
        after = dict(before, capture={'id': 'other'}, coordinate_system='another origin')
        self.assertEqual(review(before, after, ['U2.7'], 3)['status'], 'needs_review')

    def test_cli_preserves_prior_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            a, b, out = [Path(temp) / name for name in ('before', 'after', 'report')]
            a.write_text(json.dumps(snapshot([0])))
            b.write_text(json.dumps(snapshot([])))
            args = [sys.executable, '-B', SCRIPTS / 'thermal_review.py', b, '--baseline', a,
                    '--radius-mm', '3', '--pad', 'U2.7', '--output', out]
            self.assertEqual(subprocess.run(args, capture_output=True).returncode, 3)
            self.assertEqual(json.loads(out.read_text())['status'], 'needs_review')
            self.assertEqual(subprocess.run(args, capture_output=True).returncode, 2)
