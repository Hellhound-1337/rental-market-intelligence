import unittest
from market.fictional_study import page

def document(body, _):
    return body

class FictionalStudy(unittest.TestCase):
    def test_explicit_scenario_and_geographic_oracle(self):
        path='provider=fictional-study'
        self.assertIn('No scenario run',page(document,path)[1])
        ok,result=page(document,path+'&beds=2&baths=2&km=4.5&unit=entire')
        self.assertEqual(ok,200)
        for token in ('172.16','7.70','38.38','39/40','Fictional comparables from training only'):
            self.assertIn(token,result)
        self.assertNotIn('172.16 per night',page(document,path+'&beds=3&baths=2&km=4.5&unit=entire')[1])

    def test_wrong_values_never_score(self):
        for controls in ('beds=2','beds=2&baths=2&km=nan&unit=entire','beds=9&baths=2&km=4&unit=entire'):
            status,body=page(document,'provider=fictional-study&'+controls)
            self.assertEqual(status,422)
            self.assertNotIn('Held-out MAE',body)
