import unittest

from market import rolling_policy as p

def monthly(values):
    return [(f'{2019+i//12:04}-{i%12+1:02}',x) for i,x in enumerate(values)]

class EvidenceTests(unittest.TestCase):
    def test_constant_level_has_exact_bands_and_persistence_tie(self):
        r=p.run(monthly([100]*85),12,2)
        self.assertEqual((r['paired_target_periods'],r['band_target_periods'],r['inside']),(16,16,16))
        self.assertEqual((r['policy_mae'],r['persistence_mae'],r['mean_band_width']),(0,0,0))
        self.assertTrue(any('did not improve' in a for a in r['reasons']))
        self.assertTrue(all(a['prediction']==100 and a['band']==[100,100] for a in r['rows']))

    def test_cutoff_does_not_see_intervening_period_or_target_outcome(self):
        original=[1700+2*i+(i%12)*8+i%4 for i in range(100)]
        for h in (1,2,4):
            r=p.run(monthly(original),12,h)
            changed=original[:-h]+[99999]*h
            alt=p.run(monthly(changed),12,h)
            a,b=r['rows'][-1],alt['rows'][-1]
            for k in a.keys()-{'actual'}:
                with self.subTest(h=h,k=k): self.assertEqual(a[k],b[k])
            self.assertNotEqual(a['actual'],b['actual'])

    def test_sparse_cutoff_and_shift_warning_are_separate(self):
        short=p.run(monthly([100]*16),12,4)
        self.assertEqual(short['paired_target_periods'],0)
        self.assertIsNone(short['policy_mae'])
        self.assertIn('No prospective inference',short['status'])
        vals=[100]*20+[120,140,160,180,200,220]
        result=p.rolling_change(vals,len(vals)-1)
        self.assertEqual((result['earlier_median_step'],result['recent_median_step'],result['movement_threshold']),(0,20,10))
        self.assertTrue(result['flagged'])
        self.assertIsNone(p.rolling_change([100,None]*13,25))

    def test_same_target_interval_benchmark_known_cases(self):
        short = p.compare_bands([])
        self.assertIsNone(short['rolling'])
        rows = [dict(actual=110, band=[99,105], persistence_band=[100,115])]*12
        out = p.compare_bands(rows)
        self.assertEqual(out['rolling'],dict(inside=0,mean_width=6,mean_interval_score=56))
        self.assertEqual(out['persistence'],dict(inside=12,mean_width=15,mean_interval_score=15))
        r=p.run(monthly([100]*85),12,2)['uncertainty_comparison']
        self.assertEqual(r['rolling'],r['persistence'])
        self.assertEqual(r['rolling']['inside'],16)

    def test_receipt_matches_all_hashes_and_release_not_provider_alone(self):
        receipt=dict(state='updated',snapshot_sha256='x',metadata_sha256='y',publisher_release_time='T')
        snapshot={**receipt,'refresh_receipt':receipt}
        self.assertTrue(p.event('statcan-wds',snapshot)['matches_view'])
        for k in ('snapshot_sha256','metadata_sha256','publisher_release_time'):
            with self.subTest(k=k): self.assertFalse(p.event('statcan-wds',{**snapshot,k:'old'})['matches_view'])
        self.assertFalse(p.event('zillow-zori',snapshot)['matches_view'])
        self.assertFalse(p.event('statcan-wds',{**snapshot,'refresh_receipt':dict(state='network_error')})['matches_view'])

if __name__=='__main__': unittest.main()
