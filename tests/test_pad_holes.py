from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/eda-board-review/scripts"))
from inventory import checklist


def screen(pads, vias=(), via_count=None):
    part = dict(x_mm=0, y_mm=0, side="bottom", rotation_deg=90, pins={"7": "GND"}, pads=pads)
    geometry = dict(net_lines=[], pours=[], filled_copper_primitive_count=0, ratlines=0,
                    vias=len(vias) if via_count is None else via_count, via_sizes=list(vias))
    rows = checklist(dict(schema=1, components={"U2": part}, geometry=geometry, silkscreen=[]))
    return rows[5]["evidence"]["pad_holes"]


def via(x):
    return dict(id=str(x), net="GND", x_mm=x, y_mm=0, drill_mm=0.4, diameter_mm=0.9)


LAND = dict(pin="7", x_mm=0, y_mm=0, through_hole=False, shape="rect", size_mm=[2, 4])


class PadHoleTests(unittest.TestCase):
    def test_thermal_holes_on_repeated_pin_and_via_are_distinct(self):
        pads = [LAND] + [dict(pin="7", x_mm=x, y_mm=0, through_hole=True, drill_mm=0.3)
                         for x in (-0.6, 0.6)]
        report = screen(pads, [via(0)])
        self.assertEqual(report["summary"], dict(smd_pads=1, via_drills=1, through_pad_drills=2,
                                                 definite=3, possible=0, unverified=0))
        hits = report["candidates"]
        self.assertTrue(all(h["ref"] == "U2" and h["pin"] == "7" and h["side"] == "bottom"
                            and h["projection"] == "definite" for h in hits))
        self.assertEqual({h["drill"]["pad_index"] for h in hits if h["drill"]["kind"] == "through_pad"},
                         {1, 2})

    def test_drill_radius_not_annulus_and_unknown_pad_rotation(self):
        # The package rotation does not fix this rectangular pad's own rotation.
        report = screen([LAND], [via(1.1), via(1.5), via(2.6)])
        self.assertEqual([(h["drill"]["id"], h["projection"]) for h in report["candidates"]],
                         [("1.1", "definite"), ("1.5", "possible")])

    def test_native_mils_and_missing_through_drill(self):
        pad = dict(pin="7", x_mm=0, y_mm=0, through_hole=False, shape="circle",
                   native_pad=["ELLIPSE", 100, 100])
        report = screen([pad, dict(pad, through_hole=True)], [via(1.4), via(1.6)])
        hit, = report["candidates"]
        self.assertEqual(hit["size_mm"], [2.54, 2.54])
        self.assertEqual(hit["projection"], "definite")
        self.assertEqual(report["unverified"][0]["pad_index"], 1)

    def test_tangent_and_rounded_native_land_are_only_possible(self):
        pad = dict(LAND, shape="circle", size_mm=[0.8, 0.8])
        tangent, = screen([pad], [via(0.6)])["candidates"]
        self.assertEqual(tangent["projection"], "possible")
        native = dict(LAND, size_mm=None, native_pad=["RECT", 100, 200, 0])
        uncertain, = screen([native], [via(1.4699)])["candidates"]
        self.assertEqual(uncertain["projection"], "possible")

    def test_incomplete_geometry_visible_and_no_assumed_hits(self):
        for changes in (dict(size_mm=[True, 2]), dict(x_mm=None), dict(shape=None),
                        dict(size_mm=[0, 4]), dict(through_hole=None),
                        dict(size_mm=None, native_pad=["CUSTOM", 100, 100])):
            report = screen([dict(LAND, **changes)], [via(0)])
            self.assertEqual(report["candidates"], [])
            self.assertEqual(report["summary"]["unverified"], 1)
        report = screen([LAND], [dict(via(0), drill_mm=None)], via_count=2)
        self.assertEqual(len(report["unverified"]), 2)
        self.assertEqual(report["summary"]["via_drills"], 0)
        self.assertTrue(screen(None)["unverified"])
