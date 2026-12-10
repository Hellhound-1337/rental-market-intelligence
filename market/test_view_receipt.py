from copy import deepcopy
import unittest

from market.workspace import DEFAULT, ViewChanged, from_view, page, view_receipt

class ViewReceipt(unittest.TestCase):
    def test_reopens_exact_and_refuses_scope_or_horizon_drift(self):
        r=from_view('provider='+DEFAULT,None)
        h=view_receipt(r)
        exact=from_view(f'provider={DEFAULT}&pin={h}',None)
        self.assertTrue(exact['exact_bookmark_verified'])
        self.assertIn('Exact source and evidence verified',page(exact))
        for q in ('pin=',f'pin={h}&unexpected=x',f'pin={h}&horizon=2',f'pin={h}&search=x',f'pin={h}&use_saved=1',f'pin={h}&pin={h}',f'pin={"0"*64}'):
            with self.subTest(q=q),self.assertRaises(ViewChanged): from_view(f'provider={DEFAULT}&{q}',None)

    def test_event_only_changes_do_not_rewrite_receipt(self):
        original=from_view('provider='+DEFAULT,None)
        altered=deepcopy(original)
        altered['snapshot']['refresh_receipt']={'state':'network_error','attempt_utc':'later'}
        altered['snapshot']['last_success']='later'
        altered['source_event']={'matches_view':False}
        self.assertEqual(view_receipt(original),view_receipt(altered))
        altered['snapshot']['metadata_sha256']='different'
        self.assertNotEqual(view_receipt(original),view_receipt(altered))

    def test_changed_computed_evidence_invalidates_receipt(self):
        original=from_view('provider='+DEFAULT,None)
        altered=deepcopy(original)
        altered['series'][0]['name']='Changed'
        self.assertNotEqual(view_receipt(original),view_receipt(altered))

if __name__=='__main__': unittest.main()
