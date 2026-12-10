import calendar, csv, io, json, subprocess, sys, tempfile, unittest
from pathlib import Path

from market.analysis import scores
from market.providers import import_zori, zori_normalize
from market.workspace import export_csv, page, workspace


def fixture(name='Austin Fiction, TX'):
    buf=io.StringIO(newline='')
    w=csv.writer(buf)
    months=[(2020+i//12,i%12+1) for i in range(48)]
    dates=[f'{y}-{m:02d}-{calendar.monthrange(y,m)[1]}' for y,m in months]
    w.writerow(['RegionID','SizeRank','RegionName','RegionType','StateName',*dates])
    w.writerow(['001','1',name,'msa','TX',*[1000+5*i for i in range(48)]])
    w.writerow(['002','2','Elsewhere','msa','TX','',*[900+3*i for i in range(47)]])
    return buf.getvalue().encode()


class TestMarket(unittest.TestCase):
    def test_ca_archive_distinct_scopes(self):
        r=workspace('statcan-archive',None,['toronto/apartment-2br','toronto/room'],'2025Q1','2025Q1')
        self.assertEqual([x['points'] for x in r['series']],[[('2025Q1',2690)],[('2025Q1',840)]])
        self.assertEqual(r['descriptor']['unit'],'CAD/month')
        self.assertNotIn('Zillow Group', export_csv(r))
        with self.assertRaises(ValueError): workspace('statcan-archive',None,['001'])
        with self.assertRaises(ValueError): workspace('statcan-archive',None,start='2025-01')

    def test_monthly_schema_and_nullable(self):
        _,s=zori_normalize(fixture(),{'001','002'},'2024-01-01')
        self.assertEqual(s[0]['id'],'001')
        self.assertEqual(s[1]['points'][0],('2020-01',None))
        for raw in (fixture().replace(b'2020-01-31',b'2020-01-01'),
                    fixture().replace(b'2020-02-29',b'2020-03-31'),
                    fixture().replace(b'001,1',b'002,1')):
            with self.assertRaises(ValueError): zori_normalize(raw,{'001','002'},'2024-01-01')

    def test_calendar_eval_and_no_future_tuning(self):
        pts=[(str(i),1000+5*i) for i in range(48)]
        a=scores(pts,12)
        b=scores(pts[:-1]+[('47',99999)],12)
        self.assertEqual(a['selected'],'local_trend')
        self.assertEqual(a['models']['local_trend']['mae'],0)
        self.assertEqual(a['holdout_n'],12)
        self.assertEqual(a['radius'],b['radius'])
        self.assertEqual(a['selected'],b['selected'])
        self.assertGreater(b['models']['local_trend']['mae'],8000)
        self.assertNotIn('models',scores(pts[:13],12))

    def test_private_snapshot_atomic_reset_and_escape(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            f=root/'input.csv';f.write_bytes(fixture('=<script>'))
            state=root/'cache'; import_zori(state,f,{'001'},'2024-01-01')
            snapshot=state/'zillow-zori.snapshot'; before=snapshot.read_bytes()
            f.write_bytes(b'not a csv')
            with self.assertRaises(ValueError): import_zori(state,f,{'001'},'2024-01-01')
            self.assertEqual(snapshot.read_bytes(),before)
            r=workspace('zillow-zori',state)
            self.assertEqual(r['descriptor']['unit'],'USD/month')
            self.assertIn('&lt;script&gt;',page(r))
            self.assertIn("'=<script>", export_csv(r))
            self.assertIn('Data Provided by Zillow Group',page(r))
            obj=json.loads(before);obj['sha256']='0'*64
            snapshot.write_text(json.dumps(obj))
            with self.assertRaisesRegex(ValueError,'fingerprint'): workspace('zillow-zori',state)

    def test_primary_cli(self):
        r=subprocess.run([sys.executable,'-B','f02.py','market','--start','2025Q1','--end','2025Q1'],
                         text=True,capture_output=True,check=True)
        self.assertEqual(json.loads(r.stdout)['series'][0]['points'],[['2025Q1',2690]])
        bad=subprocess.run([sys.executable,'-B','f02.py','market','--provider','zillow-zori'],
                         text=True,capture_output=True)
        self.assertEqual(bad.returncode,2); self.assertIn('--private-output',bad.stderr)


if __name__=='__main__':
    unittest.main()
