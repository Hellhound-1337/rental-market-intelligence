from decimal import Decimal
from fractions import Fraction
import tempfile
from pathlib import Path
import unittest

from market import comparables as c
from market.workspace import document

class DatedComparables(unittest.TestCase):
    def test_hand_computed_weighted_order_and_range(self):
        raw=(','.join(c.FIELDS)+'\n'+'\n'.join(
            f'P{i},2026-10-{20-i:02d},Aster,apartment,2,1,80,USD,monthly,asking,{p}'
            for i,p in enumerate((1500,1400,1600,1900,2000),1))).encode()
        r=c.estimate(c.parse(raw),c.DEFAULTS)
        weights=[Fraction(45,45+i) for i in range(1,6)]
        total=sum(weights)
        self.assertEqual([x['weight'] for x in r['comparables']],[round(float(w/total),6) for w in weights])
        self.assertEqual(r['median'],'1600')
        self.assertEqual(r['empirical_middle_80'],['1400','2000'])
        self.assertEqual(r['effective_count'],round(float(total**2/sum(w*w for w in weights)),4))

    def test_real_demo_two_scenarios_and_exact_counters(self):
        r,_=c.run({'provider':['comparables']},None)
        self.assertEqual((r['a']['result']['median'],r['b']['result']['median']),('1640','1650'))
        self.assertEqual(r['a']['result']['counts'],dict(excluded_target=0,segment_mismatch=5,after_cutoff=1,
            superseded=1,stale=1,dissimilar=1,rank_cap=0,used=12))
        self.assertEqual(r['a']['replay'],dict(attempted=13,scored=8,abstained=5,median_mae=106.25,equal_mae=128.75,range_hits=7))

    def test_scope_and_as_of_abstention(self):
        r,_=c.run({'provider':['comparables'],'basis_b':['paid']},None)
        b=r['b']['result']
        self.assertEqual(b['counts']['used'],1)
        self.assertIsNone(b['median'])
        self.assertIn('Fewer than five eligible distinct listings',b['abstention'])
        r,_=c.run({'provider':['comparables'],'market_b':['Void']},None)
        self.assertFalse(r['b']['result']['comparables'])
        self.assertEqual(r['b']['replay']['scored'],0)

    def test_future_duplicate_and_target_history_never_leak(self):
        rs=c.parse(c.DEMO)
        q={**c.DEFAULTS,'as_of':'2026-10-13'}
        baseline=c.estimate(rs,q,exclude='P01')
        changed=[{**r,'amount':Decimal('999999')} if r['listing_id']=='P01' or r['observed']>c.day(q['as_of']) else r for r in rs]
        self.assertEqual(baseline,c.estimate(changed,q,exclude='P01'))
        self.assertNotIn('P01',{x['id'] for x in baseline['comparables']})

    def test_multiple_rows_same_date_are_not_multiple_dates(self):
        rs=[{**x,'observed':c.day('2026-10-14')} for x in c.parse(c.DEMO) if x['listing_id'] not in ('P01','P24','P25')]
        r=c.estimate(rs,c.DEFAULTS)
        self.assertGreaterEqual(r['counts']['used'],5)
        self.assertIn('Observations span fewer than three distinct dates',r['abstention'])

    def test_zero_support_wrong_market_does_not_borrow(self):
        r=c.estimate(c.parse(c.DEMO),{**c.DEFAULTS,'market':'No comparables'})
        self.assertEqual(r['counts']['segment_mismatch'],21)
        self.assertEqual(r['median'],None)

    def test_private_registration_exact_bytes_and_saved_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)/'state'
            p=Path(tmp)/'authorized-fixture.csv'; p.write_bytes(c.DEMO+b'\n')
            with self.assertRaises(ValueError): c.register(state,p,False)
            rec=c.register(state,p,True)
            self.assertEqual(rec['source'],c.digest(p.read_bytes()))
            query={'provider':['comparables'],'source':[rec['source']]}
            r,k=c.save(state,query)
            pinned={'provider':['comparables'],'saved':[k]}
            self.assertEqual(c.run(pinned,state),(r,k))
            with self.assertRaises(ValueError): c.run({**pinned,'beds':['8']},state)
            with self.assertRaises(ValueError): c.run({**query,'format':['csv']},state)
            path=state/'comparables'/f'input-{rec["source"]}.csv'
            path.write_bytes(c.DEMO)
            with self.assertRaisesRegex(ValueError,'exact-byte'): c.run(pinned,state)

    def test_reject_extra_columns_duplicate_rows_and_invalid_scope(self):
        first=c.DEMO.splitlines()[1]
        for raw in (c.DEMO+first+b'\n',c.DEMO.replace(b'listing_id,',b'address,',1),c.DEMO.replace(b'P01,',b'True street,',1)):
            with self.subTest(raw=raw[:30]),self.assertRaises(ValueError): c.parse(raw)
        for q in ({'basis':['listing']},{'beds':['2','3']},{'baths':['0.25']},
                  {'source':['../../.env']},{'market':['<script>']},{'as_of':['2026-2-1']}):
            with self.subTest(q=q),self.assertRaises(ValueError): c.run(q,None)

    def test_browser_primary_links_and_output_limits(self):
        r,_=c.run({},None)
        page=c.page(document,r,None,False)
        self.assertIn('Property comparables',page)
        self.assertIn('not a prediction interval',page)
        self.assertIn('Compare scenarios',page)
        self.assertNotIn('Pin exact source',page)
        self.assertNotIn('Export CSV',page)

if __name__=='__main__': unittest.main()
