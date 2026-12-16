from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'))
from compare import compare
from review import InputError, review


def example(ref='U1', symbol='triangle'):
    diode = ref.startswith('D')
    rule = dict(kind='cathode' if diode else 'pin1', source='装配图', symbol=symbol, radius_mm=1.6)
    if diode:
        rule['pin'] = '2'
    mark = dict(symbol=symbol, x_mm=11.5 if diode else 8.5, y_mm=4,
                side='top', state='intact', source='顶层丝印')
    part = dict(x_mm=10, y_mm=4, rotation_deg=0, side='top', pins={'1': 'N1', '2': 'N2'},
                pads=[dict(pin='1', x_mm=9, y_mm=4), dict(pin='2', x_mm=11, y_mm=4)],
                silk_marks=[mark], silk_marks_complete=True)
    data = dict(schema=1, components={ref: part}, drc=dict(sch_count=0, pcb_count=0))
    config = dict(schema=1, components={ref: dict(pin_mark=rule)})
    return data, config, part, mark, rule


class PinMarkTests(unittest.TestCase):
    def test_nearest_pin_matters_even_inside_target_radius(self):
        for ref, symbol in [('U1', 'triangle'), ('U1', 'dot'), ('D1', 'bar')]:
            with self.subTest(ref=ref, symbol=symbol):
                data, config, _, mark, _ = example(ref, symbol)
                self.assertEqual(review(data, config)['status'], 'pass')
                mark['x_mm'] = 10.4 if ref == 'U1' else 9.6
                row, = [r for r in review(data, config)['checks'] if r['kind'] == 'pin_mark']
                self.assertEqual((row['id'], row['status']), ('pin_mark/' + ref, 'fail'))

    def test_bottom_rotated_pad_locations_are_already_in_board_coordinates(self):
        data, config, part, mark, _ = example()
        part.update(side='bottom', rotation_deg=90)
        part['pads'] = [dict(pin='1', x_mm=10, y_mm=3), dict(pin='2', x_mm=10, y_mm=5)]
        mark.update(x_mm=10, y_mm=2.5, side='bottom')
        self.assertEqual(review(data, config)['status'], 'pass')
        mark['side'] = 'top'
        self.assertEqual(review(data, config)['status'], 'fail')

    def test_repeated_physical_pad_numbers_preserve_nearest_distance(self):
        data, config, part, mark, _ = example()
        part['pads'].append(dict(pin='2', x_mm=16, y_mm=4))
        self.assertEqual(review(data, config)['status'], 'pass')
        mark['x_mm'] = 10.4
        self.assertEqual(review(data, config)['status'], 'fail')

    def test_old_snapshot_and_incomplete_scan_do_not_prove_absence(self):
        data, config, part, _, _ = example()
        del part['silk_marks_complete'], part['silk_marks']
        self.assertEqual(review(data, config)['status'], 'needs_review')
        part.update(silk_marks=[], silk_marks_complete=False)
        self.assertEqual(review(data, config)['status'], 'needs_review')
        part['silk_marks_complete'] = True
        self.assertEqual(review(data, config)['status'], 'fail')

    def test_partial_unknown_tied_and_outside_marks(self):
        data, config, _, mark, _ = example('D1', 'bar')
        for state in ('partial', 'unknown'):
            mark['state'] = state
            self.assertEqual(review(data, config)['status'], 'needs_review')
        mark.update(state='intact', x_mm=10)
        self.assertEqual(review(data, config)['status'], 'needs_review')
        mark['x_mm'] = 13
        self.assertEqual(review(data, config)['status'], 'fail')

    def test_board_text_between_two_cathodes_is_ambiguous(self):
        data, config, first, _, rule = example('D1', 'bar')
        rule['symbol'] = 'K'
        del first['silk_marks'], first['silk_marks_complete']
        data['components']['D2'] = dict(first, x_mm=14, rotation_deg=180,
                                        pads=[dict(pin='1', x_mm=15, y_mm=4), dict(pin='2', x_mm=13, y_mm=4)])
        config['components']['D2'] = dict(pin_mark=rule.copy())
        data['silkscreen'] = [dict(text='K', x_mm=12, y_mm=4, side='top')]
        self.assertEqual(review(data, config)['summary']['needs_review'], 2)
        data['silkscreen'] = [dict(text='K', x_mm=x, y_mm=4, side='top') for x in (11.5, 12.5)]
        self.assertEqual(review(data, config)['status'], 'pass')

    def test_board_text_cannot_override_partial_or_unknown_evidence(self):
        data, config, part, _, _ = example('D1', 'K')
        del part['silk_marks'], part['silk_marks_complete']
        for state in ('partial', 'unknown'):
            with self.subTest(state=state):
                data['silkscreen'] = [dict(text='K', x_mm=11.5, y_mm=4, side='top', state=state, source='成品丝印')]
                self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_board_text_and_complete_artwork_must_agree(self):
        data, config, part, _, _ = example('D1', 'K')
        data['silkscreen'] = [dict(text='K', x_mm=11.5, y_mm=4, side='top')]
        with self.subTest(artwork='same mark'):
            self.assertEqual(review(data, config)['status'], 'pass')
        with self.subTest(artwork='no mark'):
            part['silk_marks'] = []
            self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_nearer_unconstrained_component_prevents_text_assignment(self):
        data, config, part, _, _ = example('D1', 'K')
        del part['silk_marks'], part['silk_marks_complete']
        data['components']['D2'] = dict(part, x_mm=12.7, rotation_deg=180,
                                       pads=[dict(pin='1', x_mm=13.7, y_mm=4), dict(pin='2', x_mm=11.7, y_mm=4)])
        data['silkscreen'] = [dict(text='K', x_mm=11.5, y_mm=4, side='top')]
        self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_conflicting_symbols_point_to_different_pins(self):
        for ref, symbol, other, x in [('D1', 'bar', 'K', 8.5), ('U1', 'triangle', 'dot', 11.5)]:
            with self.subTest(ref=ref):
                data, config, part, mark, _ = example(ref, symbol)
                part['silk_marks'].append(dict(mark, symbol=other, x_mm=x))
                self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_mark_centered_on_target_pad_needs_printability_review(self):
        data, config, _, mark, _ = example('D1', 'bar')
        mark['x_mm'] = 11
        self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_shared_component_mark_has_no_unique_owner(self):
        data, config, first, mark, rule = example('D1', 'K')
        mark['x_mm'] = 12
        data['components']['D2'] = dict(first, x_mm=14, rotation_deg=180,
                                        pads=[dict(pin='1', x_mm=15, y_mm=4), dict(pin='2', x_mm=13, y_mm=4)])
        config['components']['D2'] = dict(pin_mark=rule.copy())
        self.assertEqual(review(data, config)['summary']['needs_review'], 2)

    def test_distance_tie_within_footprint_fit_error(self):
        data, config, _, mark, _ = example()
        for x in (9.998, 10.002):
            mark.update(x_mm=x, y_mm=4.5, fit_error_mm=.002)
            self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_no_inferred_cathode_or_unverified_geometry(self):
        for field in ('pin', 'source', 'radius_mm', 'pads'):
            with self.subTest(field=field):
                data, config, part, _, rule = example('D1', 'bar')
                target = part if field == 'pads' else rule
                del target[field]
                self.assertEqual(review(data, config)['status'], 'needs_review')

    def test_changing_pin_definition_is_not_a_repair(self):
        data, config, _, mark, rule = example('D1', 'bar')
        mark['x_mm'] = 8.5
        before = review(data, config)
        changed = dict(schema=1, components={'D1': {'pin_mark': dict(rule, pin='1')}})
        after = review(data, changed)
        summary = compare(before, after)['summary']
        self.assertEqual((summary['constraint_changes'], summary['recovered']), (1, 0))
        mark['x_mm'] = 11.5
        self.assertEqual(compare(before, review(data, config))['summary']['recovered'], 1)

    def test_invalid_inputs_are_rejected(self):
        data, config, part, mark, rule = example()
        for obj, key, value in [(rule, 'radius_mm', 0), (rule, 'kind', 'invalid'),
                                (mark, 'state', 'invalid'), (mark, 'x_mm', float('nan')),
                                (part['pads'][0], 'y_mm', False), (part, 'silk_marks_complete', 'yes')]:
            with self.subTest(key=key):
                old, obj[key] = obj[key], value
                with self.assertRaises(InputError):
                    review(data, config)
                obj[key] = old


if __name__ == '__main__':
    unittest.main()
