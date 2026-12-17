import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'))
from compare import compare
from footprint_marks import copper_shape
from review import InputError, review


def example():
    # The teaching header uses pin 1 for ground and pin 2 for supply.
    nets = {'1': 'GND', '2': 'VDD'}
    part = dict(side='top', pins=nets.copy(), pads=[
        dict(pin='1', x_mm=10, y_mm=4, shape='square'),
        dict(pin='2', x_mm=12.54, y_mm=4, shape='circle')])
    data = dict(schema=1, components={'J2': part}, schematic_pins={'J2': nets.copy()},
                drc=dict(pcb_count=0, sch_count=0))
    spec = dict(source='教学板装配图 A', positive=dict(pin='2', shape='circle'),
                negative=dict(pin='1', shape='square'))
    rules = dict(schema=1, components={'J2': dict(pins=nets, pad_polarity=spec)})
    return data, rules, part, spec


def result(data, rules):
    return next(r for r in review(data, rules)['checks'] if r['id'] == 'pad_polarity/J2')


class PolarityTests(unittest.TestCase):
    def test_native_shape_swap_preserves_holes_nets_and_both_drc_counts(self):
        folder = Path(__file__).resolve().parents[1] / 'evidence/orientation/pad-polarity'
        cfg, top, swap = [json.loads((folder / f'{name}.json').read_text(encoding='utf-8'))
                          for name in ('constraints', 'top', 'swap')]
        good, bad = review(top, cfg), review(swap, cfg)
        self.assertEqual(good['status'], 'pass')
        self.assertEqual([r['id'] for r in bad['checks'] if r['status'] != 'pass'], ['pad_polarity/J2'])
        self.assertEqual(compare(bad, good)['summary']['recovered'], 1)
        for snap in (top, swap):
            self.assertEqual(snap['geometry']['ratlines'], 0)
            snap.pop('capture')
            for pad in snap['components']['J2']['pads'][:2]:
                self.assertTrue(pad['through_hole'])
                pad.pop('native_pad')
                pad.pop('shape')
        self.assertEqual(top, swap)

    def test_either_convention_and_backside_are_explicit(self):
        data, rules, part, spec = example()
        for side in ('top', 'bottom'):
            part['side'] = side
            for a, b in [('square', 'circle'), ('circle', 'square')]:
                part['pads'][0]['shape'] = spec['negative']['shape'] = a
                part['pads'][1]['shape'] = spec['positive']['shape'] = b
                self.assertEqual(review(data, rules)['status'], 'pass')

    def test_shape_errors_do_not_claim_reversed_wiring(self):
        for a, b in [('circle', 'square'), ('square', 'square'), ('circle', 'circle'),
                     ('rect', 'circle'), ('roundrect', 'oval'), ('square', 'oval')]:
            with self.subTest(a=a, b=b):
                data, rules, part, _ = example()
                part['pads'][0]['shape'], part['pads'][1]['shape'] = a, b
                row = result(data, rules)
                self.assertEqual(row['status'], 'fail')
                self.assertEqual(row['actual']['shape_status'], 'fail')
                self.assertEqual(row['actual']['net_status'], 'pass')
                self.assertEqual(review(data, rules)['summary']['fail'], 1)

    def test_wiring_errors_even_if_both_drawings_agree(self):
        for target in ('schematic', 'pcb', 'both'):
            data, rules, part, _ = example()
            if target != 'schematic':
                part['pins'] = {'1': 'VDD', '2': 'GND'}
            if target != 'pcb':
                data['schematic_pins']['J2'] = {'1': 'VDD', '2': 'GND'}
            row = result(data, rules)
            self.assertEqual(row['status'], 'fail')
            self.assertEqual(row['actual']['shape_status'], 'pass')
            self.assertEqual(row['actual']['net_status'], 'fail')

    def test_missing_ambiguous_or_old_data_does_not_pass(self):
        for case in ('source', 'pin', 'shape', 'role', 'net', 'schematic', 'legacy', 'duplicate', 'absent', 'same_point'):
            with self.subTest(case=case):
                data, rules, part, spec = example()
                if case == 'source':
                    del spec['source']
                elif case in ('pin', 'shape'):
                    del spec['positive'][case]
                elif case == 'role':
                    del spec['negative']
                elif case == 'net':
                    del rules['components']['J2']['pins']['1']
                elif case == 'schematic':
                    del data['schematic_pins']
                elif case == 'legacy':
                    del part['pads'][0]['shape']
                elif case == 'duplicate':
                    part['pads'].append(part['pads'][1].copy())
                elif case == 'absent':
                    part['pads'].pop()
                else:
                    part['pads'][1]['x_mm'] = 10
                self.assertEqual(result(data, rules)['status'], 'needs_review')

    def test_conflicting_rules_are_rejected(self):
        for case in ('pin', 'shape', 'alias', 'net', 'unknown', 'cathode'):
            with self.subTest(case=case), self.assertRaises(InputError):
                data, rules, _, spec = example()
                rule = rules['components']['J2']
                if case in ('pin', 'shape'):
                    spec['negative'][case] = spec['positive'][case]
                elif case == 'alias':
                    spec['positive']['shape'] = 'oval'
                elif case == 'net':
                    rule['pins']['1'] = 'VDD'
                elif case == 'unknown':
                    spec['anode'] = spec['positive']
                else:
                    spec['cathode'] = spec.pop('positive')
                    spec['anode'] = spec.pop('negative')
                    rule['pin_mark'] = dict(kind='cathode', pin='1', symbol='K')
                review(data, rules)

    def test_cathode_may_be_on_the_supply_net(self):
        data, rules, _, spec = example()
        spec['cathode'] = spec.pop('positive')
        spec['anode'] = spec.pop('negative')
        self.assertEqual(result(data, rules)['status'], 'pass')

    def test_unknown_shape_is_not_a_pass_or_evidence_of_a_reversal(self):
        data, rules, part, _ = example()
        part['pads'][0]['shape'] = None
        row = result(data, rules)
        self.assertEqual((row['status'], row['actual']['net_status']), ('needs_review', 'pass'))
        part['pads'][1]['shape'] = 'square'
        self.assertEqual(result(data, rules)['status'], 'fail')

    def test_relabeling_is_not_repair(self):
        data, rules, part, spec = example()
        correct = review(data, rules)
        part['pads'][0]['shape'], part['pads'][1]['shape'] = 'circle', 'square'
        bad = review(data, rules)
        self.assertEqual(compare(bad, correct)['summary']['recovered'], 1)
        spec['positive']['shape'], spec['negative']['shape'] = 'square', 'circle'
        change = compare(bad, review(data, rules))['summary']
        self.assertEqual((change['constraint_changes'], change['recovered']), (1, 0))


