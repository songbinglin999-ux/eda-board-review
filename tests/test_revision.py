import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'
sys.path.insert(0, str(SCRIPTS))
from revision import InputError, audit, digest
from test_revision_variant import film


def design(version):
    pcb = dict(x_mm=8, y_mm=4, rotation_deg=0, side='top', footprint='header',
               pins={'1': 'SIG', '2': 'RET'}, holes=[],
               pads=[dict(pin=str(i), x_mm=8, y_mm=i, through_hole=False) for i in (1, 2)])
    snapshot = dict(schema=1, capture={'design_sha256': digest(version)}, components={'P6': pcb})
    build = dict(id=version, source='assembly log', design_sha256=digest(version), dnp=[],
                 parts={'P6': dict(mpn='A', design_mpn='B', mount='smd', footprint='header')})
    return snapshot, build


class RevisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.before, old = design('alpha')
        self.after, new = design('beta')
        self.part = self.after['components']['P6']
        files = dict(top='front', bottom='back', assembly='assembly', cpl='cpl', bom='bom')
        (self.base / 'bom').write_text('Designator,Layer,MPN\nP6,top,A\n')
        (self.base / 'assembly').write_text('Designator,Layer\nP6,top\n')
        (self.base / 'front').write_text(film('Top', 'P6', 'P6'))
        (self.base / 'back').write_text(film('Bot'))
        self.cpl()
        lock = dict(id=old['id'], design_sha256=old['design_sha256'], source='shop record',
                    selection_sha256=digest([old['parts'], ['P6']]))
        self.plan = dict(schema=1, before=old, after=new, last_build=lock, files=files, smd_sides=['top'],
                         interfaces={'P6': dict(source='cable drawing', pins={'1': 'SIG', '2': 'RET'})},
                         supply=dict(boards=1, items={'A': dict(stock=1, source='count')}))

    def cpl(self, values='8,4,360'):
        (self.base / 'cpl').write_text('Designator,Layer,Mid X,Mid Y,Rotation\nP6,top,' + values + '\n')

    def report(self):
        return audit(self.before, self.after, self.plan, self.base)

    def issues(self):
        return {i['code'] for i in self.report()['issues']}

    def test_scope_signed_only_for_identical_documents(self):
        first = self.report()
        self.assertEqual(first['status'], 'needs_review')
        self.assertIn('review_bench', self.issues())
        records = dict(assembly='assembly inspection', mechanical='fixture test',
                       bench='functional test', harness={'P6': 'continuity log'})
        self.plan['signoff'] = dict(scope=first['scope'], records=records)
        self.assertFalse(self.report()['hold'])
        self.cpl('8,4,0')
        self.assertIn('stale_signoff', self.issues())
        self.cpl('7,4,90')
        self.assertTrue({'cpl_position', 'cpl_rotation'} <= self.issues())
        self.cpl(',,')
        self.assertIn('cpl_pose', self.issues())

    def test_lock_detects_wrong_revision_and_changed_selection(self):
        self.plan['before']['parts']['P6']['mpn'] = 'B'
        self.assertIn('wrong_baseline', self.issues())
        self.plan['before']['design_sha256'] = digest('unrelated')
        self.assertIn('wrong_snapshot', self.issues())
        self.plan.pop('last_build')
        self.assertIn('baseline_unknown', self.issues())

    def test_unchanged_mpn_does_not_prove_reusable_harness(self):
        self.part.update(pins={'1': 'RET', '2': 'SIG'}, side='bottom', rotation_deg=90)
        result = self.report()
        self.assertEqual(result['summary']['same_mpn_flipped'], 1)
        self.assertEqual(result['changes']['pins']['P6']['1'], ['SIG', 'RET'])
        self.assertTrue({'smd_side', 'wire_mismatch', 'review_pins', 'review_rotation_deg'} <= self.issues())
        self.assertEqual(result['status'], 'fail')
        self.plan['interfaces']['P6']['pins'] = self.part['pins']
        self.assertNotIn('wire_mismatch', self.issues())
        self.assertIn('review_pins', self.issues())

    def test_pin_and_pad_evidence_are_independent(self):
        self.part['pads'][0]['y_mm'], self.part['pads'][1]['y_mm'] = 2, 1
        self.assertIn('review_pad_layout', self.issues())
        self.assertNotIn('pins', self.report()['changes'])
        self.part['pads'].pop()
        self.assertIn('pad_pin_conflict', self.issues())
        del self.part['pins']['2']
        self.assertIn('wire_missing', self.issues())
        self.part['pads'] = 2
        with self.assertRaises(InputError):
            self.report()

    def test_fitted_contract_and_process_are_separate_from_pcb(self):
        self.plan['after']['dnp'] = ['P6']
        self.assertTrue({'interface_missing', 'bom_extra', 'paste_extra'} <= self.issues())
        self.plan['after']['dnp'] = []
        self.plan['after']['parts']['P6']['mount'] = 'tht'
        self.assertTrue({'mount_conflict', 'paste_tht', 'review_mount'} <= self.issues())

    def test_additions_removals_and_missing_selection_history(self):
        self.after['components']['L5'] = self.after['components'].pop('P6')
        parts = self.plan['after']['parts']
        parts['L5'] = parts.pop('P6')
        changes = self.report()['changes']
        self.assertEqual(set(changes['removed']), {'P6'})
        self.assertEqual(set(changes['added']), {'L5'})
        self.after['components']['P6'] = self.after['components'].pop('L5')
        parts['P6'] = parts.pop('L5')
        parts['P6']['mpn'] = 'C'
        del self.plan['before']['parts']['P6']['design_mpn']
        self.assertIn('P6', self.report()['changes']['unclassified'])

    def test_substitution_reversion_and_slot_loss(self):
        self.plan['after']['parts']['P6']['mpn'] = 'B'
        self.before['components']['P6']['holes'] = [dict(plated=True, size_mm=[1, 2])]
        self.assertEqual(self.report()['changes']['restored'], {'P6': ['A', 'B']})
        self.assertIn('review_holes', self.issues())
        self.plan['after']['parts']['P6']['mpn'] = 'C'
        result = self.report()
        self.assertEqual(result['changes']['changed'], {'P6': ['A', 'C']})
        self.assertNotIn('restored', result['changes'])
        self.assertIn('review_material', self.issues())

    def test_flex_contact_and_entry_require_independent_drawing(self):
        rule = self.plan['interfaces']['P6']
        rule.update(old_contact='upper', new_contact='lower', expected_contact='upper',
                    entry_zero_deg=90, expected_entry_deg=180)
        self.assertTrue({'review_contact', 'contact_mismatch', 'entry_mismatch'} <= self.issues())
        self.part['side'] = 'bottom'
        rule['expected_contact'] = None
        self.assertTrue({'entry_unknown', 'contact_unknown'} <= self.issues())

    def test_cli_rejects_overwrite_and_duplicate_json(self):
        paths = [self.base / k for k in ('a', 'b', 'plan')]
        for path, data in zip(paths, (self.before, self.after, self.plan)):
            path.write_text(json.dumps(data))
        cmd = [sys.executable, '-B', SCRIPTS / 'revision.py', *paths, '--output', self.base / 'result']
        def run():
            return subprocess.run(cmd, capture_output=True).returncode
        self.assertEqual(run(), 3)
        self.assertEqual(run(), 2)
        cmd[-1] = self.base / 'second'
        paths[2].write_text('{"schema":1,"schema":1}')
        self.assertEqual(run(), 2)
        self.assertFalse(cmd[-1].exists())
