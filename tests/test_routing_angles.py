import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/eda-board-review/scripts"
sys.path.insert(0, str(SCRIPTS))
from routing_angles import routing_angles


def line(start, end, layer=1, net="DATA", identifier="seg"):
    return {"net": net, "id": identifier, "layer_id": layer, "start_mm": start, "end_mm": end}


def review(lines, **geometry):
    return routing_angles(dict({"net_lines": lines, "route_junction_exclusions": []}, **geometry),
                          ["DATA"])["nets"]["DATA"]


class RoutingAnglesTest(unittest.TestCase):
    def test_import_quantisation_changes_heading_and_corner_confidence(self):
        tiny = line([.000009, -.000010], [0, 0])
        long = line([0, 0], [-1, 0])
        self.assertEqual(review([tiny, long])['status'], 'fail')
        result = review([tiny, long], coordinate_error_mm=1e-6)
        self.assertEqual(result['status'], 'needs_review')
        self.assertEqual(result['corners'][0]['status'], 'needs_review')
        self.assertEqual(result['segments'][0]['status'], 'needs_review')
        normal = line([.9, -1], [0, 0])
        self.assertEqual(review([normal, long], coordinate_error_mm=1e-6)['status'], 'fail')
        with self.assertRaises(ValueError):
            review([normal], coordinate_error_mm=-1)

    def test_undirected_headings_and_inclusive_tolerance(self):
        for angle, expected in [(0, "pass"), (45, "pass"), (90, "pass"), (135, "pass"), (-45, "pass"),
                                (179.5, "pass"), (46, "pass"), (46.00001, "fail"), (25, "fail")]:
            end = [math.cos(math.radians(angle)), math.sin(math.radians(angle))]
            for a, b in (([0, 0], end), (end, [0, 0])):
                with self.subTest(angle=angle, end=b):
                    result = review([line(a, b)])
                    self.assertEqual(result["status"], expected)
                    self.assertAlmostEqual(result["segments"][0]["heading_deg"], angle % 180)

    def test_travel_turn_independent_of_segment_order_and_direction(self):
        origin, joint = [0, 0], [1, 0]
        for end, turn, expected in [([2, 0], 0, "pass"), ([2, 1], 45, "pass"), ([2, -1], 45, "pass"),
                                    ([1, 1], 90, "fail"), ([0, 1], 135, "fail")]:
            for orient1 in ((origin, joint), (joint, origin)):
                for orient2 in ((joint, end), (end, joint)):
                    for lines in ([line(*orient1), line(*orient2)], [line(*orient2), line(*orient1)]):
                        with self.subTest(turn=turn, lines=lines):
                            result = review(lines)
                            self.assertEqual(result["status"], expected)
                            self.assertTrue(all(s["status"] == "pass" for s in result["segments"]))
                            corner, = result["corners"]
                            self.assertEqual((corner["turn_deg"], corner["status"]), (turn, expected))

    def test_special_endpoints_are_not_plain_bends(self):
        lines = [line([0, 0], [1, 0]), line([1, 0], [1, 1])]
        for kind, layer in [("pad", 1), ("arc", 1), ("via", None)]:
            special = {"net": "DATA", "layer_id": layer, "position_mm": [1, 0], "kind": kind}
            result = review(lines, route_junction_exclusions=[special])
            self.assertEqual(result["corners"], [])
            self.assertEqual(result["excluded"][0]["kinds"], [kind])
            for mismatch in [dict(special, net="CLK"), dict(special, layer_id=2)]:
                self.assertEqual(review(lines, route_junction_exclusions=[mismatch])["corners"][0]["status"], "fail")
        pad = dict(special, kind="pad", layer_id=1, position_mm=[1.00104, -0.00084])
        self.assertEqual(review(lines, route_junction_exclusions=[pad])["excluded"][0]["kinds"], ["pad"])
        pad["position_mm"] = [1.004, 0]
        self.assertEqual(review(lines, route_junction_exclusions=[pad])["corners"][0]["status"], "fail")

    def test_missing_context_never_confirms_bend_and_segment_evidence_survives(self):
        at = [1, 0]
        lines = [line([0, 0], at), line(at, [1, 1])]
        result = review(lines, route_junction_exclusions=None)
        self.assertEqual((result["status"], result["corners"][0]["turn_deg"]), ("needs_review", 90))
        result = review(lines + [line([10, 1], [11, 3])], route_junction_exclusions=None)
        self.assertEqual((result["status"], result["corners"][0]["status"]), ("fail", "needs_review"))
        result = review(lines, route_junction_exclusions=None, via_sizes=[{"net": "DATA", "x_mm": 1, "y_mm": 0}])
        self.assertEqual(result["excluded"][0]["kinds"], ["via"])
        self.assertEqual(review([])["status"], "needs_review")
        self.assertEqual(review([line(at, at)])["status"], "needs_review")

    def test_branches_overlaps_and_layers_are_not_ordinary_turns(self):
        at = [1, 0]
        lines = [line([0, 0], at), line(at, [1, 1])]
        for extra, why in [(line(at, [2, 0]), "branch"), (line([0, -1], [2, 1]), "unsplit_branch")]:
            result = review(lines + [extra])
            self.assertEqual(result["corners"], [])
            self.assertEqual(result["excluded"][0]["reason"], why)
        result = review(lines + [line(at, [2, 0], 2)])
        self.assertEqual(result["corners"][0]["status"], "fail")
        self.assertEqual(result["excluded"][0]["reason"], "cross_layer")
        across = review([lines[0], line(at, [2, 1], 2)])
        self.assertEqual(across["corners"], [])
        compliant_turn = [line([0, 0], at), line(at, [2, 1]), line([1, -2], [1, 2])]
        result = review(compliant_turn)
        self.assertEqual(result["corners"], [])
        self.assertEqual(result["excluded"][0]["reason"], "unsplit_branch")
        result = review([line([0, 0], at), line(at, [-1, 0])])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["unverified"][0]["reason"], "overlapping_segments")

    def test_known_native_copper_layers_exclude_graphics(self):
        geometry = {"net_lines": [line([0, 0], [2, 1], 3), line([0, 0], [5, 0], 15)]}
        net = routing_angles(geometry, ["DATA"], [1, 2, 15])["nets"]["DATA"]
        self.assertEqual(net["status"], "pass")
        self.assertEqual([row["layer_id"] for row in net["segments"]], [15])
        self.assertEqual(routing_angles(geometry, ["DATA"])["nets"]["DATA"]["status"], "needs_review")

    def test_inventory_cli_preserves_default_and_only_checks_requested_nets(self):
        snapshot = ROOT / "evidence/orientation/correct/snapshot.json"
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "inventory.json"
            cmd = [sys.executable, str(SCRIPTS / "inventory.py"), str(snapshot), "--output", str(output)]
            subprocess.run(cmd, check=True)
            default = json.loads(output.read_text())
            self.assertNotIn("routing_angles", default)
            subprocess.run(cmd + ["--angle-net", "NO_DATA", "--angle-net", "CLK"], check=True)
            result = json.loads(output.read_text())
            angles = result.pop("routing_angles")
            self.assertEqual(result, default)
            self.assertEqual(set(angles["nets"]), {"NO_DATA", "CLK"})
            self.assertEqual(angles["nets"]["NO_DATA"]["status"], "needs_review")