class CopperShapeTests(unittest.TestCase):
    def test_copper_not_drill_and_no_rounding_to_square_or_circle(self):
        pad = dict(padType='NORMAL', specialPad=[], hole=dict(holeType='ROUND'))
        for kind, height, radius, native, expected in [
                ('RECT', 66.92, 0, ['RECT', 66.9, 66.9, 0], 'square'),
                ('RECT', 66.94, 0, ['RECT', 66.9, 66.9, 0], 'rect'),
                ('RECT', 66.92, .04, ['RECT', 66.9, 66.9, .04], 'roundrect'),
                ('ELLIPSE', 66.92, 0, ['ELLIPSE', 66.9, 66.9], 'circle'),
                ('ELLIPSE', 72, 0, ['ELLIPSE', 66.9, 66.9], None),
                ('OVAL', 72, 0, ['OVAL', 66.9, 72], 'oval'),
                ('RECT', 66.92, 0, ['ELLIPSE', 66.9, 66.9], None)]:
            pad['defaultPad'] = dict(padType=kind, width=66.92, height=height, radius=radius)
            self.assertEqual(copper_shape(pad, native), expected)
            self.assertIsNone(copper_shape(dict(pad, specialPad=[{'startLayer': 1}]), native))
            self.assertIsNone(copper_shape(pad, None))
