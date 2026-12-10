"""Consent-triggered refresh for a fixed public Statistics Canada research profile."""
from __future__ import annotations
from datetime import datetime,timezone
import fcntl
import hashlib
import json
import os
import tempfile
import time
from urllib.error import HTTPError,URLError
from urllib.request import Request, HTTPRedirectHandler, build_opener

from market import public_providers as public

HOST='https://www150.statcan.gc.ca/t1/wds/rest/'
META='getCubeMetadata'
DATA='getDataFromCubePidCoordAndLatestNPeriods'
# Names are independently matched with the cube; no automatic member remapping allowed.
PROFILE={
    2:'Halifax, Census metropolitan area (CMA)',
    7:'Montréal, Census metropolitan area (CMA)',
    23:'Ottawa - Gatineau (Ontario part), Census metropolitan area (CMA)',
    27:'Toronto, Census metropolitan area (CMA)',
    32:'Calgary, Census metropolitan area (CMA)',
    33:'Edmonton, Census metropolitan area (CMA)',
    41:'Vancouver, Census metropolitan area (CMA)',
}
PERIODS=30
COORDINATES={f'{g}.3.1.0.0.0.0.0.0.0' for g in PROFILE}|{'27.3.2.0.0.0.0.0.0.0'}
REQUEST_INTERVAL_SECONDS=3600
RECEIPT='statcan-wds.refresh.json'


class Refused(ValueError):
    def __init__(self,message,kind='network_error'):
        super().__init__(message)
        self.kind=kind


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*_args,**_kwargs):
        raise Refused('Unexpected redirect from WDS; previous snapshot retained','unexpected_redirect')


def request(method,body):
    if method not in {META,DATA}:
        raise Refused('WDS method is not allowlisted','invalid_request')
    req=Request(HOST+method,data=json.dumps(body,separators=(',',':')).encode(),
                headers={'Content-Type':'application/json','Accept':'application/json',
                         'User-Agent':'F02-RentalMarketResearch/0.8.1'},method='POST')
    try:
        with build_opener(NoRedirect).open(req,timeout=7) as r:
            if r.status!=200 or r.headers.get_content_type() not in ('application/json','application/hal+json'):
                raise Refused('WDS HTTP or content type was unexpected; previous snapshot retained','invalid_response')
            length=r.headers.get('Content-Length')
            if length and (not length.isdecimal() or int(length)>public.MAX_INPUT):
                raise Refused('WDS response exceeds byte limit','invalid_response')
            deadline=time.monotonic()+9
            payload=bytearray()
            while len(payload)<=public.MAX_INPUT and time.monotonic()<deadline:
                chunk=r.read1(min(16384,public.MAX_INPUT+1-len(payload)))
                if not chunk:
                    if not payload or (length is not None and len(payload)!=int(length)):
                        raise Refused('WDS response was empty or incomplete','invalid_response')
                    return bytes(payload)
                payload.extend(chunk)
            raise Refused('WDS response exceeded the byte or time limit','invalid_response')
    except HTTPError as e:
        if e.code in (401,403):
            raise Refused(f'WDS access declined (HTTP {e.code}); further live refresh is suspended','access_denied') from None
        if e.code==429:
            raise Refused('WDS requested rate limiting (HTTP 429); retry no sooner than local cooldown','rate_limited') from None
        raise Refused(f'WDS returned HTTP {e.code}; previous snapshot retained','http_error') from None
    except (URLError,TimeoutError,OSError):
        raise Refused('WDS could not be reached; previous snapshot retained','network_error') from None


