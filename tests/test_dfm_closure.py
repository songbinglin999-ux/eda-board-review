"""Offline, synthetic JLC table fixtures. No manufacturing data or network required."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'
sys.path.insert(0, str(SCRIPTS))
from dfm_closure import PCB, SMT, HOLE, closure
from review import InputError


def capture(folder, **changes):
    folder.mkdir(exist_ok=True)
    for source in ('web', 'pdf'):
        for domain, rules in (('pcb', PCB + ([HOLE] if source == 'pdf' else [])), ('smt', SMT)):
            lines = []
            for rule in rules:
                counts = changes.get(rule, '0,0,2' if rule in ('线宽', '元件距元件') else '0,0,0')
                lines.append(f'{rule} {counts}')
            (folder / f'{source}-{domain}.txt').write_text('\n'.join(lines), encoding='utf-8')


class DfmTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.current = self.root / '本轮'
        self.old = self.root / '修前'
        capture(self.current)
        content = {'gerber': 'CAM sample', 'pdf': 'report sample',
                   'bom': 'Designator,Quantity\n"R1,R2",2\n',
                   'cpl': '\ufeffDesignator,Layer\nR1,Top\nR2,Bottom\n'}
        self.files = {key: self.root / key for key in content}
        for key, data in content.items():
            self.files[key].write_text(data, encoding='utf-8')
        self.run_data = dict(schema=1, completed=True, task='demo-2', board='教学板全贴', matched_smt=2,
                             process='沉金', pdf_process='沉金',
                             sha256={k: sha256(f.read_bytes()).hexdigest() for k, f in self.files.items()})
        self.meta(self.current)

    def meta(self, folder, **changes):
        data = dict(self.run_data, **changes)
        data['table_sha256'] = {f.stem: sha256(f.read_bytes()).hexdigest() for f in folder.glob('*.txt')}
        (folder / 'run.json').write_text(json.dumps(data), encoding='utf-8')

    def cli(self, expected):
        out = self.root / '报告.json'
        args = [sys.executable, '-B', SCRIPTS / 'dfm_closure.py', self.current, '--output', out]
        for key, path in self.files.items():
            args.extend(['--' + key, path])
        result = subprocess.run(args, capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return json.loads(out.read_text(encoding='utf-8'))

    def test_clean_tables_and_no_overwrite(self):
        r = self.cli(0)
        self.assertEqual(r['status'], 'pass')
        self.assertTrue(r['assembly']['verified'])
        capture(self.current, PIN脚内边界='5,0,0')
        self.assertEqual(self.cli(2), r)

    def test_smt_red_and_yellow_survive_zero_drc_and_full_match(self):
        capture(self.current, PIN脚内边界='16,0,0', PIN脚左边界='24,0,0', PIN脚右边界='21,0,0',
                元件焊脚到孔的距离='4,0,0', 焊脚和焊盘相交区域='0,8,0',
                元件距板边的距离='0,1,1', 元件与板框相交='0,1,0')
        self.meta(self.current)
        native = dict(schema=1, status='pass', counts=dict(schematic=0, pcb=0, ratlines=0), native_zero=True)
        drc = self.root / 'drc.json'
        drc.write_text(json.dumps(dict(native, reopened=native)))
        r = closure(self.current, self.files, drc=drc)
        self.assertEqual(r['status'], 'fail')
        self.assertEqual(r['domains']['pcb']['status'], 'pass')
        self.assertEqual(r['domains']['smt']['web']['counts'], [65, 10, 3])
        self.assertEqual(len(r['domains']['smt']['open_rules']), 7)

    def test_warning_only_in_pdf_is_not_waived(self):
        capture(self.current, 孔落在焊盘上='0,12,0')
        self.meta(self.current)
        r = self.cli(1)
        pcb = r['domains']['pcb']
        self.assertEqual(pcb['differences'][HOLE], {'web': None, 'pdf': [0, 12, 0]})
        self.assertEqual(pcb['status'], 'fail')

    def test_web_whitespace_and_missing_pdf_do_not_hide_real_hits(self):
        (self.current / 'web-smt.txt').write_text('统计\nPIN脚外边界\n3\n,\xa0\n0\n,\n0\n详情', encoding='utf-8')
        (self.current / 'pdf-smt.txt').unlink()
        r = closure(self.current, self.files)
        self.assertEqual(r['status'], 'fail')
        self.assertEqual(r['domains']['smt']['web']['counts'], [3, 0, 0])
        self.assertIsNone(r['domains']['smt']['pdf']['counts'])

    def test_placeholder_truncated_unknown_and_malformed_tables(self):
        path = self.current / 'web-smt.txt'
        rows = path.read_text(encoding='utf-8')
        for data in ('', rows.replace('0,0,2', '0,0,0'), rows.rsplit('\n', 1)[0],
                     rows + '\n新项目 0,0,1', rows + '\n分析中', rows.replace('0,0,2', '-1,0,2'),
                     rows.replace('0,0,2', '0,0,1')):
            path.write_text(data, encoding='utf-8')
            self.meta(self.current)
            self.assertEqual(closure(self.current, self.files)['status'], 'needs_review')
        path.write_text(rows + '\nPIN脚外边界 0,0,0', encoding='utf-8')
        with self.assertRaises(InputError):
            closure(self.current, self.files)

    def test_both_tables_still_loading(self):
        capture(self.current, 元件距元件='0,0,0')
        self.meta(self.current)
        r = self.cli(3)
        self.assertEqual(r['domains']['smt']['differences'], {})
        self.assertEqual(r['domains']['smt']['status'], 'needs_review')

    def test_replacing_both_transcripts_with_clean_rows_is_detected(self):
        capture(self.current, PIN脚右边界='1,0,0')
        self.meta(self.current)
        capture(self.current)
        r = self.cli(3)
        for src in ('web', 'pdf'):
            self.assertIn('摘要', r['domains']['smt'][src]['issues'][0])

    def test_missing_metadata_process_drift_and_stale_files(self):
        for key, value in [('completed', 1), ('task', ''), ('pdf_process', '有铅喷锡'),
                           ('matched_smt', 1), ('sha256', {})]:
            self.meta(self.current, **{key: value})
            self.assertEqual(closure(self.current, self.files)['status'], 'needs_review')
        self.meta(self.current)
        self.assertEqual(closure(self.current, {})['status'], 'needs_review')
        self.files['gerber'].write_text('changed')
        self.assertEqual(self.cli(3)['status'], 'needs_review')

    def test_stalled_alert_with_silk_only_change(self):
        first = self.root / 'before.zip'
        for folder, archive, task in ((self.old, first, 'demo-1'), (self.current, self.files['gerber'], 'demo-2')):
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('front.gto', task)
                z.writestr('front.gtl', 'same copper')
                z.writestr('holes.drl', 'same holes')
            capture(folder, PIN脚左边界='1,0,0')
            self.meta(folder, task=task, sha256=dict(self.run_data['sha256'],
                                                    gerber=sha256(archive.read_bytes()).hexdigest()))
        r = closure(self.current, self.files, self.old, baseline_gerber=first)
        self.assertEqual(r['status'], 'fail')
        self.assertEqual(r['gerber_delta']['changed'], ['front.gto'])
        self.assertEqual(r['gerber_delta']['identical'], ['front.gtl', 'holes.drl'])
        self.assertEqual(r['domains']['smt']['pdf']['delta']['PIN脚左边界']['state'], 'unchanged')

    def test_wrong_baseline_gerber_cannot_be_used(self):
        capture(self.old)
        self.meta(self.old, task='demo-1')
        r = closure(self.current, self.files, self.old, baseline_gerber=self.files['pdf'])
        self.assertEqual(r['status'], 'needs_review')
        self.assertNotIn('gerber_delta', r)
        with self.assertRaises(InputError):
            closure(self.current, self.files, baseline_gerber=self.files['gerber'])

    def test_mismatched_and_duplicate_designators(self):
        self.files['cpl'].write_text('Designator,Layer\nR1,Top\nR3,Bottom')
        r = closure(self.current, self.files)
        self.assertEqual(r['assembly']['bom_only'], ['R2'])
        self.assertEqual(r['assembly']['cpl_only'], ['R3'])
        self.assertFalse(r['assembly']['verified'])
        self.files['bom'].write_text('Designator,Quantity\nR1,1\nR1,1')
        with self.assertRaises(InputError):
            closure(self.current, self.files)

    def test_delta_tracks_rule_counts_not_pin_identity(self):
        capture(self.old, PIN脚无焊盘='3,0,0', PIN脚内边界='4,0,0', 焊脚和焊盘相交区域='2,0,0')
        self.meta(self.old, task='demo-1')
        capture(self.current, PIN脚内边界='4,0,0', 焊脚和焊盘相交区域='0,2,0', 元件遮挡丝印='0,1,0')
        self.meta(self.current)
        r = closure(self.current, self.files, self.old)
        self.assertEqual(r['status'], 'fail')
        delta = r['domains']['smt']['web']['delta']
        self.assertEqual({k: v['state'] for k, v in delta.items()}, {
            'PIN脚无焊盘': 'now_zero', 'PIN脚内边界': 'unchanged', '焊脚和焊盘相交区域': 'changed', '元件遮挡丝印': 'new'})
        capture(self.current)
        for key, value in [('board', '另一板'), ('task', 'demo-1'), ('matched_smt', 3), ('completed', False)]:
            self.meta(self.current, **{key: value})
            r = closure(self.current, self.files, self.old)
            self.assertEqual(r['status'], 'needs_review')
            self.assertNotIn('delta', r['domains']['smt']['web'])

    def test_drc_state_and_reopen_propagate(self):
        drc = self.root / 'native.json'
        zero = dict(schema=1, status='pass', native_zero=True, counts=dict(pcb=0, schematic=0, ratlines=0))
        for reopened, expected in [({}, 'needs_review'), (dict(zero, status='needs_review'), 'needs_review'),
                                   (dict(zero, counts=dict(zero['counts'], ratlines=1)), 'fail'), (zero, 'pass')]:
            drc.write_text(json.dumps(dict(zero, reopened=reopened)))
            self.assertEqual(closure(self.current, self.files, drc=drc)['status'], expected)

    def test_smt_improves_but_pcb_regresses_despite_lower_total(self):
        capture(self.old, PIN脚内边界='3,0,0', 阻焊桥='0,4,0', 焊盘负开窗='0,1,0')
        self.meta(self.old, task='demo-1')
        capture(self.current, 焊盘负开窗='0,3,0')
        self.meta(self.current)
        r = closure(self.current, self.files, self.old)
        self.assertEqual(r['status'], 'fail')
        self.assertEqual(r['domains']['smt']['status'], 'pass')
        for src in ('web', 'pdf'):
            delta = r['joint_delta'][src]
            self.assertTrue(delta['opposite_changes'])
            self.assertEqual(delta['increased'], [dict(domain='pcb', rule='焊盘负开窗', level='warning', change=2)])
        (self.current / 'web-smt.txt').unlink()
        r = closure(self.current, self.files, self.old)
        self.assertEqual(r['joint_delta']['web']['missing'], ['smt'])
        self.assertFalse(r['joint_delta']['web']['opposite_changes'])
        self.assertTrue(r['joint_delta']['pdf']['opposite_changes'])

    def test_all_green_tables_do_not_clear_thermal_or_solderability_checks(self):
        land, thermal = self.root / 'land.json', self.root / 'thermal.json'
        report = dict(schema=1, board=self.run_data['board'], status='pass', checks=[dict(status='pass')])
        land.write_text(json.dumps(report))
        thermal.write_text(json.dumps(dict(schema=1, status='needs_review', checks={'U2.7': dict(status='needs_review')})))
        r = closure(self.current, self.files, land_report=land, thermal_report=thermal)
        self.assertEqual(r['land']['status'], 'pass')
        self.assertEqual(r['status'], 'needs_review')
        land.write_text(json.dumps(dict(report, board='另一变体')))
        self.assertEqual(closure(self.current, self.files, land_report=land)['status'], 'needs_review')
        land.write_text(json.dumps(dict(report, checks=[dict(status='fail')])))
        self.assertEqual(closure(self.current, self.files, land_report=land, thermal_report=thermal)['status'], 'fail')
        with self.assertRaises(InputError):
            closure(self.current, self.files, land_report=thermal)
