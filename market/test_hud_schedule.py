import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from market import hud_schedule as h

class HudSchedule(unittest.TestCase):
    def test_exact_import_refresh_and_bookmark(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            self.assertEqual(h.run('import',root,h.FIXTURE)['state'],'stored')
            self.assertEqual(h.run('refresh',root,h.FIXTURE)['state'],'unchanged')
            self.assertEqual(h.run('verify',root)['sha256'],h.EXPECTED)
            body=h.page(lambda b,_: b,'provider=hud-schedule&edition=local&bedrooms=2',root)
            for word in ('USD 1,852','USD 1,573','MSA','HMFA','#page=45','#page=46'):
                self.assertIn(word,body)
            self.assertNotIn('USD 2,760',body)
            changed=root/'changed.csv'
            changed.write_bytes(h.FIXTURE.read_bytes().replace(b'1852',b'1853'))
            with self.assertRaises(ValueError):
                h.run('refresh',root,changed)
            self.assertEqual(h.run('verify',root)['sha256'],h.EXPECTED)

    def test_no_fallback_or_cross_basis_controls(self):
        for query in ('edition=local','bedrooms=5','bedrooms=2&bedrooms=3','provider=hud-schedule&compare=Canada'):
            with self.assertRaises(ValueError):
                h.page(lambda b,_:b,query,None)
