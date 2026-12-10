import json
import io
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError
from datetime import datetime,timedelta,timezone
from pathlib import Path
import tempfile
import unittest

from market import robust_replay, wds_refresh, public_providers as public
from market.test_public_providers import wds_fixture, enc
from market.workspace import from_view


def fixture(release='2025-06-01T08:30',amount=1000):
    meta,_=wds_fixture()
    d=meta[0]['object'];d['cubeStartDate']='2020-01-01';d['cubeEndDate']='2024-10-01';d['releaseTime']=release
    d['dimension'][0]['member']=[dict(memberId=k,memberNameEn=v) for k,v in wds_refresh.PROFILE.items()]
    vec=[]
    for idx,c in enumerate(sorted(wds_refresh.COORDINATES),1000):
        data=[]
        for i in range(20):
            ref=f'{2020+i//4}-{1+3*(i%4):02}-01'
            data.append(dict(refPer=ref,refPerRaw=ref,value=amount+i,releaseTime=release,frequencyCode=9,scalarFactorCode=0,
                            securityLevelCode=0,symbolCode=0,statusCode=0))
        vec.append(dict(status='SUCCESS',object=dict(responseStatusCode=0,productId=46100092,vectorId=idx,coordinate=c,
                        vectorDataPoint=data)))
    return enc(meta),enc(vec)


class RefreshTests(unittest.TestCase):
    def test_bounded_transport_no_redirect_or_denial_retry(self):
        class Payload(io.BytesIO):
            status=200
            headers=Message()
        Payload.headers['Content-Type']='application/json'
        Payload.headers['Content-Length']='2'
        class Opener:
            def open(self,req,timeout):
                self.req=req; self.timeout=timeout
                return Payload(b'[]')
        opener=Opener()
        with patch('market.wds_refresh.build_opener',return_value=opener) as m:
            self.assertEqual(wds_refresh.request(wds_refresh.META,[{'productId':46100092}]),b'[]')
            self.assertTrue(opener.req.full_url.startswith(wds_refresh.HOST))
            self.assertEqual(opener.req.method,'POST')
            self.assertIsInstance(m.call_args[0][0],type)
        with self.assertRaises(wds_refresh.Refused):wds_refresh.NoRedirect().redirect_request()
        class Denied:
            def open(self,req,timeout):
                raise HTTPError(req.full_url,403,'Denied',{},None)
        with patch('market.wds_refresh.build_opener',return_value=Denied()):
            with self.assertRaisesRegex(wds_refresh.Refused,'HTTP 403'):
                wds_refresh.request(wds_refresh.DATA,[])

    def test_refresh_preserve_rollback_and_cooldown(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            t=datetime(2025,7,1,tzinfo=timezone.utc)
            calls=[]
            m,v=fixture()
            def fetch(method,req):
                calls.append((method,req))
                return m if method==wds_refresh.META else v
            r=wds_refresh.refresh(p,fetch,t)
            self.assertEqual((r['state'],r['series'],r['observations']),('updated',8,160))
            self.assertEqual(len(calls),2)
            self.assertEqual({rt['coordinate'] for rt in calls[1][1]},wds_refresh.COORDINATES)
            p0=public.bounded(p/'statcan-wds.snapshot',public.MAX_STATE)
            with self.assertRaisesRegex(wds_refresh.Refused,'cooldown'):
                wds_refresh.refresh(p,fetch,t+timedelta(minutes=2))
            self.assertEqual(len(calls),2)
            r=wds_refresh.refresh(p,fetch,t+timedelta(hours=2))
            self.assertEqual(r['state'],'unchanged')
            self.assertEqual(public.bounded(p/'statcan-wds.snapshot',public.MAX_STATE),p0)
            self.assertFalse((p/'statcan-wds.previous.snapshot').exists())
            m,v=fixture(release='2025-06-02T08:30',amount=2000)
            r=wds_refresh.refresh(p,fetch,t+timedelta(hours=4))
            self.assertEqual(r['state'],'updated')
            self.assertEqual(public.bounded(p/'statcan-wds.previous.snapshot',public.MAX_STATE),p0)
            self.assertEqual(from_view('provider=statcan-wds&previous=1',p)['snapshot']['publisher_release_time'],'2025-06-01T08:30')

    def test_incomplete_and_access_denial_keep_cache(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);t=datetime(2025,7,1,tzinfo=timezone.utc)
            m,v=fixture()
            wds_refresh.refresh(p,lambda op,_:m if op==wds_refresh.META else v,t)
            kept=public.bounded(p/'statcan-wds.snapshot',public.MAX_STATE)
            def bad(op,_):
                return m if op==wds_refresh.META else enc(json.loads(v)[:2])
            with self.assertRaises(wds_refresh.Refused):wds_refresh.refresh(p,bad,t+timedelta(hours=2))
            self.assertEqual(public.bounded(p/'statcan-wds.snapshot',public.MAX_STATE),kept)
            refused=[]
            def denied(op,_):
                refused.append(op)
                raise wds_refresh.Refused('HTTP 403','access_denied')
            with self.assertRaises(wds_refresh.Refused):wds_refresh.refresh(p,denied,t+timedelta(hours=4))
            with self.assertRaises(wds_refresh.Refused):wds_refresh.refresh(p,denied,t+timedelta(days=4))
            self.assertEqual(refused,[wds_refresh.META])
            self.assertEqual(public.bounded(p/'statcan-wds.snapshot',public.MAX_STATE),kept)


class ReplayTests(unittest.TestCase):
    def test_linear_oracle_and_explicit_support(self):
        data=[(str(i),1000+10*i) for i in range(40)]
        r=robust_replay.evaluate(data,4,2)
        self.assertEqual(r['calibration_n'],8)
        self.assertEqual(r['holdout_n'],6)
        self.assertEqual(r['models']['persistence']['mae'],20)
        self.assertEqual(r['models']['damped_local_trend']['mae'],6)
        self.assertEqual(r['models']['seasonal_naive']['mae'],40)
        self.assertEqual(r['rows'][-1]['through_period'],'37')
        self.assertGreaterEqual(r['fixed_band']['mean_width'],0)

    def test_no_holdout_or_point_leakage(self):
        original=[(str(i),900+9*i) for i in range(42)]
        changed=original.copy();changed[-2]=('40',90000)
        a=robust_replay.evaluate(original,4,4);b=robust_replay.evaluate(changed,4,4)
        self.assertEqual(a['selected'],b['selected'])
        self.assertEqual(a['rows'][-1]['forecasts'],b['rows'][-1]['forecasts'])
        self.assertEqual(a['rows'][-1]['rolling_band'],b['rows'][-1]['rolling_band'])
        original[40]=('40',None)
        c=robust_replay.evaluate(original,4,4)
        self.assertEqual(c['holdout_n'],5)

    def test_sparse_withheld(self):
        pts=[(str(i),123 if i%2 else None) for i in range(30)]
        self.assertIn('Withheld',robust_replay.evaluate(pts,4,1)['status'])


if __name__=='__main__':unittest.main()
