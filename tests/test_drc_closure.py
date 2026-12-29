import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/eda-board-review/scripts'
sys.path.insert(0, str(SCRIPTS))
from drc_closure import closure
from extract import design_digest
from review import InputError


CLEAN = json.loads((ROOT / 'evidence/drc-preflight/pins-correct-snapshot.json').read_text())
TRACK = json.loads((ROOT / 'evidence/drc-preflight/native-drc.json').read_text())['faulty']['drc']['violations'][0]


def snapshot(*rows):
    board = copy.deepcopy(CLEAN)
    board['geometry']['pcb_violations'] = list(rows)
    board['drc']['pcb_count'] = len(rows)
    board['drc']['run'] = dict(pcb_state='failed' if rows else 'passed', pcb_failed_items=0, sch_strict_pass=True)
    return board


class ClosureTests(unittest.TestCase):
    def test_residual_spacing_gets_worse_even_when_total_drops(self):
        rows = json.loads((ROOT / 'evidence/drc-closure/before.json').read_text())['groups'][0]['records']
        old = snapshot(*(dict(row, minDistance=.30, clearance=.40) for row in rows))
        first = rows[0]
        new = snapshot(dict(first, minDistance=.10, clearance=.40, obj1=first['obj2'], obj2=first['obj1']))
        result = closure(new, old)
        self.assertEqual(result['status'], 'fail')
        delta = result['delta']['pcb']
        self.assertEqual(sum(item['count'] for item in delta['disappeared']), 2)
        self.assertEqual(delta['new'], [])
        self.assertAlmostEqual(delta['worsened'][0]['after_deficit'], .30)
        self.assertTrue(result['issues'])

    def test_repeated_spacing_pairs_compare_worst_first_and_disclose_unknowns(self):
        def row(distance):
            return dict(TRACK, errorType='Safe Spacing', obj2='b', minDistance=distance, clearance=.4)
        old = snapshot(row(.25), row(.10))
        for distances in ((.1, .25), (.25, .1), (.2,)):
            change = closure(snapshot(*map(row, distances)), old)['delta']['pcb']
            self.assertFalse(change['worsened'] or change['unverified_spacing'])
        worse = closure(snapshot(row(.05)), old)['delta']['pcb']
        self.assertEqual(worse['worsened'][0]['before_distance'], .10)
        for unknown in [row(None), row(True), dict(row(.2), clearance=.2)]:
            self.assertTrue(closure(snapshot(unknown), old)['delta']['pcb']['unverified_spacing'])
        self.assertFalse(closure(snapshot(), old)['delta']['pcb']['worsened'])

    def test_native_batch_and_multiset(self):
        old = snapshot(*(dict(TRACK, errorType='Safe Spacing', obj2=q) for q in ['a', 'a', 'b']))
        new = snapshot(*(dict(TRACK, errorType='Safe Spacing', obj1=q, obj2=TRACK['obj1'],
                              globalIndex='err9') for q in ['c', 'a']))
        r = closure(new, old)
        self.assertEqual(r['status'], 'fail')
        shared, = r['groups'][0]['shared_objects']
        self.assertEqual(shared, {'object': TRACK['obj1'], 'count': 2, 'net': 'SDA'})
        diff = r['delta']['pcb']
        self.assertEqual([sum(e['count'] for e in diff[k]) for k in ('disappeared', 'remaining', 'new')], [2, 1, 1])
        repaired = closure(snapshot(), old)
        self.assertEqual(repaired['status'], 'pass')
        self.assertEqual(sum(e['count'] for e in repaired['delta']['pcb']['disappeared']), 3)

    def test_return_of_flywire_or_empty_details_blocks_closure(self):
        for value, status in [(1, 'fail'), (False, 'needs_review'), (None, 'needs_review')]:
            s = snapshot()
            s['geometry']['ratlines'] = value
            self.assertEqual(closure(s)['status'], status)
        for field in ('pcb_violations', 'schematic_violations'):
            s = snapshot()
            del s['geometry'][field]
            self.assertEqual(closure(s)['status'], 'needs_review')
        s = snapshot(TRACK)
        s['drc']['pcb_count'] = 0
        self.assertEqual(closure(s)['status'], 'fail')
        r = closure(snapshot(), s)
        self.assertFalse(r['delta']['pcb']['comparable'])
        self.assertEqual(r['status'], 'needs_review')

    def test_zero_with_different_board_or_rules_needs_review(self):
        for field in ('pcb_id', 'config', 'net_rules'):
            s = snapshot()
            if field == 'config':
                s['native_rules']['config']['Physics'] = {}
            else:
                s['native_rules'][field] = 'different' if field == 'pcb_id' else []
            report = closure(s, snapshot(TRACK))
            self.assertTrue(report['native_zero'])
            self.assertEqual(report['status'], 'needs_review')
            self.assertIn(field, report['rule_context']['changed_fields'])
            self.assertNotIn('disappeared', report['delta']['pcb'])
        s['native_rules'] = []
        with self.assertRaises(InputError):
            closure(s, snapshot())

    def test_unlocatable_record_cannot_hide_under_a_new_or_fixed_id(self):
        s = snapshot(dict(TRACK, obj1=None))
        diff = closure(s, snapshot(TRACK))['delta']['pcb']
        self.assertFalse(diff['comparable'])
        self.assertEqual(diff['unmatched_after'], 1)
        self.assertNotIn('disappeared', diff)
        fixed = closure(snapshot(), s)
        self.assertEqual(fixed['status'], 'pass')
        self.assertEqual(fixed['delta']['pcb']['unmatched_groups_before'][0]['count'], 1)
        self.assertNotIn('disappeared', fixed['delta']['pcb'])

    def test_schematic_flat_details_match_sheet_and_primitive(self):
        s = snapshot()
        s['drc']['sch_count'] = 1
        s['drc']['run']['sch_strict_pass'] = False
        s['geometry']['schematic_violations'] = [{'rule': 'CHECKFLOATPIN', 'type': 'warn',
                'primitives': [{'primitiveId': 'a', 'sheet': 'sheet-1'}]}]
        self.assertEqual(closure(s)['status'], 'fail')
        repaired = closure(snapshot(), s)
        self.assertEqual(repaired['delta']['schematic']['disappeared'][0]['count'], 1)
        s['geometry']['schematic_violations'] = [{'children': [{'rule': 'CHECKFLOATPIN'}]}]
        self.assertEqual(closure(snapshot(), s)['status'], 'needs_review')

    def test_native_run_markers_and_unreadable_rule_context(self):
        s = snapshot()
        run = dict(pcb_state='passed', pcb_failed_items=0, sch_strict_pass=True)
        s['drc']['run'] = run
        self.assertEqual(closure(s)['status'], 'pass')
        for field, value in [('pcb_state', 'aborted'), ('pcb_failed_items', 1), ('sch_strict_pass', False)]:
            s['drc']['run'] = dict(run, **{field: value})
            self.assertEqual(closure(s)['status'], 'needs_review')
        del s['drc']['run']
        self.assertEqual(closure(s)['status'], 'needs_review')
        paired = closure(snapshot(), s)
        self.assertFalse(paired['delta']['pcb']['comparable'])
        self.assertEqual(paired['status'], 'needs_review')
        self.assertTrue(paired['baseline_issues'])
        s['drc']['run'] = run
        del s['native_rules']
        self.assertEqual(closure(s)['status'], 'pass')
        self.assertEqual(closure(s, CLEAN)['status'], 'needs_review')

    def test_incomplete_baseline_cannot_prove_repair(self):
        for field in ('run', 'ratlines'):
            before = snapshot(TRACK)
            del before['drc' if field == 'run' else 'geometry'][field]
            result = closure(snapshot(), before)
            self.assertEqual(result['status'], 'needs_review')
            self.assertTrue(result['native_zero'])
            if field == 'run':
                self.assertNotIn('disappeared', result['delta']['pcb'])

    def test_zero_drc_with_changed_pin_nets_requires_confirmation(self):
        current = snapshot()
        for pins in (current['schematic_pins']['J1'], current['components']['J1']['pins']):
            pins['2'], pins['3'] = pins['3'], pins['2']
        report = closure(current, snapshot(TRACK))
        self.assertTrue(report['native_zero'])
        self.assertEqual(report['status'], 'needs_review')
        self.assertEqual(report['pin_changes'], {'schematic': ['J1'], 'pcb': ['J1']})

    def test_reopened_needs_independent_capture_of_same_saved_design(self):
        before, fixed, again = snapshot(TRACK), snapshot(), snapshot()
        for i, board in enumerate((fixed, again)):
            board['capture'] = {'id': str(i) * 32, 'design_sha256': 'a' * 64}
        self.assertEqual(closure(fixed, before, again)['status'], 'pass')
        for bad in (fixed, snapshot(), dict(again, capture=dict(again['capture'], design_sha256='b' * 64))):
            report = closure(fixed, before, bad)
            self.assertEqual(report['status'], 'needs_review')
            self.assertTrue(report['reopened']['issues'])
        again['geometry']['ratlines'] = 1
        self.assertEqual(closure(fixed, before, again)['status'], 'fail')
        again['geometry']['ratlines'] = 0
        again['native_rules']['name'] = 'relaxed'
        self.assertEqual(closure(fixed, before, again)['status'], 'needs_review')

    def test_design_digest_tracks_saved_design_across_copies(self):
        with tempfile.TemporaryDirectory() as directory:
            a, b = [Path(directory) / n for n in ('first', 'second')]
            for folder in (a, b):
                folder.mkdir()
                for name in ('Board.eprj3', 'Sheet.esch2', 'Board.epcb2', 'rules.ecfg'):
                    (folder / name).write_text(name)
            self.assertEqual(design_digest(a), design_digest(b))
            (b / 'Board.epcb2').write_text('changed traces')
            self.assertNotEqual(design_digest(a), design_digest(b))
            (b / 'Sheet.esch2').unlink()
            self.assertIsNone(design_digest(b))

    def test_cli_refuses_input_alias_and_preserves_report_on_bad_input(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'board.json'
            source.write_text(json.dumps(snapshot()))
            alias = Path(folder) / 'alias.json'
            alias.symlink_to(source)
            cli = [sys.executable, str(SCRIPTS / 'drc_closure.py'), str(source), '--output']
            result = subprocess.run(cli + [str(alias)], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(source.read_text()), snapshot())
            dest = Path(folder) / 'report.json'
            self.assertEqual(subprocess.run(cli + [str(dest)], capture_output=True).returncode, 0)
            previous = dest.read_bytes()
            empty = Path(folder) / 'empty.json'
            empty.write_text('null')
            for flag in ('--baseline', '--reopened'):
                bad = subprocess.run(cli + [str(dest), flag, str(empty)], capture_output=True)
                self.assertEqual(bad.returncode, 2)
                self.assertEqual(dest.read_bytes(), previous)
            source.write_text('not JSON')
            self.assertEqual(subprocess.run(cli + [str(dest)], capture_output=True).returncode, 2)
            self.assertEqual(dest.read_bytes(), previous)
