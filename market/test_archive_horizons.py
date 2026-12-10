"""Cross-check stable persistence on official full-series benchmark."""
from market.workspace import workspace, page
from statistics import mean
import unittest

class ArchivedHorizonAudit(unittest.TestCase):
    def test_exact_metro_series_and_heldout_persistence(self):
        result=workspace('statcan-archive',None,('toronto/apartment-2br','calgary/apartment-2br'))
        self.assertIn('Archived Canadian metro and horizon audit',page(result))
        for series in result['series']:
            values=[v for _,v in series['points']]
            for h in series['archive_horizons']:
                step=h['horizon']; start=len(values)-6
                self.assertLess(h['calibration_through'],h['holdout_from'])
                if step==4:
                    self.assertEqual(h['calibration_n'],5)
                    self.assertEqual(h['models'],{})
                else:
                    self.assertEqual(h['calibration_n'],8)
                    self.assertEqual(h['holdout_n'],6)
                    self.assertEqual(h['models']['persistence']['mae'],round(mean(abs(values[i]-values[i-step]) for i in range(start,len(values))),3))
                    stop=start-step
                    self.assertEqual(h['calibration_mae']['persistence'],round(mean(abs(values[i]-values[i-step]) for i in range(stop-7,stop+1)),3))
