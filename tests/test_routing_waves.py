import json
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/eda-board-review/scripts"
sys.path.insert(0, str(SCRIPTS))
from routing_angles import routing_angles
from routing_waves import routing_waves


ONE_DETOUR = [(0, 0), (1, 0), (2, 1), (3, 1), (4, 0), (5, 0)]
TWO_DETOURS = ONE_DETOUR + [(6, 1), (7, 1), (8, 0), (9, 0)]


def traces(points):
    return [{"id": f"s{i}", "net": "DATA", "layer_id": 1, "width_mm": 0.2,
             "start_mm": list(a), "end_mm": list(b)} for i, (a, b) in enumerate(zip(points, points[1:]))]


def geometry(lines, **extra):
    return {"net_lines": lines, "route_junction_exclusions": [], **extra}


def net_result(lines, **extra):
    return routing_waves(geometry(lines, **extra), ["DATA"])["nets"]["DATA"]


class RoutingWavesTest(unittest.TestCase):
    def test_shortest_staircase_is_not_a_detour(self):
        # The horizontal-diagonal-horizontal path crosses the chord twice
        # but cannot be shortened with 45-degree routing.
        for points in ([(0, 0), (1, 0), (2, 1), (3, 1)],
                       [(5, 3), (5, 2), (4, 1), (4, 0)]):
            board = geometry(traces(points))
            waves = routing_waves(board, ["DATA"])
            net = waves["nets"]["DATA"]
            chain, = net["chains"]
            self.assertEqual(chain["excursion_count"], 2)
            self.assertGreater(chain["excess_length_mm"], 0)
            self.assertAlmostEqual(chain["min_45_mm"], 2 + math.sqrt(2), places=5)
            self.assertEqual(chain["excess_45_mm"], 0)
            self.assertEqual(net["classification"], "at_45_minimum")
            self.assertEqual(waves["summary"]["at_45_minimum"], 1)
            self.assertEqual(waves["summary"]["review_detour"], 0)
            self.assertEqual(waves["summary"]["repeated_chains"], 1)

    def test_mixed_chains_and_adjusted_angles_do_not_hide_detours(self):
        lines = traces([(0, 4), (1, 4), (2, 5), (3, 5)])
        more = [dict(s, id="other" + s["id"]) for s in traces(TWO_DETOURS)]
        waves = routing_waves(geometry(lines + more), ["DATA"])
        self.assertEqual(waves["summary"]["review_detour"], 1)
        self.assertEqual(waves["summary"]["at_45_minimum"], 1)
        self.assertEqual(waves["nets"]["DATA"]["classification"], "possible_unnecessary_meander")
        skew = traces([(0, 0), (1, 0), (2, 1.001), (3, 1.001)])
        self.assertEqual(routing_angles(geometry(skew), ["DATA"])["status"], "pass")
        chain, = net_result(skew)["chains"]
        self.assertIsNone(chain["excess_45_mm"])
        self.assertEqual(chain["assessment"], "review_direction")
        tuned = routing_waves(geometry(lines), [], ["DATA"])
        self.assertEqual(tuned["summary"]["declared_length_tuning"], 1)
        self.assertEqual(tuned["summary"]["at_45_minimum"], 0)

    def test_repeated_45_degree_detours_with_measured_excess(self):
        lines = traces(TWO_DETOURS)
        self.assertEqual(routing_angles(geometry(lines), ["DATA"])["status"], "pass")
        result = net_result(lines)
        self.assertEqual((result["status"], result["classification"]),
                         ("needs_review", "possible_unnecessary_meander"))
        chain, = result["chains"]
        self.assertEqual(chain["layer_id"], 1)
        self.assertEqual(chain["excursion_count"], 2)
        self.assertEqual(set(chain["segment_ids"]), {s["id"] for s in lines})
        self.assertEqual({tuple(chain["start_mm"]), tuple(chain["end_mm"])}, {(0, 0), (9, 0)})
        self.assertAlmostEqual(chain["path_length_mm"], 5 + 4 * math.sqrt(2), places=5)
        self.assertAlmostEqual(chain["chord_mm"], 9)
        self.assertAlmostEqual(chain["excess_length_mm"], 4 * (math.sqrt(2) - 1), places=5)

    def test_opposite_side_detours_and_deterministic_edge_orientation(self):
        points = ONE_DETOUR + [(6, -1), (7, -1), (8, 0), (9, 0)]
        lines = traces(points)
        expected = net_result(lines)
        self.assertEqual(expected["classification"], "possible_unnecessary_meander")
        self.assertEqual(expected["chains"][0]["excursion_count"], 2)
        for seed in range(6):
            rng = random.Random(seed)
            shuffled = [dict(s, start_mm=s["end_mm"], end_mm=s["start_mm"]) if rng.getrandbits(1)
                        else s for s in lines]
            rng.shuffle(shuffled)
            with self.subTest(seed=seed):
                self.assertEqual(net_result(shuffled), expected)

    def test_normal_straight_and_single_obstacle_detour(self):
        for points in ([(0, 0), (4, 0), (6, 0)], ONE_DETOUR):
            with self.subTest(points=points):
                result = net_result(traces(points))
                self.assertEqual((result["status"], result["classification"]),
                                 ("pass", "no_repeated_excursion"))

    def test_transverse_amplitude_survives_subdivision_and_rotation(self):
        points = [(x * 0.04, y * 0.04) for x, y in TWO_DETOURS]
        subdivided = [points[0]]
        for (x, y), (u, v) in zip(points, points[1:]):
            subdivided.extend([(x + (u - x) * i / 4, y + (v - y) * i / 4) for i in (1, 2, 3)])
            subdivided.append((u, v))
        rotated = [(5 - y, 8 + x) for x, y in subdivided]
        result = net_result(traces(rotated))
        self.assertEqual(result["classification"], "possible_unnecessary_meander")
        self.assertEqual(result["chains"][0]["excursion_count"], 2)
        tiny = [(x, y * 0.005) for x, y in TWO_DETOURS]
        self.assertEqual(net_result(traces(tiny))["classification"], "no_repeated_excursion")
        for amplitude, expected in [(0.02, "possible_unnecessary_meander"), (0.019999, "no_repeated_excursion")]:
            shifted = [(x, 15 + y * amplitude) for x, y in TWO_DETOURS]
            self.assertEqual(net_result(traces(shifted))["classification"], expected)

    def test_intent_does_not_certify_electrical_length(self):
        board = geometry(traces(TWO_DETOURS))
        ordinary = routing_waves(board, ["DATA"])["nets"]["DATA"]
        tuned = routing_waves(board, [], length_tuned_nets=["DATA"])["nets"]["DATA"]
        self.assertEqual((tuned["status"], tuned["classification"]), ("needs_review", "declared_length_tuning"))
        self.assertEqual(tuned["chains"][0]["path_length_mm"], ordinary["chains"][0]["path_length_mm"])

    def test_independent_fragments_do_not_combine_into_meander(self):
        lines = traces(TWO_DETOURS)
        spur = dict(lines[0], id="spur", start_mm=[4, 0], end_mm=[4, -1])
        crossing = dict(lines[0], id="cross", start_mm=[4.5, -2], end_mm=[4.5, 2])
        via = {"kind": "via", "net": "DATA", "layer_id": None, "position_mm": [4, 0]}
        cases = [
            ("branch", lines + [spur], {}),
            ("uncut crossing", lines + [crossing], {}),
            ("via", lines, {"route_junction_exclusions": [via]}),
            ("layer", lines[:4] + [dict(s, layer_id=2) for s in lines[4:]], {}),
            ("gap", lines[:4] + lines[5:], {}),
            ("other net", lines[:4] + [dict(lines[4], net="OTHER")] + lines[5:], {}),
        ]
        for name, split, extra in cases:
            with self.subTest(name=name):
                result = net_result(split, **extra)
                self.assertNotEqual(result["classification"], "possible_unnecessary_meander")
                self.assertTrue(all(c["excursion_count"] < 2 for c in result["chains"]))

    def test_missing_junction_context_and_absent_net_remain_unverified(self):
        for geo in (geometry(traces(TWO_DETOURS), route_junction_exclusions=None), geometry([])):
            with self.subTest(lines=len(geo["net_lines"])):
                result = routing_waves(geo, ["DATA"])["nets"]["DATA"]
                self.assertEqual(result["status"], "needs_review")
                self.assertEqual(result["classification"], "insufficient_geometry")

    def test_cli_keeps_default_inventory_and_selects_declared_nets(self):
        snapshot = ROOT / "evidence/orientation/correct/snapshot.json"
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "inventory.json"
            cmd = [sys.executable, str(SCRIPTS / "inventory.py"), str(snapshot), "--output", str(out)]
            subprocess.run(cmd, check=True)
            default = json.loads(out.read_text())
            self.assertNotIn("routing_waves", default)
            subprocess.run(cmd + ["--wave-net", "UNCONNECTED", "--length-tuned-net", "CLK"], check=True)
            full = json.loads(out.read_text())
        waves = full.pop("routing_waves")
        self.assertEqual(full, default)
        self.assertEqual(set(waves["nets"]), {"UNCONNECTED", "CLK"})
        self.assertEqual(waves["nets"]["UNCONNECTED"]["status"], "needs_review")
