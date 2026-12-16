import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'))
from footprint_marks import attach_marks


TRIANGLE = [-50, 15, 'L', -55, 25, -45, 25, -50, 15]
BAR = [[-60, -15, 'L', -60, 25], [-60, 25, 'L', 60, 25], [60, -15, 'L', -60, -15]]


class FootprintTests(unittest.TestCase):
    def read(self, paths, layer=3, pcb='board', offset=0, deleted=False):
        # Local (-40,10) on the back rotated +90 degrees becomes (10,-40) mil.
        part = dict(footprint_uuid='package', x_mm=0, y_mm=0, side='bottom', rotation_deg=90,
                    pads=[dict(pin='1', x_mm=.254, y_mm=-1.016),
                          dict(pin='2', x_mm=.254, y_mm=1.016 + offset)])
        snapshot = dict(components={'U1': part}, native_rules={'pcb_id': pcb})
        rows = []

        def record(kind, key, body):
            header = json.dumps(dict(type=kind, id=key))
            rows.append(header + '||' + (json.dumps(body) if body else '') + '|')

        record('DOCHEAD', '', dict(docType='FOOTPRINT', uuid='package'))
        record('CANVAS', 'CANVAS', dict(originX=0, originY=0))
        record('PAD', 'p1', dict(num='1', centerX=-40, centerY=10))
        record('PAD', 'p2', dict(num='2', centerX=40, centerY=10))
        for i, path in enumerate(paths):
            record('POLY', str(i), dict(layerId=layer, width=5, polyType='NORMAL', path=path))
        if deleted:
            record('POLY', '0', None)
        record('DOCHEAD', '', dict(docType='PCB', uuid='board'))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'pcb').mkdir()
            (folder / 'pcb/board.epcb2').write_text('\n'.join(rows), encoding='utf-8')
            attach_marks(folder, snapshot)
        self.assertNotIn('silk_marks_complete', part)
        return part.get('silk_marks', [])

    def test_triangle_on_back_and_opposite_layer(self):
        mark, = self.read([TRIANGLE])
        self.assertEqual((mark['symbol'], mark['side'], mark['x_mm'], mark['y_mm']),
                         ('triangle', 'bottom', .508, -1.27))
        self.assertEqual(self.read([TRIANGLE], layer=4)[0]['side'], 'top')

    def test_only_complete_single_end_bar(self):
        mark, = self.read(BAR)
        self.assertEqual((mark['symbol'], mark['x_mm'], mark['y_mm']), ('bar', .127, -1.524))
        self.assertFalse(self.read(BAR[1:]))
        self.assertFalse(self.read(BAR + [[60, -15, 'L', 60, 25]]))
        self.assertFalse(self.read([[-60, -15, 'L', -60, 20]] + BAR[1:]))

    def test_only_verified_footprint_geometry(self):
        for kwargs in [dict(pcb='other'), dict(offset=.1), dict(layer=5), dict(deleted=True)]:
            with self.subTest(**kwargs):
                self.assertFalse(self.read([TRIANGLE], **kwargs))
        self.assertFalse(self.read([TRIANGLE[:-2]]))


if __name__ == '__main__':
    unittest.main()
