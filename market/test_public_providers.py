import csv
import json
from pathlib import Path
import tempfile
import unittest

from market.public_providers import acs, hud, install, load_provider, wds
from market.workspace import workspace, export_csv, page


def enc(x):return json.dumps(x).encode()


def wds_fixture():
    dimensions=[dict(dimensionPositionId=i,dimensionNameEn=name,
                     member=[dict(memberId=k,memberNameEn=v) for k,v in pairs])
                for i,name,pairs in [
                    (1,'Geography',[(1,'Fictional Harbour'),(2,'Fictional Valley')]),
                    (2,'Rental unit type',[(3,'Apartment - 2 bedrooms')]),
                    (3,'Estimates',[(1,'Average asking rent'),(2,'Average paid rent')])]]
    meta=[{'status':'SUCCESS','object':dict(responseStatusCode=0,productId="46100092",frequencyCode=9,
            cubeStartDate='2024-01-01',cubeEndDate='2024-10-01',releaseTime='2025-01-01T08:30',
            issueDate='2025-01-01',dimension=dimensions)}]
    vectors=[]
    for i,coords in enumerate(((1,3,1),(2,3,1),(1,3,2)),200):
        points=[]
        for j,month in enumerate((1,4,10)):
            ref=f'2024-{month:02}-01'
            points.append(dict(refPer=ref,refPerRaw=ref,value=1000+i+j*25,frequencyCode=9,scalarFactorCode=0,
                               releaseTime='2025-01-01T08:30',securityLevelCode=0,symbolCode=0,statusCode=7 if j==1 else 0))
        vectors.append({'status':'SUCCESS','object':dict(responseStatusCode=0,productId=46100092,vectorId=i,
                         coordinate='.'.join(map(str,coords+(0,)*7)),vectorDataPoint=points)})
    return meta,vectors


class TestProviders(unittest.TestCase):
    def test_wds_caution_and_gap(self):
        m,v=wds_fixture();s=wds(enc(v),enc(m))['series'][0]
        self.assertEqual(dict(s['points'])['2024Q2'],1225)
        self.assertIsNone(dict(s['replay_points'])['2024Q2'])
        self.assertIsNone(dict(s['points'])['2024Q3'])
        self.assertEqual(s['details']['2024Q2']['status_code'],7)
        v[0]['object']['vectorDataPoint'][0]['securityLevelCode']=1
        with self.assertRaisesRegex(ValueError,'Non-public'):
            wds(enc(v),enc(m))

    def test_wds_mismatched_vintage_refused(self):
        m,v=wds_fixture()
        v[0]['object']['vectorDataPoint'][0]['releaseTime']='2025-01-02T08:30'
        with self.assertRaisesRegex(ValueError,'after'):
            wds(enc(v),enc(m))

    def test_wds_cache_guard_and_measure_separation(self):
        m,v=wds_fixture()
        with tempfile.TemporaryDirectory() as root:
            root=Path(root)
            install('statcan-wds',root,enc(v),'2025-01-01',enc(m))
            r=workspace('statcan-wds',root,['200','201'])
            self.assertIn('Use with caution',page(r))
            self.assertIn('Use with caution',export_csv(r))
            with self.assertRaisesRegex(ValueError,'same estimate type'):
                workspace('statcan-wds',root,['200','202'])
            path=root/'statcan-wds.snapshot';before=path.read_bytes()
            with self.assertRaises(ValueError):install('statcan-wds',root,enc([]),'2025-01-01',enc(m))
            self.assertEqual(before,path.read_bytes())
            b=json.loads(before);b['source_sha256']='0'*64;path.write_text(json.dumps(b))
            with self.assertRaisesRegex(ValueError,'fingerprint'):load_provider('statcan-wds',root)

    def test_acs_survey_moe_sentinel_and_header(self):
        header=['NAME','B25031_004E','B25031_004M','state','county']
        data=[header,['Fiction County','1800','67','48','453'],['Other County','-666666666','-222222222','48','055']]
        rows=acs(enc(data),2024)['series']
        self.assertEqual(rows[0]['points'],[('2024',1800)])
        self.assertEqual(rows[0]['details']['2024']['moe_90_usd'],67)
        self.assertIsNone(rows[1]['points'][0][1])
        self.assertEqual(rows[1]['measure_key'],'gross-rent-acs5')
        with self.assertRaises(ValueError):acs(enc([header+['key'],data[1]+['not-admitted']]),2024)

    def test_hud_docs_shaped_fictional_county(self):
        keys=('Efficiency','One-Bedroom','Two-Bedroom','Three-Bedroom','Four-Bedroom')
        m={'county_name':'Fiction County','town_name':'',
           'year':'2025','basicdata':dict(zip(keys,('810.0','950.0','1200.0','1524.0','1765.0')))}
        r=hud(enc({'data':m}),2025,'1234599999')['series']
        self.assertEqual(r[2]['points'],[('2025',1200)])
        self.assertEqual(r[2]['measure_key'],'policy-benchmark')
        rows=[{'zip_code':'20001',**m['basicdata']},{'zip_code':'MSA level',**m['basicdata']}]
        m.update(basicdata=rows,area_name='Fictionary Area')
        self.assertEqual(len(hud(enc({'data':m}),2025,'METRO10180M10180')['series']),5)
        with self.assertRaises(ValueError):hud(enc({'data':m}),2026,'METRO10180M10180')
        with self.assertRaises(ValueError):hud(enc({'data':m,'headers':{}}),2025,'METRO10180M10180')


if __name__=='__main__':unittest.main()
