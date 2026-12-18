from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'))
from footprint_marks import candidates


def read_drill(side='top', native=None, **changes):
    pad = dict(num='1', centerX=0, centerY=100, padOffsetX=0, padOffsetY=0, layerId=12,
               plated=True, hole=dict(holeType='ROUND', width=30, height=30))
    pad.update(changes)
    block = {'CANVAS': ('CANVAS', dict(originX=0, originY=0)), 'p': ('PAD', pad)}
    actual = dict(pin='1', x_mm=0, y_mm=2.54 if side == 'top' else -2.54,
                  through_hole=True, native_hole=['ROUND', 30])
    actual.update(native or {})
    candidates(dict(side=side, x_mm=0, y_mm=0, rotation_deg=0, pads=[actual]), block)
    return actual.get('drill_mm')


class NativeDrillTests(unittest.TestCase):
    def test_centered_plated_hole_on_either_side(self):
        for side in ('top', 'bottom'):
            self.assertEqual(read_drill(side), 0.762)

    def test_native_round_alone_is_insufficient(self):
        # 4.1.126 reports ROUND and only the short axis even for a slot.
        for changes in (dict(hole=dict(holeType='ROUND', width=50, height=30)),
                        dict(hole=None), dict(padOffsetX=1), dict(padOffsetY=-1), dict(plated=False),
                        dict(native=dict(native_hole=None)), dict(native=dict(native_hole=['ROUND', 31])),
                        dict(native=dict(y_mm=0)), dict(native=dict(through_hole=None))):
            with self.subTest(changes=changes):
                self.assertIsNone(read_drill(**changes))
