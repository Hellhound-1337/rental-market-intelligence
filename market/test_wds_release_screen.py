from html import unescape
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
import unittest

from market.public_providers import install
from market.workspace import ViewChanged, from_view, page, workspace
from test_public_providers import enc, wds_fixture

class ReleaseScreen(unittest.TestCase):
    def test_cutoff_preserves_quality_and_does_not_leak_later_value_or_replay(self):
        m,v=wds_fixture()
        for vector in v:
            x=vector['object']['vectorDataPoint']
            x[0]['releaseTime']='2024-03-01T08:30'
            x[1]['releaseTime']='2024-05-01T08:30'
        with TemporaryDirectory() as root:
            state=Path(root);install('statcan-wds',state,enc(v),'2025-01-01',enc(m))
            options=('statcan-wds',state,['200','201'])
            a=workspace(*options,published_through='2024-05-01T08:30')
            for x in a['series']:
                p=dict(x['points'])
                self.assertIsNotNone(p['2024Q1'])
                self.assertIsNotNone(p['2024Q2'])  # Released, but E stays display only.
                self.assertIsNone(p['2024Q3'])
                self.assertIsNone(p['2024Q4'])
                self.assertEqual(x['details']['2024Q4']['status'],'Recorded publisher release after cutoff')
                self.assertEqual(x['rolling_policy']['paired_target_periods'],0)
            self.assertEqual(a['paired_wds']['pairs'][0]['matched'],1)
            full=workspace(*options,published_through='2025-01-01T08:30')
            self.assertEqual(full['paired_wds']['pairs'][0]['matched'],2)
            earlier=workspace(*options,published_through='2024-03-01T08:29')
            self.assertEqual(earlier['paired_wds']['pairs'][0]['matched'],0)
            self.assertFalse(any(v for s in earlier['series'] for _,v in s['points'] if v is not None))

    def test_view_bookmark_round_trip_and_unsupported_provider_refused(self):
        m,v=wds_fixture()
        with TemporaryDirectory() as root:
            state=Path(root);install('statcan-wds',state,enc(v),'2025-01-01',enc(m))
            q='provider=statcan-wds&series=200&series=201&published_through=2025-01-01T08%3A29'
            r=from_view(q,state)
            link=unescape(re.search(r'href="([^"]+)">Bookmark exact source and evidence',page(r))[1])
            exact=from_view(urlsplit(link).query,state)
            self.assertEqual(exact['published_through'],'2025-01-01T08:29')
            self.assertTrue(exact['exact_bookmark_verified'])
            with self.assertRaises(ViewChanged):
                from_view(urlsplit(link).query.replace('08%3A29','08%3A30'),state)
            with self.assertRaisesRegex(ValueError,'only supported for WDS'):
                workspace('zillow-zori',None,published_through='2025-01-01T08:30')

if __name__=='__main__': unittest.main()
