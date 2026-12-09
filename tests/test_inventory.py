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
        self.assertIsNone(result[2]["evidence"]["native_ratlines"])
        self.assertEqual(result[4]["evidence"]["pins_by_ref"]["J1"], {"1": "SDA"})
        self.assertEqual(result[5]["evidence"]["bottom_parts"], 1)

    def test_shortest_segment_retains_source_coordinates(self):
        self.snapshot["geometry"]["net_lines"] = [
            {"net": "SCL", "layer_id": 2, "start_mm": [2, -7], "end_mm": [2, -5]},
            {"net": "SDA", "layer_id": 1, "start_mm": [5, 5], "end_mm": [5.3, 5.4]},
        ]
        result = checklist(self.snapshot)[1]
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["evidence"]["shortest_segment"],
                         dict(self.snapshot["geometry"]["net_lines"][1], length_mm=0.5))
