from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'))
from compare import compare
from review import InputError, review


def connector():
    pads = [dict(pin=pin, x_mm=x, y_mm=y) for pin, x, y in
            [('1', 10, 8), ('2', 12.54, 8), ('3', 10, 5.46), ('4', 12.54, 5.46)]]
    part = dict(side='top', rotation_deg=90, pads=pads)
    rule = dict(mounting=dict(expected_side='top', source='装配图'),
                pin_layout=dict(view='top', anchor_pin='1', source='插座图', tolerance_mm=0.01,
                                offsets_mm={'2': [2.54, 0], '3': [0, -2.54], '4': [2.54, -2.54]}))
    data = dict(schema=1, components={'J1': part}, drc=dict(sch_count=0, pcb_count=0))
    config = dict(schema=1, components={'J1': rule})
    return data, config, part, rule


class MountingTests(unittest.TestCase):
    def test_native_flip_can_preserve_every_hole_and_net_with_zero_drc(self):
        folder = Path(__file__).resolve().parents[1] / 'evidence/orientation/mounting'
        config, top, back = [json.loads((folder / name).read_text(encoding='utf-8'))
                             for name in ('constraints.json', 'top.json', 'back.json')]
        a, b = top['components']['J2'], back['components']['J2']
        self.assertEqual((a['side'], a['rotation_deg'], b['side'], b['rotation_deg']),
                         ('top', 90, 'bottom', 270))
        self.assertEqual(a['pads'], b['pads'])
        self.assertEqual(len(a['pads']), 6)
        self.assertTrue(all(pad['through_hole'] for pad in a['pads']))
        self.assertEqual(top['geometry']['ratlines'], 0)
        self.assertEqual(back['geometry']['ratlines'], 0)
        good, bad = review(top, config), review(back, config)
        self.assertEqual(good['status'], 'pass')
        self.assertEqual([r['id'] for r in bad['checks'] if r['status'] != 'pass'], ['mounting/J2'])
        self.assertEqual(bad['status'], 'fail')
        self.assertEqual(compare(bad, good)['summary']['recovered'], 1)

    def test_known_wrong_side_fails_even_if_entry_angle_is_missing(self):
        data, config, part, rule = connector()
        rule.clear()
        rule['orientation'] = dict(expected_side='top')
        self.assertEqual(review(data, config)['status'], 'needs_review')
        part['side'] = 'bottom'
        self.assertEqual(review(data, config)['status'], 'fail')

    def test_mounting_needs_only_side_and_evidence(self):
        data, config, part, rule = connector()
        del rule['pin_layout'], part['pads'], part['rotation_deg']
        for side, expected in [('top', 'pass'), ('bottom', 'fail'), (None, 'needs_review')]:
            with self.subTest(side=side):
                part['side'] = side
                row, = [r for r in review(data, config)['checks'] if r['kind'] == 'mounting']
                self.assertEqual((row['id'], row['status']), ('mounting/J1', expected))

    def test_view_is_independent_of_mounting_and_placed_pads_are_already_rotated(self):
        for side in ('top', 'bottom'):
            with self.subTest(side=side):
                data, config, part, rule = connector()
                part['side'] = rule['mounting']['expected_side'] = side
                self.assertEqual(review(data, config)['status'], 'pass')
                rule['pin_layout']['view'] = 'bottom'
                statuses = {r['id']: r['status'] for r in review(data, config)['checks'] if r['ref']}
                self.assertEqual(statuses, {'mounting/J1': 'pass', 'pin_layout/J1': 'fail'})
                for vector in rule['pin_layout']['offsets_mm'].values():
                    vector[0] *= -1
                result = review(data, config)
                self.assertEqual(result['status'], 'pass')
                row, = [r for r in result['checks'] if r['kind'] == 'pin_layout']
                self.assertEqual(row['actual']['offsets_mm']['4'], [-2.54, -2.54])

    def test_correct_entry_cannot_hide_a_reversed_second_row(self):
        data, config, part, rule = connector()
        rule['orientation'] = dict(footprint_entry_deg=0, expected_entry_deg=90,
                                   expected_side='top', tolerance_deg=1)
        part['pads'][2]['pin'], part['pads'][3]['pin'] = '4', '3'
        statuses = {r['kind']: r['status'] for r in review(data, config)['checks'] if r['ref']}
        self.assertEqual(statuses, {'mounting': 'pass', 'orientation': 'pass', 'pin_layout': 'fail'})

    def test_layout_only_uses_anchor_and_has_a_tolerance_boundary(self):
        data, config, part, rule = connector()
        del rule['mounting']
        part['pads'].reverse()
        part['pads'][0]['x_mm'] = 12.55
        self.assertEqual(review(data, config)['status'], 'pass')
        part['pads'][0]['x_mm'] = 12.551
        self.assertEqual(review(data, config)['status'], 'fail')
        rule['pin_layout']['tolerance_mm'] = 1.27
        self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_incomplete_requirements_need_review(self):
        for kind in ('mounting', 'pin_layout'):
            for key in connector()[3][kind]:
                with self.subTest(kind=kind, key=key):
                    data, config, _, rule = connector()
                    del rule[kind][key]
                    self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_net_names_cannot_replace_missing_or_ambiguous_physical_pads(self):
        for case, pin in [('none', None), ('missing', '1'), ('missing', '3'),
                          ('duplicate', '1'), ('duplicate', '3')]:
            with self.subTest(case=case, pin=pin):
                data, config, part, _ = connector()
                part['pins'] = {p['pin']: 'NET' + p['pin'] for p in part['pads']}
                if case == 'none':
                    del part['pads']
                elif case == 'missing':
                    part['pads'] = [p for p in part['pads'] if p['pin'] != pin]
                else:
                    part['pads'].append(dict(pin=pin, x_mm=20, y_mm=12))
                self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_changed_side_and_view_are_not_repairs(self):
        data, config, part, _ = connector()
        part['side'] = 'bottom'
        for pad in part['pads']:
            pad['x_mm'] *= -1
        before = review(data, config)
        changed = deepcopy(config)
        changed['components']['J1']['mounting']['expected_side'] = 'bottom'
        changed['components']['J1']['pin_layout']['view'] = 'bottom'
        after = review(data, changed)
        self.assertEqual(after['status'], 'pass')
        summary = compare(before, after)['summary']
        self.assertEqual((summary['constraint_changes'], summary['recovered']), (2, 0))
        self.assertEqual(compare(before, review(connector()[0], config))['summary']['recovered'], 2)

    def test_invalid_requirements_raise_input_error(self):
        for key, value in [('expected_side', 'left'), ('view', 'front'), ('anchor_pin', 1),
                           ('tolerance_mm', -1), ('offsets_mm', {'2': [1]}), ('offsets_mm', {'1': [0, 0]}),
                           ('offsets_mm', {'3': [False, 0]}), ('offsets_mm', {'4': [0, float('nan')]})]:
            with self.subTest(key=key, value=value), self.assertRaises(InputError):
                data, config, _, rule = connector()
                rule['mounting' if key == 'expected_side' else 'pin_layout'][key] = value
                review(data, config)

    def test_entry_and_mounting_cannot_require_opposite_sides(self):
        data, config, _, rule = connector()
        rule['orientation'] = dict(expected_side='bottom')
        with self.assertRaises(InputError):
            review(data, config)


if __name__ == '__main__':
    unittest.main()
