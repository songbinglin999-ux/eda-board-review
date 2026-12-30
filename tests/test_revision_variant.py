import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'))
from revision_variant import InputError, audit_variant
from stencil import Unsupported, paste_flashes


def film(side, *refs, project='Sample,board,B'):
    header = [f'%TF.FileFunction,Paste,{side}*%', '%TF.FilePolarity,Positive*%',
              '%FSLAX46Y46*%', '%MOMM*%', '%LPD*%', '%ADD10R,1X1*%', 'D10*']
    if project:
        header.insert(0, f'%TF.ProjectId,{project}*%')
    for i, ref in enumerate(refs):
        header.extend([f'%TO.C,{ref}*%', f'X{i}Y100D03*', '%TD*%'])
    return '\n'.join(header + ['M02*'])


class VariantTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = {k: Path(tmp.name) / k for k in ('bom', 'assembly', 'cpl', 'top', 'bottom')}
        self.parts = dict(C4=dict(mpn='A', mount='smd', side='top'),
                          C5=dict(mpn='A', mount='smd', side='top'),
                          D7=dict(mpn='B', mount='smd', side='bottom'),
                          P8=dict(mpn='C', mount='tht', side='bottom'))
        self.fitted = {'C4', 'C5', 'P8'}
        self.paths['bom'].write_text('Designator,Layer,MPN\n"C4,C5",Top,A\nP8,Bottom,C\n')
        self.paths['cpl'].write_text('Designator,Layer\nC4,top\nC5,top\n')
        self.paths['assembly'].write_text('Designator,Layer\nC4,top\nC5,top\nP8,bottom\n')
        self.paths['top'].write_text(film('Top', 'C4', 'C4', 'C5'))
        self.paths['bottom'].write_text(film('Bot'))

    def check_status(self, status):
        report = audit_variant(self.parts, self.fitted, self.paths)
        self.assertEqual(report['status'], status, report)
        return {i['code']: i['refs'] for i in report['issues']}

    def test_no_cpl_for_tht_and_controlled_empty_side(self):
        self.check_status('pass')
        self.paths['bottom'].write_text(film('Bot', project=None))
        self.assertIn('paste_control', self.check_status('needs_review'))
        self.paths['bottom'].write_text(film('Bot', project='Sample,board,F'))
        self.assertIn('paste_pair', self.check_status('needs_review'))
        self.paths['bottom'].write_text('M02*')
        self.assertIn('bottom_unsupported', self.check_status('needs_review'))

    def test_wrong_variant_still_present(self):
        for kind in ('bom', 'assembly', 'cpl'):
            with self.paths[kind].open('a') as stream:
                stream.write('D7,bottom,B\n' if kind == 'bom' else 'D7,bottom\n')
        self.paths['bottom'].write_text(film('Bot', 'D7', 'D7'))
        issues = self.check_status('fail')
        for kind in ('bom', 'assembly', 'cpl', 'paste'):
            self.assertEqual(issues[kind + '_extra'], ['D7'])

    def test_side_mpn_and_missing_entries(self):
        self.paths['bom'].write_text('Designator,Layer,MPN\nC4,Top,Q\nC5,Top,A\nP8,Bottom,C\n')
        self.paths['cpl'].write_text('Designator,Layer\nC4,bottom\n')
        self.paths['top'].write_text(film('Top', 'C5'))
        self.paths['bottom'].write_text(film('Bot', 'C4'))
        self.assertEqual(self.check_status('fail'), dict(bom_mpn=['C4'], cpl_missing=['C5'],
                         cpl_side=['C4'], paste_missing=['C4'], paste_side=['C4']))

    def test_missing_file_blank_mpn_unknown_graphics(self):
        self.paths['assembly'].unlink()
        del self.paths['bottom']
        self.paths['bom'].write_text('Designator,Layer,MPN\n"C4,C5",top,A\nP8,bottom,\n')
        self.paths['top'].write_text(film('Top', 'C4').replace('%LPD*%', '%LPC*%'))
        self.assertEqual(self.check_status('needs_review'), dict(bom_mpn_unknown=['P8'],
                         assembly_unavailable=[], bottom_unavailable=[], top_unsupported=[]))
        self.assertEqual(audit_variant(self.parts, self.fitted)['status'], 'needs_review')

    def test_partial_region_evidence_preserves_dnp_flashes(self):
        region = ('%ADD11C,0.000*%D11*%TO.C,D7*%G36*X1Y1D02*G01*'
                  'X2Y1D01*X2Y2D01*X1Y1D01*G37*%TD*%D10*')
        text = film('Bot', 'D7').replace('D10*', region)
        self.paths['bottom'].write_text(text)
        with self.assertRaises(Unsupported):
            paste_flashes(self.paths['bottom'], 'bottom', self.parts)
        issues = self.check_status('fail')
        self.assertEqual(issues['paste_extra'], ['D7'])
        self.assertEqual(issues['paste_regions'], ['D7'])
        report = audit_variant(self.parts, self.fitted, self.paths)
        self.assertEqual(report['flashes']['bottom'], {'D7': 1})
        self.assertEqual(report['regions']['bottom'], {'D7': 1})
        for bad in ('%LPC*%', 'D11*', 'G36*', 'X0Y0D01*', ''):
            with self.subTest(invalid=bad):
                self.paths['bottom'].write_text(text.replace('X1Y1D01*', bad))
                self.assertIn('bottom_unsupported', self.check_status('needs_review'))
        self.paths['bottom'].write_text(text.replace('D10*', 'D11*'))
        self.assertIn('bottom_unsupported', self.check_status('needs_review'))

    def test_region_without_flash_is_not_proof_of_missing_paste(self):
        region = ('%TO.C,C5*%G36*X1Y1D02*X2Y1D01*X2Y2D01*X1Y1D01*G37*%TD*%')
        self.paths['top'].write_text(film('Top', 'C4').replace('M02*', region + 'M02*'))
        self.assertEqual(self.check_status('needs_review'), {'paste_regions': ['C5']})

    def test_invalid_list(self):
        self.paths['assembly'] = self.paths['bom']
        self.assertIn('shared_list', self.check_status('needs_review'))
        for invalid in ('Designator,Layer,MPN\nC4,top,A\nC4,top,A\n', 'Designator,Layer\n'):
            self.paths['bom'].write_text(invalid)
            with self.assertRaises(InputError):
                audit_variant(self.parts, self.fitted, self.paths)
