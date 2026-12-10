import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/eda-board-review/scripts'))
from bias_return import check
from electrical import snapshot_nets
from review import InputError, load


class BiasReturnTests(unittest.TestCase):
    def setUp(self):
        self.nets = snapshot_nets(load(ROOT / 'evidence/bioports/correct/snapshot.json'))
        self.assembly = load(ROOT / 'evidence/bioports/correct/stencil-report.json')
        self.fitted = load(ROOT / 'examples/analog/bias-fitted.json')['checks'][0]
        self.open = load(ROOT / 'examples/analog/bias-open.json')['checks'][0]

    def test_documented_series_paths(self):
        fitted = check(self.fitted, self.nets, self.assembly)
        opened = check(self.open, self.nets, self.assembly)
        self.assertEqual(fitted['status'], 'pass')
        self.assertEqual([e['assembly'] for e in fitted['actual']['path']], ['fitted', 'fitted'])
        self.assertEqual(opened['status'], 'fail')
        self.assertEqual([e['ref'] for e in opened['actual']['path']], ['R12', 'R13'])
        self.assertEqual(len(opened['actual']['open_elements']), 2)

    def test_missing_or_different_assembly_cannot_prove_an_open(self):
        for wrong in (None, dict(self.assembly, measurement='other')):
            row = check(self.open, self.nets, wrong)
            self.assertEqual(row['status'], 'needs_review')
            self.assertFalse(row['actual']['open_elements'])
        del self.open['assembly_sha256']
        row = check(self.open, self.nets, self.assembly)
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(len(row['actual']['assembly_sha256']), 64)

    def test_series_capacitor_requires_confirmed_part_and_population(self):
        self.fitted['path'][0].update(kind='capacitor', source='unit test capacitor assembly')
        self.assertEqual(check(self.fitted, self.nets, self.assembly)['status'], 'fail')
        del self.fitted['path'][0]['source']
        self.assertEqual(check(self.fitted, self.nets, self.assembly)['status'], 'needs_review')

    def test_assembly_intent_alone_cannot_prove_a_missing_link(self):
        part = next(row for row in self.assembly['checks'] if row['ref'] == 'R12')
        part['actual']['bom_layer'] = 'top'
        canonical = json.dumps(self.assembly, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        self.open['assembly_sha256'] = hashlib.sha256(canonical.encode()).hexdigest()
        result = check(self.open, self.nets, self.assembly)
        self.assertEqual(result['status'], 'needs_review')
        self.assertEqual(result['actual']['path'][0]['assembly'], 'unknown')

    def test_confirmed_dnp_with_faulty_paste_still_opens_the_named_branch(self):
        snapshot = load(ROOT / 'evidence/bioports/faulty/snapshot.json')
        assembly = load(ROOT / 'evidence/bioports/faulty/stencil-report.json')
        canonical = json.dumps(assembly, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        self.open['assembly_sha256'] = hashlib.sha256(canonical.encode()).hexdigest()
        self.open['conditions'] = '教学工装 J5.1 输入、J5.2 参考，使用同版 faulty 装配报告。'
        self.open['source'] = '公开 B1 教学支路定义，应用于 examples/bioports/faulty，配同版 BOM、CPL。'
        result = check(self.open, snapshot_nets(snapshot), assembly)
        self.assertEqual(result['status'], 'fail')
        for part in result['actual']['path']:
            self.assertEqual(part['assembly'], 'dnp')
            self.assertEqual(part['stencil_check_status'], 'fail')
            self.assertEqual(part['paste_flashes'], {'top': 2, 'bottom': 0})

    def test_confirmed_net_mismatch_identifies_both_pins(self):
        for doc in self.nets.values():
            doc['R14']['2'] = 'OTHER_NET'
        result = check(self.fitted, self.nets, self.assembly)
        self.assertEqual(result['status'], 'needs_review')
        self.assertTrue(any('R14.2 与 R15.1' in item for item in result['unverified']))

    def test_unverified_net_reference_or_part_remains_open_for_review(self):
        for doc in ('schematic', 'pcb'):
            for ref, pin in [('J6', '1'), ('R14', '2'), ('J6', '2')]:
                nets = copy.deepcopy(self.nets)
                nets[doc][ref][pin] = 'UNRELATED'
                self.assertEqual(check(self.fitted, nets, self.assembly)['status'], 'needs_review')
        for field in ('source', 'conditions', 'path'):
            rule = dict(self.fitted)
            del rule[field]
            self.assertEqual(check(rule, self.nets, self.assembly)['status'], 'needs_review')
        self.fitted['path'][0]['kind'] = 'switch'
        self.assertEqual(check(self.fitted, self.nets, self.assembly)['status'], 'needs_review')

    def test_disconnected_or_bypassed_element_in_chain_is_unresolved(self):
        for doc in self.nets.values():
            doc['R14']['2'] = doc['R14']['1']
        self.assertEqual(check(self.fitted, self.nets, self.assembly)['status'], 'needs_review')
        self.fitted['path'].append(self.fitted['path'][0])
        with self.assertRaises(InputError):
            check(self.fitted, self.nets, self.assembly)
