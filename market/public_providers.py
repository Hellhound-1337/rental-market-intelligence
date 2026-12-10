"""Strict offline parsing for bounded official USD/CAD aggregate response files."""
from __future__ import annotations
import base64
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

WDS_CUBE='46100092'
WDS_TABLE='https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=4610009201'
WDS_GUIDE='https://www.statcan.gc.ca/en/developers/wds/user-guide'
ACS_DOC='https://api.census.gov/data/2024/acs/acs5/groups/B25031.html'
HUD_DOC='https://www.huduser.gov/portal/dataset/fmr-api.html'
PROVIDERS=('statcan-wds','acs-gross-rent','hud-fmr')
MAX_INPUT=450000
MAX_STATE=1250000
ACS_BEDS={'001':'all','002':'studio','003':'1-bedroom','004':'2-bedroom','005':'3-bedroom','006':'4-bedroom','007':'5+-bedroom'}
HUD_BEDS={'Efficiency':'studio','One-Bedroom':'1-bedroom','Two-Bedroom':'2-bedroom','Three-Bedroom':'3-bedroom','Four-Bedroom':'4-bedroom'}
WDS_ACCEPTED=(0,3,4,5,6,7)


def exact_date(x):
    if not isinstance(x,str) or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}',x):
        raise ValueError('Use an exact ISO date')
    return date.fromisoformat(x)


def wds_stamp(x):
    if not isinstance(x,str) or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}',x):
        raise ValueError('Unexpected WDS release time encoding')
    return datetime.fromisoformat(x)


def bounded(path,limit=MAX_INPUT):
    if not path.is_file() or path.is_symlink():
        raise ValueError('Use a regular, authorized input file')
    with path.open('rb') as f: b=f.read(limit+1)
    if not 0<len(b)<=limit:
        raise ValueError('Input missing or above byte limit')
    return b


def read_json(b):
    if not 0<len(b)<=MAX_INPUT:
        raise ValueError('Input missing or above JSON byte limit')
    def unique(fields):
        out={}
        for k,v in fields:
            if k in out:raise ValueError('Duplicate JSON key')
            out[k]=v
        return out
    def nope(_): raise ValueError('Non-finite JSON constant')
    return json.loads(b.decode('utf-8-sig'),object_pairs_hook=unique,parse_constant=nope)


def decimal_amount(value,zero=False):
    if type(value) not in (int,float,str) or (type(value)==str and not re.fullmatch(r'\d{1,7}(?:\.\d{1,6})?',value)):
        raise ValueError('Expected a bounded decimal amount')
    try:z=Decimal(str(value))
    except InvalidOperation:raise ValueError('Invalid amount') from None
    if not z.is_finite() or z>1_000_000 or z<0 or (z==0 and not zero):
        raise ValueError('Amount outside plausible import scope')
    return float(z)


def text_label(s):
    if not isinstance(s,str) or not 1<=len(s.strip())<=250 or any(ord(c)<32 for c in s):
        raise ValueError('Invalid source geography or series label')
    return s.strip()


def wds_entries(body,many=True):
    if not isinstance(body,list) or not 1<=len(body)<=(8 if many else 1):
        raise ValueError('Expected a bounded Statistics Canada WDS response array')
    for block in body:
        if not isinstance(block,dict) or block.get('status')!='SUCCESS' or not isinstance(block.get('object'),dict):
            raise ValueError('WDS response does not report SUCCESS')
        obj=block['object']
        if obj.get('responseStatusCode')!=0 or str(obj.get('productId'))!=WDS_CUBE:
            raise ValueError('Unexpected WDS response code or cube')
        yield obj


def wds_metadata(raw):
    m,=wds_entries(read_json(raw),False)
    if m['frequencyCode']!=9:
        raise ValueError('Expected a quarterly cube')
    release=wds_stamp(m['releaseTime'])
    issue=exact_date(m['issueDate'])
    begin,end=map(exact_date,(m['cubeStartDate'],m['cubeEndDate']))
    if not begin<=end<=release.date() or issue>release.date():
        raise ValueError('Invalid WDS cube metadata chronology')
    dims={}
    for d in m['dimension']:
        dim=d['dimensionPositionId']
        if dim in dims or not 1<=len(d['member'])<=100:
            raise ValueError('Duplicate/invalid WDS dimension')
        opts={}
        for x in d['member']:
            mem=x['memberId']
            if type(mem) is not int or mem in opts or mem<=0:
                raise ValueError('Invalid WDS member identifier')
            opts[mem]=text_label(x['memberNameEn'])
        dims[dim]=(d['dimensionNameEn'],opts)
    if set(dims)!={1,2,3} or tuple(dims[i][0] for i in (1,2,3))!=('Geography','Rental unit type','Estimates'):
        raise ValueError('Expected the documented geography/unit/estimate cube')
    if dims[3][1]!={1:'Average asking rent',2:'Average paid rent'}:
        raise ValueError('Measure identifiers changed; review current provenance')
    return m,release,begin,end,{i:x[1] for i,x in dims.items()}


