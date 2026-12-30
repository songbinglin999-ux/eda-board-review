from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts'
sys.path.insert(0, str(SCRIPTS))
from revision_supply import audit_supply
from review import InputError


def batch(**fields):
    quote = dict(stock=0, available=50, moq=5, planned=10, lead_days=3, source='quote + allocated inventory',
                 alternate='reviewed, none qualified', unit_price='0.17')
    quote.update(fields)
    return dict(boards=4, max_lead_days=4, currency='CNY', items={'X': quote})


class SupplyTest(unittest.TestCase):
    def test_shared_mpn_reuses_stock_and_pays_minimum_once(self):
        old = {'C8': 'X'}
        new = dict(old, C4='X')
        result = audit_supply(old, new, batch(stock=2))
        self.assertEqual(result['status'], 'pass')
        row = result['rows']['X']
        self.assertEqual(row['changed_refs'], ['C4'])
        self.assertEqual((row['required'], row['shortage'], row['minimum_order']), (8, 6, 6))
        self.assertEqual(row['planned_cost'], '1.70')
        self.assertEqual(result['totals'], dict(currency='CNY', change_cost='0.17',
                                                normal_cost='0.85', estimated_cost='1.02'))
        result = audit_supply(old, new, batch(stock=3))
        self.assertEqual(result['totals']['change_cost'], '0')

    def test_displaced_inventory_never_substitutes_for_new_mpn(self):
        data = batch(planned=0, available=0, lead_days=7)
        data['items']['Y'] = dict(stock=11, source='shelf')
        result = audit_supply({'K8': 'Y', 'K9': 'Y'}, {'K8': 'X', 'K9': 'Y'}, data)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual({i['code'] for i in result['issues']}, {'plan_shortage', 'unavailable', 'late'})
        self.assertEqual(result['rows']['Y']['replaced_refs'], ['K8'])
        self.assertEqual(result['rows']['Y']['leftover'], 7)
        self.assertEqual(result['rows']['X']['shortage'], 4)
        self.assertEqual(result['totals']['change_cost'], '0.85')

    def test_available_must_cover_actual_order_and_minimum(self):
        for fields, expected in [(dict(available=9), 'unavailable'), (dict(planned=4), 'below_moq'),
                                 (dict(planned=4, available=4), 'unavailable')]:
            result = audit_supply({}, {'R8': 'X'}, batch(**fields))
            self.assertIn(expected, {i['code'] for i in result['issues'] if i['status'] == 'fail'})

    def test_partial_information_never_implies_cost_or_supply_confirmed(self):
        for data in (None, {}, batch(stock=None, planned=0, lead_days=12), batch(moq=None), batch(unit_price=None)):
            result = audit_supply({}, {'K6': 'X'}, data)
            self.assertEqual(result['status'], 'needs_review')
            self.assertIsNone(result['totals']['estimated_cost'])
        for field in ('available', 'alternate', 'planned', 'source', 'lead_days'):
            result = audit_supply({}, {'K6': 'X'}, batch(**{field: None}))
            self.assertEqual(result['status'], 'needs_review')
        self.assertIsNone(audit_supply({}, {})['totals']['change_cost'])

    def test_sufficient_inventory_needs_no_order(self):
        data = dict(boards=1, items={'Z': dict(stock=2, source='stock count')})
        result = audit_supply({'K5': 'Z'}, {'K8': 'Z'}, data)
        self.assertEqual(result['status'], 'pass')
        self.assertEqual(result['rows']['Z']['minimum_order'], 0)
        data['items']['X'] = batch()['items']['X']
        self.assertIn('unused_order', {i['code'] for i in audit_supply({}, {'K8': 'Z'}, data)['issues']})

    def test_estimated_balance_is_not_physical_stock(self):
        data = dict(boards=2, items={'Z': dict(stock=9, source='ledger', estimated=True)})
        result = audit_supply({'K8': 'Z'}, {'K8': 'Z'}, data)
        self.assertEqual(result['status'], 'needs_review')
        self.assertEqual(result['rows']['Z']['shortage'], 0)

    def test_partial_independent_counts_do_not_depend_on_stock(self):
        data = batch(stock=None, planned=0)
        data['checked_list'] = {'X': 100}
        result = audit_supply({}, {'L7': 'X', 'L8': 'Y'}, data)
        self.assertEqual(result['rows']['X']['checked'], 100)
        self.assertEqual([i['refs'] for i in result['issues'] if i['status'] == 'fail'], [['L7']])
        self.assertIn('plan_mismatch', {i['code'] for i in result['issues']})
        del data['items']['X']['planned']
        result = audit_supply({}, {'L7': 'X'}, data)
        self.assertEqual(result['status'], 'needs_review')
        self.assertIn('plan_unverified', {i['code'] for i in result['issues']})
        data = dict(batch(), checked_list={'X': 10})
        self.assertEqual(audit_supply({}, {'L7': 'X'}, data)['status'], 'pass')
        result = audit_supply({}, {'L7': 'X'}, dict(data, checked_list={}))
        self.assertEqual([i['code'] for i in result['issues']], ['plan_unverified'])
        data['checked_list']['X'] = False
        with self.assertRaises(InputError):
            audit_supply({}, {'L7': 'X'}, data)

    def test_reject_invalid_counts_and_prices(self):
        for data in (dict(boards=True), dict(boards=0), batch(unit_price='NaN'), batch(planned=-1),
                     batch(stock=False), batch(moq=0), batch(unit_price=0.1), batch(stockk=7)):
            with self.assertRaises(InputError):
                audit_supply({}, {'D8': 'X'}, data)
