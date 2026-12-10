from html import unescape
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs,urlsplit
import unittest

from market.public_providers import install
from market.workspace import WdsComparisonError, ViewChanged, from_view, page, verified_wds_status, wds_recovery
from test_public_providers import enc, wds_fixture


class WdsRecovery(unittest.TestCase):
    def test_mixed_selection_has_no_refresh_action_and_preserves_window_slot(self):
        meta,vectors=wds_fixture()
        with TemporaryDirectory() as tmp:
            state=Path(tmp)
            install('statcan-wds',state,enc(vectors),'2025-01-01',enc(meta))
            active=state/'statcan-wds.snapshot'
            prior=state/'statcan-wds.previous.snapshot'
            original=active.read_bytes();prior.write_bytes(original)
            fields='provider=statcan-wds&series=200&series=201&series=202&previous=1&horizon=2&start=2024Q2&end=2024Q4&anchor=201'
            with self.assertRaises(WdsComparisonError) as err: from_view(fields,state)
            report=err.exception
            self.assertNotIn('action="/refresh-wds"',wds_recovery(report))
            self.assertEqual(len(report.repairs),2)
            self.assertEqual(report.repairs[0]['removed'],1)
            self.assertTrue(report.repairs[1]['anchor_reset'])
            for repair in report.repairs:
                q=parse_qs(urlsplit(repair['href']).query)
                self.assertEqual((q['start'],q['end'],q['previous'],q['horizon']),(['2024Q2'],['2024Q4'],['1'],['2']))
                reopened=from_view(urlsplit(repair['href']).query,state)
                self.assertTrue(reopened['previous'])
            self.assertEqual(active.read_bytes(),original);self.assertEqual(prior.read_bytes(),original)
            with self.assertRaises(ViewChanged): from_view(fields+'&pin='+'1'*64,state)

    def test_rendered_bookmark_and_preset_preserve_explicit_anchor_for_both_slots(self):
        meta,vectors=wds_fixture()
        with TemporaryDirectory() as tmp:
            state=Path(tmp)
            install('statcan-wds',state,enc(vectors),'2025-01-01',enc(meta))
            (state/'statcan-wds.previous.snapshot').write_bytes((state/'statcan-wds.snapshot').read_bytes())
            for slot in ('','&previous=1'):
                for anchor in ('200','201'):
                    q='provider=statcan-wds&series=200&series=201&start=2024Q2&horizon=2&anchor='+anchor+slot
                    result=from_view(q,state)
                    html=page(result)
                    url=unescape(re.search(r'href="([^"]+)">Bookmark exact source and evidence',html)[1])
                    restored=from_view(urlsplit(url).query,state)
                    self.assertTrue(restored['exact_bookmark_verified'])
                    self.assertEqual(restored['anchor'],anchor)
                    self.assertEqual(restored['previous'],bool(slot))
                    preset=unescape(re.search(r'name="view" value="([^"]+)"><button>Save this view locally',html)[1])
                    self.assertEqual(from_view(preset,state)['paired_wds'],result['paired_wds'])
                    with self.assertRaises(ViewChanged):from_view(urlsplit(url).query+'&series=202',state)

    def test_exact_hash_status_never_contains_series_and_refuses_mismatch(self):
        meta,vectors=wds_fixture()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);r=install('statcan-wds',state,enc(vectors),'2025-01-01',enc(meta))
            result=verified_wds_status(state,False,r['source_sha256'],r['metadata_sha256'])
            self.assertTrue(result['matched']);self.assertNotIn('series',result)
            with self.assertRaisesRegex(ValueError,'do not match'):
                verified_wds_status(state,False,'0'*64,r['metadata_sha256'])

if __name__=='__main__': unittest.main()