def qidx(d):
    if d.day!=1 or d.month not in (1,4,7,10):
        raise ValueError('Expected the first day of a calendar quarter')
    return d.year*4+(d.month-1)//3


def qcode(i):
    return f'{i//4}Q{i%4+1}'


def wds(raw,mraw):
    if mraw is None:
        raise ValueError('WDS vector import requires matching cube metadata JSON')
    meta,release,begin,end,dims=wds_metadata(mraw)
    series=[]
    known=set(); known_coords=set()
    for obj in wds_entries(read_json(raw)):
        coord=obj['coordinate'];parts=coord.split('.')
        if len(parts)!=10 or any(x!='0' for x in parts[3:]) or any(not re.fullmatch(r'[1-9]\d{0,2}',x) for x in parts[:3]):
            raise ValueError('Unsupported WDS coordinate')
        g,d,m=map(int,parts[:3])
        if g not in dims[1] or d not in dims[2] or m not in dims[3]:
            raise ValueError('Series identity missing from matching WDS metadata')
        vec=obj['vectorId']
        if type(vec) is not int or not 1<=vec<=9999999999 or vec in known or coord in known_coords:
            raise ValueError('Duplicate or invalid WDS vector')
        known.add(vec);known_coords.add(coord)
        observed={}
        rr=obj['vectorDataPoint']
        if not isinstance(rr,list) or not 1<=len(rr)<=40:
            raise ValueError('Expected 1–40 quarterly points per series')
        for p in rr:
            day=exact_date(p['refPer'])
            n=qidx(day)
            if p.get('refPerRaw') not in (None,'',p['refPer']) or p.get('refPer2') or p.get('refPerRaw2'):
                raise ValueError('RefPer fields do not match simple quarterly period')
            if n in observed or not begin<=day<=end:
                raise ValueError('Duplicate or out-of-range WDS observation')
            if p['frequencyCode']!=9 or p['scalarFactorCode']!=0:
                raise ValueError('Unexpected frequency or scale for rent in CAD/month')
            st,sy,security=(p[k] for k in ('statusCode','symbolCode','securityLevelCode'))
            if any(type(v) is not int or not 0<=v<=50 for v in (st,sy,security)):
                raise ValueError('Invalid WDS quality/security code')
            if security and p.get('value') is not None:
                raise ValueError('Non-public WDS values are not admitted')
            point_release=wds_stamp(p['releaseTime'])
            if not day<=point_release.date() or point_release>release:
                raise ValueError('Data point is after its matched cube metadata release')
            visible=not security and sy==0 and st in WDS_ACCEPTED and p.get('value') is not None
            val=decimal_amount(p['value']) if visible else None
            observed[n]=(val,{'period':qcode(n),'release_time_source':p['releaseTime'],
                              'status_code':st,'symbol_code':sy,'security_level_code':security,
                              'status':'Use with caution (E); display only, excluded from replay' if st==7 and visible else
                              'Published' if visible else 'Not admitted, unavailable, or suppressed'})
        lo,hi=min(observed),max(observed)
        if hi-lo>=40:
            raise ValueError('WDS series period range exceeds bound')
        expanded=[(qcode(i),*observed.get(i,(None,{'period':qcode(i),'status':'Not returned'}))) for i in range(lo,hi+1)]
        series.append({'id':str(vec),'name':f'{dims[1][g]} / {dims[2][d]} / {dims[3][m]}','category':dims[2][d],
                       'measure_key':'average-asking' if m==1 else 'average-paid',
                       'comparison_key':f'wds-{m}-{d}','coordinate':coord,
                       'points':[(q,v) for q,v,_ in expanded],
                       'replay_points':[(q,v if flags.get('status_code')!=7 else None) for q,v,flags in expanded],
                       'details':{q:flags for q,_,flags in expanded}})
    return {'publication_date':release.date().isoformat(),'publisher_release_time':meta['releaseTime'],
            'publisher_time_basis':'Statistics Canada source clock, no local timezone conversion applied',
            'metadata_sha256':hashlib.sha256(mraw).hexdigest(),'vintage_scope':'Current-vintage WDS response, not a historical as-of reconstruction',
            'caution':'Experimental estimates. Asking and paid rents are separate indicators. WDS flags are retained; E values are excluded from replay. '
                      'Only same estimate and rental type are comparable here; never pool with the June 2025 separate chart archive.',
            'series':sorted(series,key=lambda s:(s['measure_key'],s['name']))}


