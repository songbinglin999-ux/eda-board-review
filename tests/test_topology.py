import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'eda-board-review' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from review import InputError
import topology


def line(net, start, end):
    return dict(net=net, layer_id=1, start_mm=start, end_mm=end)


def sample():
    parts, pins, pads = {}, {}, []

    def part(ref, *items):
        pins[ref] = {str(i): net for i, (net, x, y) in enumerate(items, 1)}
        physical = [dict(pin=str(i), x_mm=x, y_mm=y) for i, (_, x, y) in enumerate(items, 1)]
        parts[ref] = dict(pins=dict(pins[ref]), pads=physical)
        pads.extend(dict(net=net, layer_id=1, kind='pad', position_mm=[x, y]) for net, x, y in items)

    part('J1', ('V', 0, 0), ('P', 0.001, 3), ('N', 0, 4))
    part('U1', ('V', 5, 0), ('G', 5, 1), ('P', 5, 3), ('N', 5, 4), ('ADC', 4, 5))
    part('C1', ('V', 4, 0), ('G', 4, 1))
    part('U2', ('OUT', 0, 5))
    part('R1', ('OUT', 1, 5), ('ADC', 2, 5))
    part('C2', ('ADC', 3, 5), ('AG', 3, 6))
    traces = [line('V', [0, 0], [4, 0]), line('V', [5, 0], [4, 0]), line('G', [5, 1], [4, 1]),
              line('P', [0, 3], [5, 3]), line('N', [0, 4], [5, 4])]
    geo = dict(net_lines=traces, route_junction_exclusions=pads, via_sizes=[], vias=0, pours=[])
    return dict(schema=1, components=parts, schematic_pins=pins, native_rules={'copper_layer_ids': [1, 15, 16, 2]},
                geometry=geo, capture={'design_sha256': 'a' * 64})


PAIR = dict(kind='matched_pair', positive='P', negative='N', max_skew_mm=0.1)
CAP = dict(kind='decoupling', net='V', ground_net='G', feed=['J1', '1'], ic=['U1', '1', '2'],
           capacitor=['C1', '1', '2'], max_supply_mm=1, max_return_mm=1)
RC = dict(kind='rc_filter', net='ADC', input_net='OUT', ground_net='AG', driver=['U2', '1'],
          resistor=['R1', '1', '2'], capacitor=['C2', '1', '2'], receiver=['U1', '5'],
          resistance_ohm=[990, 1010], capacitance_f=[9e-9, 11e-9], allowed_hz=[14000, 18000])
PLANE = dict(kind='reference_plane', net='P', ground_net='G', signal_layer=1, plane_layer=15,
             plane=dict(source='教学铜皮', layer_id=15, net='G', design_sha256='a' * 64,
                        bounds_mm=[-1, 0, 6, 6], voids_mm=[[2, 3.5, 3, 4]]))
VIAS = dict(kind='return_vias', net='CLK', ground_net='G', max_distance_mm=1)


def rules(*cases):
    return dict(schema=1, checks=[dict({'source': '教学约束', 'id': str(i)}, **rule) for i, rule in enumerate(cases)])


