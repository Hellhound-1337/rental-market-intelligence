import csv
from html import unescape
from io import StringIO
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qs,urlsplit
import unittest
from unittest.mock import patch

from market.provider_contracts import (ContractChanged, FIXTURE_VINTAGE, fixture_bytes,
                                       fictional_contract, audit, compact_receipt, page)
from market.providers import Source, SOURCES, zori_normalize
from market.public_providers import install
from market.workspace import document, workspace
from test_public_providers import enc, wds_fixture

class CrossProviderContracts(unittest.TestCase):
    def test_accepted_zillow_shape_national_refused_metro_pair_compatible(self):
        raw=fixture_bytes()
        sig,panels=zori_normalize(raw,{'9001','9002','9003'},FIXTURE_VINTAGE)
        archived={'series':panels,'snapshot_sha256':sig}
        def fixture_loader(_):
            # Isolated authored format test; do not open the real provider or any state file.
            return {**archived}
        with patch.dict(SOURCES,{'zillow-zori':Source(SOURCES['zillow-zori'].info,fixture_loader)}):
            chosen=workspace('zillow-zori',None,['9002','9003'])
            self.assertEqual([s['source_measure'] for s in chosen['series']],['zori-repeat-rent-asking']*2)
            with self.assertRaisesRegex(ValueError,'national and metropolitan'):
                workspace('zillow-zori',None,['9001','9002'])
        self.assertIsNone(fictional_contract('9002')['publication'])

    def test_independent_fixture_cadence_coverage_and_cross_source_refusal(self):
        meta,vectors=wds_fixture()
        raw=fixture_bytes()
        rows={x['RegionID']:x for x in csv.DictReader(StringIO(raw.decode()))}
        for name in ('9002','9003'):
            independently_seen=sum(bool(v) for k,v in rows[name].items() if k.startswith('20'))
            self.assertEqual(fictional_contract(name)['observed'],independently_seen)
        with tempfile.TemporaryDirectory() as d:
            state=Path(d);install('statcan-wds',state,enc(vectors),'2025-01-01',enc(meta))
            asking=audit(state,'200','9002')
            paid=audit(state,'202','9003')
            self.assertEqual(asking['wds']['measure'],'average-asking')
            self.assertEqual(paid['wds']['measure'],'average-paid')
            for report in (asking,paid):
                self.assertIsNone(report['numeric_comparison'])
                self.assertEqual(report['fixture']['sample_kind'],'fictional, format only')
                self.assertEqual(report['wds']['observed'],2)  # One explicit E and one absent quarter.
                self.assertEqual({r['field'] for r in report['checks'] if r['matches']},{'Rent unit'})
            self.assertNotEqual(asking['contract_sha256'],paid['contract_sha256'])

    def test_both_slot_bookmarks_fail_when_vintage_same_but_inputs_or_fixture_change(self):
        m,v=wds_fixture()
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            install('statcan-wds',state,enc(v),'2025-01-01',enc(m))
            older=(state/'statcan-wds.snapshot').read_bytes()
            (state/'statcan-wds.previous.snapshot').write_bytes(older)
            v[0]['object']['vectorDataPoint'][0]['value']+=10
            install('statcan-wds',state,enc(v),'2025-01-01',enc(m))
            for prior in (False,True):
                r=audit(state,'200','9002',prior)
                receipt=compact_receipt(r,prior)
                self.assertIsNone(receipt['numeric_comparison'])
                self.assertNotIn('checks',receipt)
                initial={'provider':['compatibility'],'wds':['200'],'fixture':['9002']}
                if prior:initial['previous']=['1']
                html=page(document,state,initial)
                link=unescape(re.search(r'href="([^"]+)">Bookmark exact provider audit',html)[1])
                params=parse_qs(urlsplit(link).query)
                self.assertIn('Exact audit receipt verified',page(document,state,params))
                self.assertEqual(params.get('previous')==['1'],prior)
                self.assertEqual(audit(state,'200','9002',prior,r['contract_sha256']),r)
                with self.assertRaises(ContractChanged):
                    audit(state,'200','9002',not prior,r['contract_sha256'])
                with self.assertRaises(ContractChanged):
                    page(document,state,{**params,'fixture':['9003']})

if __name__=='__main__': unittest.main()