def public_year(x):
    if type(x) is not int or not 2010<=x<=2099:
        raise ValueError('Specify a valid reporting year')
    return str(x)


def acs_amount(v,zero=False):
    if v is None or v in ('', 'null'):
        return None
    if not isinstance(v,str) or not re.fullmatch(r'-?\d{1,12}',v):
        raise ValueError('Unexpected ACS integer encoded field')
    if v in ('-222222222','-333333333','-555555555','-666666666','-888888888','-999999999'):
        return None
    return decimal_amount(v,zero)


def acs(raw,year):
    y=public_year(year)
    b=read_json(raw)
    if not isinstance(b,list) or not 2<=len(b)<=41 or not isinstance(b[0],list):
        raise ValueError('Expected county-level Census ACS API JSON header and rows')
    h=b[0]
    optional={f'B25031_{code}{k}' for code in ACS_BEDS for k in ('E','M','EA','MA')}
    required={'NAME','state','county'}
    if len(h)!=len(set(h)) or not required<=set(h) or not set(h)<=required|optional:
        raise ValueError('Unsupported Census schema or unexpected extra fields')
    beds=[k for k in ACS_BEDS if f'B25031_{k}E' in h and f'B25031_{k}M' in h]
    if not beds or any(f'B25031_{k}E' in h or f'B25031_{k}M' in h
                       for k in set(ACS_BEDS)-set(beds)):
        raise ValueError('Each imported ACS bedroom category requires E and M columns')
    out=[];seen=set()
    for row in b[1:]:
        if not isinstance(row,list) or len(row)!=len(h):
            raise ValueError('Unexpected Census row shape')
        m=dict(zip(h,row))
        if not re.fullmatch(r'\d\d',m['state']) or not re.fullmatch(r'\d\d\d',m['county']):
            raise ValueError('Expected county state/county FIPS')
        fips=m['state']+m['county']
        if fips in seen:
            raise ValueError('Duplicate ACS geography')
        seen.add(fips)
        n=text_label(m['NAME'])
        for k in beds:
            pref='B25031_'+k
            v=acs_amount(m[pref+'E'])
            moe=acs_amount(m[pref+'M'],zero=True)
            note=lambda s:text_label(s) if s else None
            out.append({'id':f'{fips}/{k}','name':f'{n} / {ACS_BEDS[k]}','category':ACS_BEDS[k],
                        'measure_key':'gross-rent-acs5','comparison_key':f'acs5-{k}',
                        'points':[(y,v)],'details':{y:{'period':y,'moe_90_usd':moe,
                          'estimate_annotation':note(m.get(pref+'EA')),'moe_annotation':note(m.get(pref+'MA')),
                          'status':'Unavailable or Census sentinel' if v is None else 'Published aggregate estimate'}}})
    return {'publication_date':None,'vintage_scope':'operator-declared ACS end-year; publication not verified',
            'caution':'Median gross rent, not asking rent. Five-year estimates overlap. MOE remains separate; no monthly replay or forecast.',
            'series':out}


def hud(raw,year,entity):
    y=public_year(year)
    if not isinstance(entity,str) or not re.fullmatch(r'(?:\d{10}|METRO\d{5}[MN]\d{5})',entity):
        raise ValueError('Provide the documented HUD county/metro entity identifier')
    d=read_json(raw)
    if not isinstance(d,dict) or set(d)!={'data'} or not isinstance(d['data'],dict):
        raise ValueError('Expected a HUD FMR data object only; do not supply request headers or credentials')
    m=d['data']
    allowed={'county_name','counties_msa','town_name','metro_status','metro_name','area_name','smallarea_status','basicdata','year'}
    if not set(m)<=allowed or str(m.get('year'))!=y:
        raise ValueError('Unexpected HUD response shape or year')
    rows=m['basicdata']
    if isinstance(rows,list):
        if not 1<=len(rows)<=400:
            raise ValueError('Small-area data exceed bound')
        for p in rows:
            if not isinstance(p,dict) or set(p)!=(set(HUD_BEDS)|{'zip_code'}):
                raise ValueError('Unexpected HUD small-area row')
        major=[p for p in rows if p['zip_code']=='MSA level']
        if len(major)!=1:
            raise ValueError('Exactly one explicit MSA-level aggregate required; ZIP rates are not imported')
        row={k:major[0][k] for k in HUD_BEDS}
        if not entity.startswith('METRO') or not m.get('area_name'):
            raise ValueError('MSA level import requires documented metro entity and response area name')
        name=text_label(m['area_name'])
    elif isinstance(rows,dict) and set(rows)==set(HUD_BEDS):
        row=rows
        label=m.get('area_name') if entity.startswith('METRO') else m.get('town_name') or m.get('county_name')
        name=text_label(label)
    else:
        raise ValueError('Expected explicit HUD bedroom benchmark fields')
    return {'publication_date':None,'vintage_scope':'operator-declared HUD benchmark FY; publication not verified',
            'caution':'HUD Fair Market Rent is an annual policy benchmark, not observed market asking or paid rent. '
                      'Entity identifier is operator supplied; compare same bedroom tier only if geography grain is equivalent.',
            'series':[{'id':f'{entity}/{bed}','name':f'{name} / {bed}','category':bed,
                       'measure_key':'policy-benchmark','comparison_key':f'hud-fmr-{bed}',
                       'points':[(y,decimal_amount(v))],
                       'details':{y:{'period':y,'status':'Policy benchmark','entity_attested':False}}}
                      for k,v in row.items() for bed in (HUD_BEDS[k],)]}