def atomic(path,data):
    fd,tmp=tempfile.mkstemp(prefix='.refresh-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def status(state):
    if state is None:return None
    path=state/RECEIPT
    if not path.exists():return None
    b=public.bounded(path,16_384)
    answer=json.loads(b)
    if not isinstance(answer,dict) or answer.get('schema')!='f02.wds-refresh.v1':
        raise ValueError('WDS refresh receipt is invalid')
    return answer


def refresh(state,fetch=request,now=None):
    """Exactly two bounded public read requests, one validation/promotion, no autonomous retries."""
    if state is None:
        raise Refused('Select a private state directory before requesting refresh','missing_state')
    now=now or datetime.now(timezone.utc)
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    lock_path=state/'statcan-wds.refresh.lock'
    fd=os.open(lock_path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise Refused('A WDS refresh is already running; use the local snapshot','in_progress') from None
        last=status(state)
        if last:
            if last['state']=='access_denied':
                raise Refused('WDS refresh is suspended after access denial. Local imports and last-known-good cache remain available.','access_denied')
            elapsed=(now-datetime.fromisoformat(last['attempt_utc'])).total_seconds()
            min_seconds=14400 if last['state']=='rate_limited' else REQUEST_INTERVAL_SECONDS
            if elapsed<min_seconds:
                raise Refused('WDS refresh is on cooldown; cached snapshot remains available','cooldown')
        write=lambda data:atomic(state/RECEIPT,json.dumps(data,sort_keys=True).encode())
        audit=lambda s,**fields:{'schema':'f02.wds-refresh.v1','state':s,'attempt_utc':now.isoformat(),
                                    'requested_series':len(COORDINATES),'periods_per_series':PERIODS,**fields}
        write(audit('started'))
        try:
            metadata=fetch(META,[{'productId':46100092}])
            _raw,release,_a,_b,dimensions=public.wds_metadata(metadata)
            if dimensions[2].get(3)!='Apartment - 2 bedrooms' or any(dimensions[1].get(g)!=name for g,name in PROFILE.items()):
                raise Refused('WDS profile names changed; requires source review, not an automatic remap','profile_changed')
            content=fetch(DATA,[{'productId':46100092,'coordinate':c,'latestN':PERIODS} for c in sorted(COORDINATES)])
            response=public.wds(content,metadata)
            seen={s['coordinate'] for s in response['series']}
            if seen!=COORDINATES:
                raise Refused('WDS omitted or changed a requested series; previous snapshot retained','incomplete_batch')
            if any(sum(x is not None for _,x in s['points'])<12 for s in response['series']):
                raise Refused('Too few usable responses for this official profile; previous snapshot retained','incomplete_batch')
            # Reject entirely stale or mixed release batches before any snapshot writes.
            if any(max((p.get('release_time_source','') for p in s['details'].values()),default='')!=release.isoformat(timespec='minutes')
                   for s in response['series']):
                raise Refused('At least one vector has no latest-release point; previous snapshot retained','mixed_vintage')
            p=state/'statcan-wds.snapshot'
            sha=hashlib.sha256(content).hexdigest()
            msha=hashlib.sha256(metadata).hexdigest()
            prev=None
            if p.exists():
                prev=public.load_provider('statcan-wds',state)
                if prev['publisher_release_time']>response['publisher_release_time']:
                    raise Refused('WDS response would roll back the active publisher vintage','rollback_refused')
                if prev['snapshot_sha256']==sha and prev['metadata_sha256']==msha:
                    final=audit('unchanged',snapshot_sha256=sha,metadata_sha256=msha,
                                publisher_release_time=response['publisher_release_time'],series=len(seen))
                    write(final);return final
                atomic(state/'statcan-wds.previous.snapshot',public.bounded(p,public.MAX_STATE))
            result=public.install('statcan-wds',state,content,now.date().isoformat(),metadata)
            final=audit('updated',snapshot_sha256=sha,metadata_sha256=msha,publisher_release_time=response['publisher_release_time'],
                        series=result['series_count'],observations=result['selected_points'],
                        previous_snapshot_sha256=prev['snapshot_sha256'] if prev else None)
            write(final);return final
        except Refused as e:
            write(audit(e.kind,detail=str(e)));raise
        except (ValueError,TypeError,KeyError,AttributeError,OSError,OverflowError):
            write(audit('validation_refused',detail='New source could not be verified; stored active snapshot was not replaced'))
            raise Refused('New source validation failed; stored active snapshot remains available','validation_refused') from None
    finally:
        os.close(fd)
