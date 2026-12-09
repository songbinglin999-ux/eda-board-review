import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/eda-board-review/scripts'))
from preflight import evaluate


class PreflightTest(unittest.TestCase):
    def setUp(self):
        path = ROOT / 'evidence/drc-preflight/pins-correct-snapshot.json'
        self.snapshot = json.loads(path.read_text(encoding='utf-8'))
        self.native = self.snapshot['native_rules']

    def evaluate_snapshot(self, process='fr4-2l-1oz', edge='routed'):
        report = evaluate(process, edge, self.snapshot)
        return report['status'], {row['id']: row for row in report['checks']}

    def test_shared_defaults_on_public_pins_board(self):
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'pass')
        self.assertEqual(checks['default_scope']['status'], 'pass')
        self.assertEqual(checks['track_width_min']['actual'], 0.127)
        self.assertAlmostEqual(checks['track_to_track_min']['actual'], 0.10199878)
        self.assertAlmostEqual(checks['outline_to_Copper/Plane Zone']['actual'], 0.254)
        self.assertEqual(checks['through_via_min_drill']['status'], 'pass')

    def test_copper_weight_can_fail_even_with_clean_native_drc(self):
        status, checks = self.evaluate_snapshot(process='fr4-2l-2oz')
        self.assertEqual(status, 'fail')
        self.assertEqual(checks['current_project_pcb_drc']['status'], 'pass')
        self.assertEqual(checks['track_width_min']['status'], 'fail')
        self.assertEqual(checks['track_to_track_min']['status'], 'fail')

    def test_project_geometry_failure_is_blocking(self):
        self.snapshot['drc']['pcb_count'] = 1
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'fail')
        self.assertEqual(checks['current_project_pcb_drc']['status'], 'fail')

    def test_vcut_needs_a_separate_centerline_check(self):
        status, checks = self.evaluate_snapshot(edge='vcut')
        self.assertEqual(status, 'fail')
        self.assertEqual(checks['outline_to_Track']['status'], 'fail')
        self.assertEqual(checks['vcut_centerlines']['status'], 'needs_review')

    def test_per_net_track_rule_prevents_whole_board_pass(self):
        sda = next(row for row in self.native['net_rules'] if row['name'] == 'SDA')
        sda['Track'] = 'copperThickness2oz'
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'needs_review')
        self.assertEqual(checks['default_scope']['status'], 'needs_review')

    def test_net_pair_override_requires_review(self):
        # The entries are opaque to this check; the existence of one changes the scope.
        self.native['net_pair_rules']['Safe Spacing'].append({})
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'needs_review')
        self.assertEqual(checks['default_scope']['status'], 'needs_review')

    def test_missing_assignment_table_is_unknown(self):
        del self.native['net_rules']
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'needs_review')
        self.assertEqual(checks['default_scope']['status'], 'needs_review')

    def test_unreadable_pair_table_is_unknown_even_with_an_extra_key(self):
        del self.native['net_pair_rules']['Safe Spacing']
        self.native['net_pair_rules']['Other'] = []
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'needs_review')
        self.assertEqual(checks['default_scope']['status'], 'needs_review')

    def test_old_snapshot_cannot_turn_missing_rules_into_a_pass(self):
        del self.snapshot['native_rules']
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'needs_review')
        self.assertEqual(checks['current_project_pcb_drc']['status'], 'pass')
        self.assertEqual(checks['track_width_min']['status'], 'needs_review')
        self.assertIsNone(checks['track_width_min']['actual'])

    def test_mixed_edge_checks_milled_edges_and_flags_internal_scores(self):
        status, checks = self.evaluate_snapshot(edge='mixed')
        self.assertEqual(status, 'needs_review')
        self.assertEqual(checks['outline_to_Track']['status'], 'pass')
        self.assertEqual(checks['vcut_centerlines']['status'], 'needs_review')

    def test_differential_pair_and_unassigned_board_pad_require_review(self):
        self.native['differential_pairs'].append({'name': 'USB'})
        self.snapshot['components']['J1']['pins']['1'] = 'PCB_ONLY'
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'needs_review')
        scope = checks['default_scope']['actual']
        self.assertEqual(scope['differential_pairs'], 1)
        self.assertEqual(scope['missing_net_rules'], ['PCB_ONLY'])

    def test_through_via_checks_actual_diameter_difference(self):
        geometry = self.snapshot['geometry']
        geometry['vias'] = 1
        geometry['via_sizes'] = [{'id': 'via-1', 'type': 0, 'drill_mm': 0.45, 'diameter_mm': 0.50}]
        status, checks = self.evaluate_snapshot()
        self.assertEqual(status, 'fail')
        self.assertEqual(checks['via_geometry']['status'], 'fail')
        geometry['via_sizes'][0]['type'] = 1
        self.assertEqual(self.evaluate_snapshot()[0], 'needs_review')

    def test_custom_preset_requires_verified_origin_and_unchanged_other_settings(self):
        path = ROOT / 'evidence/drc-preflight/pins-prepared-snapshot.json'
        prepared = json.loads(path.read_text(encoding='utf-8'))
        def status(original):
            return evaluate('fr4-2l-2oz', 'routed', prepared, original)['status']
        self.assertEqual(status(None), 'needs_review')
        self.assertEqual(status(self.snapshot), 'pass')
        self.native['pcb_id'] += 'different'
        self.assertEqual(status(self.snapshot), 'needs_review')
        self.native['pcb_id'] = prepared['native_rules']['pcb_id']
        del self.native['config']['Expansion']
        self.assertEqual(status(self.snapshot), 'needs_review')
