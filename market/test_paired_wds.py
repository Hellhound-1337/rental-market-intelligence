import unittest

from market.paired_wds import study

def series(code,points,status=None,measure='average-asking'):
    return dict(id=code,name=code,points=points,source_measure=measure,category='two bedrooms',
                details={k:dict(status_code=v) for k,v in (status or {}).items()})

class PairedWDS(unittest.TestCase):
    def test_signed_gap_anchor_and_exact_quarter_endpoints(self):
        dates=('2024Q1','2024Q2','2024Q3','2024Q4','2025Q1')
        a=series('base',list(zip(dates,(1000,1050,1100,1150,1200))))
        b=series('other',list(zip(dates,(900,None,950,1000,1080))))
        p=study([a,b],'base')['pairs'][0]
        self.assertEqual((p['possible'],p['matched'],p['median_gap']),(5,4,-135))
        self.assertIsNone(p['rows'][2]['qoq'])
        self.assertEqual(p['latest']['yoy'],dict(anchor_pct=20,market_pct=20))
        self.assertEqual(p['latest']['qoq'],dict(anchor_pct=4.3478,market_pct=8.0))
        self.assertEqual(study([a,b],'other')['pairs'][0]['latest']['gap_cad'],120)

    def test_status_e_display_only_no_yoy_substitution(self):
        a=series('A',[('2025Q2',2000),('2026Q1',2100),('2026Q2',2200)],{'2025Q2':7})
        b=series('B',[('2025Q2',1700),('2026Q1',1900),('2026Q2',2000)])
        p=study([a,b],'A')['pairs'][0]
        self.assertIsNone(p['rows'][0]['gap_cad'])
        self.assertEqual(p['rows'][0]['anchor_status'],'E quality; display only')
        self.assertIsNone(p['latest']['yoy'])
        self.assertEqual(p['matched'],2)

    def test_refuse_invalid_anchor_or_unlike_estimates(self):
        a=series('A',[('2025Q1',2000)])
        b=series('B',[('2025Q1',1800)],measure='average-paid')
        for anchor in ('A','missing'):
            with self.subTest(anchor=anchor),self.assertRaises(ValueError):study([a,b],anchor)

if __name__=='__main__': unittest.main()
