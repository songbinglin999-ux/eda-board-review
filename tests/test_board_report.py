import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/eda-board-review/scripts'
sys.path.insert(0, str(SCRIPTS))

from board_report import build, render
from kicad_snapshot import read_pins
from review import load
from test_drc_closure import snapshot


class BoardReportTests(unittest.TestCase):
    def test_joint_board_results_dont_locate_remote_pins_on_this_board(self):
        top, back = [load(ROOT / ('evidence/orientation/mounting/' + side + '.json')) for side in ('top', 'back')]
        report = build(top, cable=load(ROOT / 'examples/harness/pair.json'), board_id='A', others={'B': back})
        self.assertEqual(report['status'], 'fail')
        remote = next(x for x in report['checks'] if x['title'] == 'board/B/mounting/J2')
        self.assertIsNone(remote['point'])
        self.assertTrue(any(x['point'] for x in report['checks'] if x['title'].startswith('board/A/')))
        unknown = load(ROOT / 'examples/harness/pair.json')
        unknown['wires']['W1'][1] = None
        missing = build(top, cable=unknown, board_id='A', others={'B': top})
        self.assertEqual(next(x for x in missing['checks'] if x['title'] == 'wire/W1')['status'], 'needs_review')

    def test_mixed_board_html_and_untrusted_strings(self):
        board = snapshot()
        danger = '</script><img src=x onerror="alert(1)">'
        board['components'][danger] = board['components']['J1']
        html = render(board, build(board))
        self.assertNotIn(danger, html)
        model = json.loads(html.split('id="model">')[1].split('</script>')[0])
        self.assertIn(danger, [x['ref'] for x in model['parts']])
        self.assertIn('SMT DFM', model['report']['not_run'])
        self.assertIn('独立重开', model['report']['not_run'])

    def test_drc_location_and_refusal_when_residual_worsens(self):
        rows = load(ROOT / 'evidence/drc-closure/before.json')['groups'][0]['records']
        a = snapshot(*(dict(x, minDistance=.3, clearance=.4) for x in rows))
        b = snapshot(dict(rows[0], minDistance=.1, clearance=.4))
        report = build(b, a)
        self.assertEqual(report['status'], 'fail')
        self.assertEqual(report['checks'][0]['kind'], '恶化')
        location = next(r['point'] for r in report['checks'] if r['kind'] == 'DRC')
        self.assertAlmostEqual(location[0], 19.3, places=4)

    def test_xml_missing_and_conflicting_pins(self):
        def xml(second):
            return ('<export><nets><net name="X"><node ref="J1" pin="1"/></net>' + second + '</nets></export>')
        self.assertEqual(read_pins(xml('')), {'J1': {'1': 'X'}})
        for body in ['<x/>', xml('<net name="Y"><node ref="J1" pin="1"/></net>')]:
            with self.assertRaises(ValueError):
                read_pins(body)

    def test_cli_uses_explicit_constraints_and_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'view'
            cmd = [sys.executable, '-B', SCRIPTS / 'board_report.py', ROOT / 'evidence/pins/faulty/snapshot.json',
                   '--constraints', ROOT / 'examples/pins/constraints.json', '--output-dir', folder]
            result = subprocess.run(cmd, capture_output=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = load(folder / 'report.json')
            self.assertEqual([x['title'] for x in report['checks'] if x['status'] == 'fail'], ['pin/J1/2', 'pin/J1/3'])
            first = next(x for x in report['checks'] if x['title'] == 'pin/J1/2')
            self.assertEqual(first['net'], 'SCL')
            self.assertIn('器件原点', first['note'])
            path = folder / 'index.html'
            self.assertTrue(path.exists())
            path.write_text('prior')
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
            self.assertEqual(path.read_text(), 'prior')
