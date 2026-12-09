import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/eda-board-review/scripts'))
from prepare_drc import planned_rules, prepare, same_rules, track_settings


class PrepareDrcTest(unittest.TestCase):
    def setUp(self):
        path = ROOT / 'evidence/drc-preflight/pins-correct-snapshot.json'
        self.snapshot = json.loads(path.read_text(encoding='utf-8'))
        self.native = self.snapshot['native_rules']

    def test_changes_only_two_minima_and_never_rounds_down(self):
        config, old, new = planned_rules(self.snapshot, 'fr4-2l-2oz')
        self.assertTrue(all(x >= 0.16 for x in new))
        sizes, row, i = track_settings(config)
        sizes['minValue'], row[i] = old
        self.assertEqual(config, self.native['config'])

    def test_repeated_preparation_preserves_stricter_custom_width(self):
        sizes, _, _ = track_settings(self.native['config'])
        sizes['minValue'] = 0.24
        config, _, new = planned_rules(self.snapshot, 'fr4-2l-2oz')
        self.assertEqual(new[0], 0.24)
        self.native['config'] = config
        again, before, after = planned_rules(self.snapshot, 'fr4-2l-2oz')
        self.assertEqual(before, after)
        self.assertEqual(config, again)

    def test_dedicated_net_rule_or_too_narrow_starting_width_stops_preparation(self):
        self.native['net_rules'][0]['Track'] = 'dedicated'
        with self.assertRaises(ValueError):
            planned_rules(self.snapshot, 'fr4-2l-2oz')
        self.native['net_rules'][0]['Track'] = 'default'
        sizes, _, _ = track_settings(self.native['config'])
        sizes['defaultValue'] = 0.14
        with self.assertRaises(ValueError):
            planned_rules(self.snapshot, 'fr4-2l-2oz')

    def test_unknown_material_or_special_factory_preset_stops_preparation(self):
        self.native['stackup_materials'] = ['Aluminum']
        with self.assertRaises(ValueError):
            planned_rules(self.snapshot, 'fr4-2l-2oz')
        self.native['stackup_materials'] = ['FR4']
        self.native['name'] = 'JLCPCB Capability(Aluminum Substrate Board)'
        with self.assertRaises(ValueError):
            planned_rules(self.snapshot, 'fr4-2l-2oz')

    def test_existing_output_and_nested_output_are_rejected_before_opening_editor(self):
        index = ROOT / 'examples/pins/correct/Pins.eprj3'
        with tempfile.TemporaryDirectory() as existing:
            for output in (Path(existing), index.parent / 'nested'):
                with self.subTest(output=output), self.assertRaises(ValueError):
                    prepare(None, index, output, 'fr4-2l-2oz')

    def test_readback_comparison_checks_structure_and_meaningful_numeric_changes(self):
        self.assertTrue(same_rules([0.1759966], [0.17599659999999998]))
        self.assertFalse(same_rules({'a': [0.3]}, {'a': [0.299999]}))
        self.assertFalse(same_rules({'a': True}, {'a': 1}))
        self.assertFalse(same_rules({'a': []}, {'b': []}))
