import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/eda-board-review/scripts'))
sys.path.insert(0, str(ROOT / 'examples/routing-wave'))
import route_repair as rr
from make_case import IDS, PCB, make_case


def capture(binary, index):
    # Synthetic readbacks for testing rejection. Native CLI evidence is kept separately.
    sample = json.loads((ROOT / 'evidence/drc-preflight/pins-correct-snapshot.json').read_text())
    tracks = {}
    for row in (index.parent / PCB).read_text().splitlines():
        header, raw = row.removesuffix('|').split('||', 1)
        head = json.loads(header)
        if head['type'] != 'LINE':
            continue
        key = head['id']
        if not raw:
            tracks.pop(key)
            continue
        b = json.loads(raw)
        tracks[key] = dict(id=key, net=b['netName'], layer_id=b['layerId'], width_mm=round(b['width'] * rr.MIL, 6),
                           start_mm=[round(b['start' + k] * rr.MIL, 6) for k in 'XY'],
                           end_mm=[round(b['end' + k] * rr.MIL, 6) for k in 'XY'])
    blocked = len(tracks) == 8
    violations = json.loads((ROOT / 'evidence/drc-closure/before.json').read_text())['groups'][0]['records']
    pads = [dict(net='SDA', kind='pad', layer_id=None, position_mm=[x, -20.54]) for x in (10, 30)]
    sample['geometry'].update(line_primitive_count=len(tracks), net_lines=list(tracks.values()),
                              pcb_violations=violations if blocked else [], route_junction_exclusions=pads)
    sample['drc'].update(pcb_count=3 if blocked else 0, run=dict(sch_strict_pass=True, pcb_failed_items=0,
                                                              pcb_state='failed' if blocked else 'passed'))
    sample['capture'] = dict(id=uuid.uuid4().hex, design_sha256=rr.design_digest(index.parent))
    return sample


class RouteRepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.source = self.folder / 'source'
        self.output = self.folder / 'run'
        make_case('blocked-straight', self.source)
        self.index = rr.project_file(self.source)
        self.original = rr.design_digest(self.source)

    def test_roundtrip_preserves_original_and_produces_45_degree_segments(self):
        with patch.object(rr, 'extract', capture), patch.object(rr, 'format_issues', return_value={}):
            r = rr.repair(None, self.index, self.output, 'SDA')
        self.assertEqual(r['status'], 'pass')
        self.assertEqual(rr.design_digest(self.source), self.original)
        self.assertTrue((self.output / 'project' / PCB).read_bytes().startswith((self.source / PCB).read_bytes()))
        points = r['repair']['points_mm']
        self.assertEqual(len(points), 6)
        for (x, y), (u, v) in zip(points, points[1:]):
            self.assertGreaterEqual(math.hypot(x - u, y - v), rr.MIN_SEGMENT)
            if y != v:
                self.assertAlmostEqual(abs(x - u), abs(y - v))

    def test_unrelated_files_excluded_before_native_extraction_and_delivery(self):
        (self.source / 'private-notes.txt').write_text('local')
        (self.source / 'irrelevant').mkdir()
        (self.source / 'irrelevant/private.csv').write_text('local')

        def inspect(binary, index):
            self.assertFalse((index.parent / 'private-notes.txt').exists())
            self.assertFalse((index.parent / 'irrelevant').exists())
            return capture(binary, index)

        with patch.object(rr, 'extract', inspect), patch.object(rr, 'format_issues', return_value={}):
            rr.repair(None, self.index, self.output, 'SDA')
        inspect(None, rr.project_file(self.output / 'project'))
        self.assertEqual((self.source / 'private-notes.txt').read_text(), 'local')
        (self.source / 'irrelevant/extra.esch2').write_text('unrelated')
        with self.assertRaisesRegex(ValueError, '多份设计'):
            rr.repair(None, self.index, self.folder / 'second', 'SDA')

    def test_vertical_reverse_and_no_room(self):
        obstacle = [dict(start_mm=(1.9, 7), end_mm=(1.9, 4), width_mm=0.3)]
        points = rr.bypass((2, 10), (2, 0), obstacle, 0.3, 0.15)
        self.assertGreater(points[2][0], 2)
        self.assertGreater(points[2][1], points[3][1])
        with self.assertRaises(ValueError):
            rr.bypass((2, 7), (2, 0), obstacle, 0.3, 0.15)

    def test_straighten_needs_separate_request(self):
        source = self.folder / 'wave'
        make_case('repeated', source)
        with patch.object(rr, 'extract', capture), patch.object(rr, 'format_issues', return_value={}):
            with self.assertRaises(ValueError):
                rr.repair(None, rr.project_file(source), self.output, 'SDA')
            r = rr.repair(None, rr.project_file(source), self.output, 'SDA', straighten=True)
        self.assertEqual(r['repair']['before_segments'], 13)
        self.assertEqual(r['repair']['after_segments'], 1)
        self.assertTrue(r['repair']['accepted'])

    def test_unrelated_edit_reopen_failure_and_changed_rules_discard_candidate(self):
        for i, fault in enumerate(('other', 'unknown', 'rules', 'new')):
            output = self.folder / str(i)
            runs = []

            def changed(binary, index):
                s = capture(binary, index)
                runs.append(s)
                if len(runs) == 3:
                    if fault == 'other':
                        s['geometry']['net_lines'][0]['width_mm'] *= 2
                    elif fault == 'unknown':
                        s['geometry']['ratlines'] = None
                    elif fault == 'rules':
                        s['native_rules']['name'] = 'new'
                    else:
                        s['geometry']['pcb_violations'] = runs[0]['geometry']['pcb_violations'][:1]
                        s['drc']['pcb_count'] = 1
                        s['drc']['run']['pcb_state'] = 'failed'
                return s

            with self.subTest(fault=fault), patch.object(rr, 'extract', changed), \
                    patch.object(rr, 'format_issues', return_value={}):
                if fault == 'other':
                    with self.assertRaises(ValueError):
                        rr.repair(None, self.index, output, 'SDA')
                else:
                    result = rr.repair(None, self.index, output, 'SDA')
                    self.assertFalse(result['repair']['accepted'])
                self.assertFalse((output / 'project').exists())
                self.assertFalse(list(self.folder.glob('trial-*')))
                self.assertEqual(rr.design_digest(self.source), self.original)

    def test_locked_source_and_invalid_destination(self):
        for path in (self.folder, self.source / 'new'):
            with self.assertRaises(ValueError):
                rr.repair(None, self.index, path, 'SDA')
        lines = (self.source / PCB).read_text().splitlines(keepends=True)
        (self.source / PCB).write_text(''.join(
            line.replace('"locked":false', '"locked":true') if IDS['SDA'] in line else line for line in lines))
        with patch.object(rr, 'extract', capture), patch.object(rr, 'format_issues', return_value={}), \
                self.assertRaisesRegex(ValueError, '锁定'):
            rr.repair(None, self.index, self.output, 'SDA')
        self.assertFalse((self.output / 'project').exists())

    def test_unknown_contact_and_foreign_violation_block_batch(self):
        s = capture(None, self.index)
        s['geometry']['route_junction_exclusions'].append(dict(kind='via', net='SDA'))
        with self.assertRaises(ValueError):
            rr.plan(s, 'SDA', False)
        s = capture(None, self.index)
        s['geometry']['route_junction_exclusions'][0]['layer_id'] = 2
        with self.assertRaises(ValueError):
            rr.plan(s, 'SDA', False)
        s = capture(None, self.index)
        s['geometry']['pcb_violations'][0]['obj1'] = 'not-the-selected-track'
        with self.assertRaises(ValueError):
            rr.plan(s, 'SDA', False)


class LayoutPlanTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {
            'components': {'C1': {'x_mm': 1, 'y_mm': 2, 'side': 'top', 'pads': [{'x_mm': 0.6, 'y_mm': 2}]}},
            'silkscreen': [{'text': 'C1', 'x_mm': 1, 'y_mm': 2, 'side': 'top'}]}
        self.spec = dict(move='silk/0/C1', unlocked=True, window_mm=[0, 0, 10, 5], target_mm=[4, 2],
                         envelopes_mm={'part/C1': [0.5, 1.5, 1.5, 2.5], 'silk/0/C1': [0.5, 1.5, 1.5, 2.5]},
                         keepouts_mm=[[3, 0, 6, 5]], clearance_mm=0.25, step_mm=0.25)

    def test_silk_and_component_proposals_avoid_blocked_target(self):
        from layout_plan import optimize
        for key in self.spec['envelopes_mm']:
            report = optimize(self.snapshot, dict(self.spec, move=key))
            self.assertEqual(len(report['prior_conflicts']), 1)
            self.assertEqual(report['proposal_mm'], [2.25, 2.0])
            self.assertEqual(report['status'], 'needs_review')
        self.assertEqual(self.snapshot['components']['C1']['x_mm'], 1)

    def test_no_legal_candidate_or_incomplete_data(self):
        from layout_plan import optimize
        self.spec['keepouts_mm'] = [[0, 0, 10, 5]]
        self.assertIsNone(optimize(self.snapshot, self.spec)['proposal_mm'])
        for changed in (dict(unlocked=False), dict(envelopes_mm={}), dict(step_mm=0), dict(clearance_mm=-1)):
            with self.assertRaises(ValueError):
                optimize(self.snapshot, dict(self.spec, **changed))
