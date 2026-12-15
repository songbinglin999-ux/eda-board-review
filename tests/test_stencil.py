import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'))
from stencil import InputError, read_placement, requirements, review_stencil


def layer_file(side, flashes):
    header = [f'%TF.FileFunction,Paste,{side}*%', '%TF.FilePolarity,Positive*%',
              '%FSLAX46Y46*%', '%MOMM*%', '%LPD*%', '%ADD10R,1X1*%', 'D10*']
    for idx, ref in enumerate(flashes, 1):
        header.extend([f'%TO.C,{ref}*%', f'X{idx}Y200D03*', '%TD*%'])
    return '\n'.join(header + ['M02*'])


class StencilTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = {s: Path(self.tmp.name) / s for s in ('top', 'bottom')}
        self.top = layer_file('Top', ['R2', 'R2'])
        self.bottom = layer_file('Bot', ['R3', 'R3'])
        self.rules = requirements({'schema': 1, 'dnp': {'R1': 'top'},
                                  'fitted': {'R2': {'layer': 'top', 'openings': 2},
                                             'R3': {'layer': 'bottom', 'openings': 2}}})
        self.placements = {'R2': 'top', 'R3': 'bottom'}

    def run_case(self, top, bottom=None, bom=None):
        for side, text in [('top', top), ('bottom', self.bottom if bottom is None else bottom)]:
            self.paths[side].write_text(text)
        return review_stencil(self.rules, self.placements if bom is None else bom,
                              self.placements, self.paths)

    def test_correct_and_wrong_face(self):
        report = self.run_case(self.top)
        self.assertEqual(report['summary'], {'pass': 3, 'fail': 0, 'needs_review': 0})
        report = self.run_case(self.top, layer_file('Bot', ['R3', 'R3', 'R1', 'R1']))
        row = report['checks'][0]
        self.assertEqual((row['ref'], row['status'], row['actual']['bottom']), ('R1', 'fail', 2))
        self.assertEqual(report['summary']['fail'], 1)

    def test_conflicting_x2_source_blocks_clearance_but_keeps_confirmed_failures(self):
        project = '%TF.ProjectId,Board,42696f70-6f72-4747-932e-6b696361645f,A*%'
        for top, bottom, field in (
            (project, project.replace('42696f70', '12345678'), 'TF.ProjectId'),
            (project, project.replace(',A*', ',B*'), 'TF.ProjectId'),
            ('%TF.SameCoordinates,Original*%', '%TF.SameCoordinates,Panel*%', 'TF.SameCoordinates'),
            ('%TF.SameCoordinates*%', '%TF.SameCoordinates,Panel*%', 'TF.SameCoordinates'),
        ):
            with self.subTest(bottom=bottom):
                report = self.run_case(top + self.top, bottom + self.bottom)
                self.assertEqual(report['status'], 'needs_review')
                self.assertEqual(report['summary']['needs_review'], 3)
                self.assertIn(field, report['layer_issues']['pair'])
                faulty = layer_file('Top', ['R2', 'R2', 'R1', 'R1'])
                report = self.run_case(top + faulty, bottom + self.bottom)
                self.assertEqual(report['status'], 'fail')
                self.assertEqual(report['checks'][0]['actual']['top'], 2)
                self.assertEqual([r['status'] for r in report['checks']], ['fail', 'needs_review', 'needs_review'])

    def test_optional_x2_source_attributes(self):
        for header in ('%TF.SameCoordinates*%', '%TF.SameCoordinates,Original*%'):
            for other in (header, ''):
                with self.subTest(header=header, other=other):
                    self.assertEqual(self.run_case(header + self.top, other + self.bottom)['status'], 'pass')

    def test_unreliable_input_never_counts_as_absent(self):
        for bad in (
            self.top.replace('%TO.C,R2*%', ''),
            self.top.replace('%LPD*%', '%LPC*%'),
            self.top.replace('X1Y200D03*', 'G36*X1Y200D01*G37*'),
            self.top.replace('X1Y200D03*', 'X1Y200D01*'),
            self.top.replace('R2*%', 'R2*%\n%TO.P,R1,1*%'),
            self.top.replace('X2Y200D03*', 'X1Y200D03*'),
            self.top.replace('%TF.FilePolarity,Positive*%', ''),
            self.top.replace('Paste,Top', 'Paste,Bot'),
            self.top.replace('M02*', ''), layer_file('Top', []),
            self.top.replace('%LPD*%', '%SRX2Y1I1J0*%\n%LPD*%'),
        ):
            with self.subTest(bad=bad):
                report = self.run_case(bad)
                self.assertEqual(report['status'], 'needs_review')
                self.assertIsNone(report['checks'][0]['actual']['top'])
                self.assertIn('top', report['layer_issues'])

    def test_missing_fitted_control_placement_or_flash(self):
        report = self.run_case(layer_file('Top', ['R4', 'R4']))
        self.assertEqual([r['status'] for r in report['checks']], ['needs_review', 'fail', 'pass'])
        report = self.run_case(self.top, bom={**self.placements, 'R1': 'top'})
        self.assertEqual(report['checks'][0]['status'], 'fail')
        report = self.run_case(self.top, bom={**self.placements, 'R3': 'top'})
        self.assertEqual(report['checks'][2]['status'], 'fail')

    def test_bom_grouped_designators(self):
        path = Path(self.tmp.name) / 'bom.csv'
        path.write_text('Designator,Layer\n"R1,R2",Top\nR3,Bottom\n', encoding='utf-8-sig')
        self.assertEqual(read_placement(path), {'R1': 'top', 'R2': 'top', 'R3': 'bottom'})
        with path.open('a') as file:
            file.write('R1,Top\n')
        with self.assertRaises(InputError):
            read_placement(path)

    def test_overlapping_or_uncontrolled_requirements_rejected(self):
        for dnp, fitted in [({'R1': 'top'}, {'R1': {'layer': 'top', 'openings': 2}}),
                            ({'R1': 'top'}, {'R2': {'layer': 'top', 'openings': 2}})]:
            with self.assertRaises(InputError):
                requirements({'schema': 1, 'dnp': dnp, 'fitted': fitted})


if __name__ == '__main__':
    unittest.main()