def parse(provider,content,meta=None,year=None,entity=None):
    if provider=='statcan-wds':return wds(content,meta)
    if provider=='acs-gross-rent':return acs(content,year)
    if provider=='hud-fmr':return hud(content,year,entity)
    raise ValueError('Unsupported public snapshot provider')


def install(provider,state,content,operator_date,meta=None,year=None,entity=None):
    stamp=exact_date(operator_date)
    now=datetime.now(timezone.utc)
    if stamp>now.date():
        raise ValueError('Acquisition date may not be in the future')
    p=parse(provider,content,meta,year,entity)
    pub=p.get('publication_date')
    if pub and exact_date(pub)>stamp:
        raise ValueError('Claimed acquisition predates official cube release')
    fingerprint=hashlib.sha256(content).hexdigest()
    meta_hash=hashlib.sha256(meta).hexdigest() if meta is not None else None
    entry={'schema':'f02.public-provider.v1','provider':provider,'source_sha256':fingerprint,
           'metadata_sha256':meta_hash,'acquisition_date_declared':operator_date,'last_success':now.isoformat(),
           'year':year,'entity':entity,'content':base64.b64encode(content).decode(),
           'metadata':base64.b64encode(meta).decode() if meta is not None else None}
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    dest=state/(provider+'.snapshot')
    fd,temp=tempfile.mkstemp(prefix='.install-',dir=state)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(entry,f,separators=(',',':'));f.flush();os.fsync(f.fileno())
        os.replace(temp,dest)
    finally:
        if os.path.exists(temp):os.unlink(temp)
    return {'provider':provider,'source_sha256':fingerprint,'metadata_sha256':meta_hash,
            'series_count':len(p['series']),'last_success':now.isoformat(),'selected_points':sum(len(x['points']) for x in p['series']),
            'acquisition_date_declared':operator_date}


def load_provider(provider,state,previous=False):
    if state is None:raise ValueError('Set a private state directory and import this provider first')
    if previous and provider!='statcan-wds':raise ValueError('Previous snapshot is only supported in WDS')
    b=bounded(state/(provider+('.previous.snapshot' if previous else '.snapshot')),MAX_STATE)
    entry=json.loads(b)
    if entry.get('schema')!='f02.public-provider.v1' or entry['provider']!=provider:
        raise ValueError('Snapshot schema/provider mismatch')
    raw=base64.b64decode(entry['content'],validate=True)
    meta=base64.b64decode(entry['metadata'],validate=True) if entry['metadata'] is not None else None
    if (hashlib.sha256(raw).hexdigest()!=entry['source_sha256'] or
        (hashlib.sha256(meta).hexdigest() if meta is not None else None)!=entry['metadata_sha256']):
        raise ValueError('Snapshot fingerprint mismatch')
    src=parse(provider,raw,meta,entry['year'],entry['entity'])
    last=datetime.fromisoformat(entry['last_success'])
    if last.tzinfo is None:
        raise ValueError('Missing snapshot UTC timezone')
    age=(datetime.now(timezone.utc)-last).days
    return {**src,'snapshot_sha256':entry['source_sha256'],'operator_vintage':entry['acquisition_date_declared'],
            'last_success':last.isoformat(),'freshness':('Local snapshot older than four months' if age>120 else
            'Local verified import; consult publisher release date and period'), 'network_claim':'Local response import, no live API query by the application'}
