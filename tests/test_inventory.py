from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/eda-board-review/scripts"))
from inventory import checklist


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.snapshot = {
            "schema": 1,
            "components": {"J1": {"x_mm": 2, "y_mm": -7, "side": "bottom",
                                  "rotation_deg": 90, "pins": {"1": "SDA"}}},
            "silkscreen": [{"text": "SENSOR", "x_mm": 2, "y_mm": -6, "side": "bottom"}],
            "geometry": {"net_lines": [], "pours": [], "filled_copper_primitive_count": 0,
                         "ratlines": None, "vias": 0}
        }

    def test_no_geometry_does_not_create_a_pass(self):
        result = checklist(self.snapshot)
        self.assertEqual([r["category"] for r in result],
                         ["布局", "布线", "铺铜", "丝印", "极性与接口方向", "装配空间"])
        self.assertTrue(all(r["status"] == "needs_review" for r in result))
        self.assertIsNone(result[1]["evidence"]["shortest_segment"])
        self.assertEqual(result[1]["evidence"]["by_net"], {})
        self.assertEqual(result[3]["evidence"]["nearest_different_text_by_side"], {})
        self.assertIsNone(result[2]["evidence"]["native_ratlines"])
        self.assertEqual(result[4]["evidence"]["pins_by_ref"]["J1"], {"1": "SDA"})
        self.assertEqual(result[5]["evidence"]["bottom_parts"], 1)

    def test_connector_candidates_include_through_parts_but_not_mixed_thermal_pads(self):
        parts = self.snapshot["components"]
        for ref, holes in [("X2", [True, True]), ("U8", [False, True]), ("X3", [None]),
                           ("USB2", [False, True]), ("SW1", [False])]:
            parts[ref] = dict(parts["J1"], pads=[{"pin": str(i), "through_hole": value}
                                                for i, value in enumerate(holes, 1)])
        row = checklist(self.snapshot)[4]
        self.assertEqual(row["status"], "needs_review")
        candidates = row["evidence"]["connector_candidates"]
        self.assertEqual({item["ref"] for item in candidates}, {"J1", "X2", "USB2", "SW1"})
        self.assertEqual(row["evidence"]["pads_by_ref"],
                         {ref: parts[ref].get("pads") for ref in ("J1", "X2", "USB2", "SW1")})

    def test_pad_pair_prescreen_keeps_both_nets_without_guessing_polarity(self):
        part = self.snapshot["components"]["J1"]
        part.update(pins={"1": "GND", "2": "VDD"},
                    pads=[{"pin": "1", "shape": "square"}, {"pin": "2", "shape": "circle"}])
        self.snapshot["schematic_pins"] = {"J1": {"1": "VDD", "2": "GND"}}
        row = checklist(self.snapshot)[4]
        self.assertEqual(row["status"], "needs_review")
        pair, = row["evidence"]["pad_polarity_candidates"]
        self.assertEqual(pair["pads"], [
            {"pin": "1", "shape": "square", "pcb": "GND", "schematic": "VDD"},
            {"pin": "2", "shape": "circle", "pcb": "VDD", "schematic": "GND"}])

    def test_pin_mark_candidates_only_prescreen_designators_and_marks(self):
        parts = self.snapshot["components"]
        for ref in ("U1", "IC12", "D2", "LED3", "ZD4", "vd5", "USB1", "D", "U1A", "R1"):
            parts[ref] = dict(parts["J1"])
        marks = [{"symbol": "triangle", "side": "top", "x_mm": 2, "y_mm": -6, "state": "intact"}]
        parts["U1"].update(side="top", silk_marks=marks)
        parts["D2"]["silk_marks"] = []
        row = checklist(self.snapshot)[4]
        self.assertEqual(row["status"], "needs_review")
        candidates = {c["ref"]: c for c in row["evidence"]["pin_mark_candidates"]}
        self.assertEqual({ref: c["kind"] for ref, c in candidates.items()}, {
            "U1": "pin1", "IC12": "pin1", "D2": "cathode", "LED3": "cathode",
            "ZD4": "cathode", "vd5": "cathode"})
        self.assertEqual(candidates["U1"]["side"], "top")
        self.assertEqual(candidates["U1"]["silk_marks"], marks)
        self.assertEqual(candidates["D2"], {"ref": "D2", "side": "bottom",
                                            "kind": "cathode", "silk_marks": []})
        self.assertIsNone(candidates["LED3"]["silk_marks"])

    def test_shortest_segment_retains_source_coordinates(self):
        self.snapshot["geometry"]["net_lines"] = [
            {"net": "SCL", "layer_id": 2, "start_mm": [2, -7], "end_mm": [2, -5]},
            {"net": "SDA", "layer_id": 1, "start_mm": [5, 5], "end_mm": [5.3, 5.4]},
        ]
        result = checklist(self.snapshot)[1]
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["evidence"]["shortest_segment"],
                         dict(self.snapshot["geometry"]["net_lines"][1], length_mm=0.5))

    def test_multi_branch_net_reports_lengths_and_layer_presence(self):
        self.snapshot["geometry"]["net_lines"] = [
            {"net": "SDA", "layer_id": 1, "start_mm": [0, 0], "end_mm": [2, 0]},
            {"net": "SDA", "layer_id": 1, "start_mm": [2, 0], "end_mm": [2, 3]},
            {"net": "SDA", "layer_id": 2, "start_mm": [2, 0], "end_mm": [3, 0]},
            {"net": "SCL", "layer_id": 2, "start_mm": [0, 0], "end_mm": [0, 5]},
        ]
        result = checklist(self.snapshot)[1]
        self.assertEqual(result["status"], "needs_review")
        nets = result["evidence"]["by_net"]
        self.assertEqual(nets["SDA"], {"straight_segment_count": 3, "straight_length_sum_mm": 6,
                         "layer_ids": [1, 2],
                         "width_changes": {"checked_junctions": 0, "changed_junctions": 0, "example": None},
                         "shortest_segment": dict(self.snapshot["geometry"]["net_lines"][2], length_mm=1)})
        self.assertEqual(nets["SCL"]["straight_length_sum_mm"], 5)

    def test_width_changes_require_a_two_line_junction_on_one_layer(self):
        def line(start, end, width=None, layer=1):
            data = {"net": "DATA", "layer_id": layer, "start_mm": list(start), "end_mm": list(end)}
            if width is not None:
                data["width_mm"] = width
            return data
        self.snapshot["geometry"]["net_lines"] = [
            line((0, 0), (1, 0), 0.2), line((1, 0), (2, 0), 0.4),  # One change.
            line((2, 0), (3, 0), 0.4),  # Equal known widths.
            line((3, 0), (4, 0), 0.2), line((3, 0), (3, 1), 0.3),  # Branch.
            line((4, 0), (5, 0), 0.4, layer=2),  # Cross-layer endpoint.
            line((5, 0), (6, 0), layer=2),  # Missing width.
        ]
        evidence = checklist(self.snapshot)[1]["evidence"]["by_net"]["DATA"]
        self.assertEqual(evidence["width_changes"], {"checked_junctions": 2, "changed_junctions": 1,
                         "example": {"position_mm": [1, 0], "layer_id": 1, "widths_mm": [0.2, 0.4]}})

    def test_nearest_silk_pair_uses_distinct_text_on_the_same_side(self):
        def mark(text, x, side):
            return {"text": text, "x_mm": x, "y_mm": 0, "side": side}
        top = [mark("J1", 0, "top"), mark("J1", 0.1, "top"), mark("J2", 2.1, "top")]
        bottom = [mark("J3", 0, "bottom"), mark("J4", 0, "bottom")]
        self.snapshot["silkscreen"] = bottom + top
        row = checklist(self.snapshot)[3]
        self.assertEqual(row["status"], "needs_review")
        self.assertEqual(row["evidence"]["nearest_different_text_by_side"], {
            "top": {"anchors": top[1:], "anchor_distance_mm": 2},
            "bottom": {"anchors": bottom, "anchor_distance_mm": 0}
        })
        self.snapshot["silkscreen"] = top[:2] + bottom[:1]
        self.assertEqual(checklist(self.snapshot)[3]["evidence"]["nearest_different_text_by_side"], {})