class TopologyTests(unittest.TestCase):
    def setUp(self):
        self.board = sample()
        self.geo = self.board['geometry']

    def run_case(self, rule, status):
        report = topology.review(self.board, rules(rule))
        self.assertEqual(report['status'], status, report)
        return report['checks'][0]

    def test_filter_corners_and_swapped_roles(self):
        row = self.run_case(RC, 'pass')
        self.assertAlmostEqual(row['pole_hz'][0], 14325.38, delta=0.1)
        self.run_case(dict(RC, allowed_hz=[15000, 18000]), 'fail')
        self.run_case(dict(RC, resistor=['R1', '2', '1']), 'fail')
        self.board['schematic_pins']['R1']['1'] = 'WRONG'
        self.run_case(RC, 'needs_review')

    def test_feed_order_and_incomplete_ground(self):
        self.assertTrue(self.run_case(CAP, 'pass')['cap_first'])
        self.run_case(dict(CAP, max_return_mm=0.8), 'fail')
        self.geo['pours'].append({'net': 'G'})
        self.run_case(CAP, 'needs_review')
        self.board['components']['C1']['pads'][0]['x_mm'] = 5
        self.board['components']['U1']['pads'][0]['x_mm'] = 4
        result = self.run_case(CAP, 'fail')
        self.assertFalse(result['cap_first'])
        self.assertIn('unverified', result)

    def test_pair_length_measures_trace_not_airline(self):
        self.assertEqual(self.run_case(PAIR, 'pass')['skew_mm'], 0)
        self.geo['net_lines'][-1:] = [line('N', [0, 4], [2.5, 5]), line('N', [2.5, 5], [5, 4])]
        row = self.run_case(PAIR, 'fail')
        self.assertAlmostEqual(row['skew_mm'], 29 ** .5 - 5)
        self.geo['net_lines'].append(line('N', [2.5, 5], [3, 5]))
        self.run_case(PAIR, 'needs_review')

    def test_pair_rejects_unknown_and_disconnected_paths(self):
        for key in ('route_junction_exclusions', 'via_sizes', 'pours'):
            saved = self.geo.pop(key)
            self.run_case(PAIR, 'needs_review')
            self.geo[key] = saved
        self.geo['net_lines'][-1:] = [line('N', [0, 4], [2, 4]), line('N', [2.001, 4], [5, 4])]
        self.run_case(PAIR, 'needs_review')

    def test_pair_rejects_self_crossing_and_partial_vias(self):
        self.geo['vias'] = 1
        self.run_case(PAIR, 'needs_review')
        self.geo['vias'] = 0
        self.geo['net_lines'][-1:] = [line('N', [0, 4], [4, 5]), line('N', [4, 5], [1, 5]),
                                     line('N', [1, 5], [5, 4])]
        self.run_case(PAIR, 'needs_review')

    def test_reference_plane_window_and_diagonal_crossing(self):
        self.run_case(PLANE, 'pass')
        self.geo['net_lines'][-2] = line('P', [0, 2], [5, 5])
        x, y = self.run_case(PLANE, 'fail')['position_mm']
        self.assertAlmostEqual(x, 2.75)
        self.assertAlmostEqual(y, 3.65)
        self.geo['net_lines'][-2] = line('P', [-2, 3], [5, 3])
        self.run_case(PLANE, 'needs_review')

    def test_reference_plane_evidence_must_match_design(self):
        self.run_case(dict(PLANE, plane_layer=16), 'needs_review')
        self.run_case(dict(PLANE, plane=dict(PLANE['plane'], voids_mm=None)), 'needs_review')
        self.board['capture']['design_sha256'] = 'b' * 64
        self.run_case(PLANE, 'needs_review')

    def test_return_distance_reports_worst_location(self):
        self.run_case(VIAS, 'needs_review')
        self.geo.update(vias=3, via_sizes=[dict(net='CLK', x_mm=0, y_mm=0), dict(net='CLK', x_mm=3, y_mm=0),
                                         dict(net='G', x_mm=1, y_mm=0)])
        row = self.run_case(VIAS, 'fail')
        self.assertEqual(row['position_mm'], [3, 0])
        self.assertEqual(row['over_limit_mm'], [[3, 0]])
        self.run_case(dict(VIAS, max_distance_mm=2), 'pass')
        self.geo['vias'] = 2
        self.run_case(VIAS, 'needs_review')

    def test_invalid_rule_and_missing_evidence(self):
        self.run_case(dict(CAP, source=None), 'needs_review')
        for invalid in (dict(PAIR, max_skew_mm=True), dict(PAIR, typoo=1), dict(RC, allowed_hz=[1, 0])):
            with self.assertRaises(InputError):
                topology.review(self.board, rules(invalid))

    def test_cli_status_protects_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            board, config, out = (Path(td) / item for item in ('board.json', 'rules.json', 'report.json'))
            board.write_text(json.dumps(self.board))
            cmd = [sys.executable, '-B', str(SCRIPTS / 'topology.py'), str(board), str(config), '--output']
            for case, code in ((PAIR, 0), (dict(CAP, max_supply_mm=0.5), 1), (VIAS, 3)):
                config.write_text(json.dumps(rules(case)))
                self.assertEqual(subprocess.run([*cmd, str(out)], capture_output=True).returncode, code)
                self.assertEqual(json.loads(out.read_text())['status'], {0: 'pass', 1: 'fail', 3: 'needs_review'}[code])
            self.assertEqual(subprocess.run([*cmd, str(board)], capture_output=True).returncode, 2)
            self.assertEqual(json.loads(board.read_text()), self.board)
