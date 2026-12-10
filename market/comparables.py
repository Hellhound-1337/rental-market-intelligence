"""Local-only, address-free property comparables, never a rent recommendation."""
import csv
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
from html import escape
from io import StringIO
import json
from pathlib import Path
import re
from urllib.parse import urlencode

from .wds_refresh import atomic

VERSION = 'f02-comps-1'
FIELDS = ('listing_id','observed','market','unit','beds','baths','area_m2','currency','period','basis','amount')
OPTIONS = dict(unit=('apartment','house','room'),currency=('USD','CAD'),period=('monthly','nightly'),basis=('asking','paid'))
DEMO = (','.join(FIELDS)+'\n'+ '\n'.join([
    *(f'P{i:02d},2026-10-{i+1:02d},Aster,apartment,2,1,{size},USD,monthly,asking,{rent}'
      for i,(size,rent) in enumerate(zip((80,80,80,80,80,78,82,76,85,81,83,79),
                                        (1400,1500,1600,1700,1800,1460,1710,1560,1790,1640,1760,1650)),1)),
    'P01,2026-10-14,Aster,apartment,2,1,80,USD,monthly,asking,1450',
    'P20,2026-10-13,Aster,apartment,2,1,80,USD,monthly,paid,1160',
    'P21,2026-10-13,Aster,apartment,2,1,80,CAD,monthly,asking,2250',
    'P22,2026-10-13,Aster,apartment,2,1,80,USD,nightly,asking,125',
    'P23,2026-06-01,Aster,apartment,2,1,80,USD,monthly,asking,2000',
    'P24,2026-10-10,Aster,apartment,4,3,164,USD,monthly,asking,2400',
    'P25,2026-10-10,Beryl,apartment,2,1,80,USD,monthly,asking,2375',
    'P26,2026-10-10,Aster,room,2,1,80,USD,monthly,asking,700',
    'P27,2026-11-01,Aster,apartment,2,1,80,USD,monthly,asking,2300',
])+'\n').encode()
DEFAULTS = dict(market='Aster',unit='apartment',beds='2',baths='1',area_m2='80',currency='USD',
                period='monthly',basis='asking',as_of='2026-10-20',days='45')

def digest(raw):
    return sha256(raw).hexdigest()

def encoded(obj):
    return json.dumps(obj,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode()

def day(s):
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',s):
        raise ValueError('Dates must use YYYY-MM-DD')
    d=date.fromisoformat(s)
    if not 1990 <= d.year <= 2090:
        raise ValueError('Dates must be between 1990 and 2090')
    return d

def measure(s,lo,hi,step='0.01'):
    if not re.fullmatch(r'[0-9]{1,7}(?:\.[0-9]{1,2})?',s):
        raise ValueError('Use a bounded nonnegative decimal with at most two decimal places')
    n=Decimal(s)
    if not Decimal(lo)<=n<=Decimal(hi) or n%Decimal(step):
        raise ValueError(f'Value must be {lo}–{hi} in increments of {step}')
    return n

def dimensions(f):
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9 _-]{0,23}',f['market']):
        raise ValueError('Use a short market code only, no address or personal data')
    if any(f[k] not in v for k,v in OPTIONS.items()):
        raise ValueError('Invalid unit, currency, payment basis or period')
    return {**f,'beds':measure(f['beds'],0,8,'1'),'baths':measure(f['baths'],0,8,'0.5'),
            'area_m2':measure(f['area_m2'],8,600)}

def parse(raw):
    if not 0 < len(raw) <= 1_000_000:
        raise ValueError('Input must be 1 byte–1 MB')
    reader=csv.DictReader(StringIO(raw.decode('utf-8-sig'),newline=''),strict=True)
    if tuple(reader.fieldnames or ())!=FIELDS:
        raise ValueError('Use the exact CSV template; no free text or addresses')
    rows, seen = [], set()
    identity={}
    for row in reader:
        if len(rows)>=5000 or None in row or any(v is None or len(v)>32 for v in row.values()):
            raise ValueError('Malformed row or 5,000-row limit exceeded')
        if not re.fullmatch(r'P[0-9]{1,12}',row['listing_id']):
            raise ValueError('Use anonymized study identifiers P followed by digits')
        d=day(row['observed'])
        x=dimensions(row)
        x.update(observed=d,amount=measure(row['amount'],1,1000000))
        # Asking, paid and currency/period are distinct histories. Never cross-retain or blend.
        segment=tuple(x[k] for k in ('listing_id','currency','period','basis'))
        signature=(x['market'],x['unit'])
        if identity.setdefault(segment,signature)!=signature:
            raise ValueError('A listing ID cannot change market or unit within a price series')
        key=(segment,d)
        if key in seen:
            raise ValueError('Duplicate listing, basis, currency, period and observation date')
        seen.add(key); rows.append(x)
    if not rows:
        raise ValueError('CSV has no observations')
    return rows

def quantile(weighted,p):
    stop=sum(w for _,w in weighted)*Decimal(p)
    acc=Decimal(0)
    for y,w in weighted:
        acc+=w
        if acc>=stop:
            return y
    return weighted[-1][0]

def estimate(rows,q,exclude=None):
    day0=day(q['as_of']); t=dimensions(q)
    lookback=int(measure(q['days'],7,180,'1'))
    counts=dict(excluded_target=0,segment_mismatch=0,after_cutoff=0,superseded=0,stale=0,
                dissimilar=0,rank_cap=0,used=0)
    latest={}
    segments=('market','unit','currency','period','basis')
    for r in rows:
        key=r['listing_id']
        if key==exclude: counts['excluded_target']+=1; continue
        if any(r[k]!=t[k] for k in segments): counts['segment_mismatch']+=1; continue
        if r['observed']>day0: counts['after_cutoff']+=1; continue
        if key in latest: counts['superseded']+=1
        if key not in latest or r['observed']>latest[key]['observed']:
            latest[key]=r
    comp=[]
    for key,r in latest.items():
        age=(day0-r['observed']).days
        if age>lookback: counts['stale']+=1; continue
        bed=abs(r['beds']-t['beds']); bath=abs(r['baths']-t['baths'])
        area_delta=abs(r['area_m2']-t['area_m2']); area=area_delta/t['area_m2']
        if bed>1 or bath>1 or area_delta*100>t['area_m2']*25:
            counts['dissimilar']+=1; continue
        # Deterministic decimal arithmetic for distance and weights; the persisted decimal
        # representation has the Python decimal context's default precision.
        cost=bed+bath+4*area+Decimal(age)/lookback
        weight=1/(1+cost)
        comp.append((cost,key,r,weight))
    comp.sort(key=lambda v:(v[0],v[1]))
    counts['rank_cap']=max(0,len(comp)-30)
    comp=comp[:30]; counts['used']=len(comp)
    total=sum((x[3] for x in comp),Decimal(0))
    ess=total**2/sum(x[3]**2 for x in comp) if comp else Decimal(0)
    dates=len({x[2]['observed'] for x in comp})
    why=[]
    if len(comp)<5: why.append('Fewer than five eligible distinct listings')
    if ess<4: why.append('Effective support below four')
    if dates<3: why.append('Observations span fewer than three distinct dates')
    w=sorted((r['amount'],weight) for _,_,r,weight in comp)
    return dict(counts=counts,effective_count=float(round(ess,4)),observed_dates=dates,abstention=why,
        median=None if why else str(quantile(w,'0.5')),
        empirical_middle_80=None if why else [str(quantile(w,p)) for p in ('0.10','0.90')],
        equal_weight_median=None if why else str(quantile(sorted((amount,Decimal(1)) for amount,_ in w),'0.5')),
        comparables=[dict(id=k,observed=r['observed'].isoformat(),amount=str(r['amount']),beds=str(r['beds']),
                          baths=str(r['baths']),area_m2=str(r['area_m2']),weight=float(round(weight/total,6)))
                     for _,k,r,weight in comp])

def evaluate(rows,q):
    # Latest pre-cutoff record per property in the exact price segment; most recent 40 in bounded window.
    cutoff=day(q['as_of'])
    earliest=cutoff-timedelta(days=int(q['days']))
    pool={}
    for r in rows:
        if earliest<=r['observed']<=cutoff and all(r[k]==q[k] for k in ('market','unit','currency','period','basis')):
            id=r['listing_id']
            if id not in pool or pool[id]['observed']<r['observed']: pool[id]=r
    targets=sorted(pool.values(),key=lambda r:(r['observed'],r['listing_id']),reverse=True)[:40]
    common=[]
    for r in targets:
        qt={**q,'as_of':(r['observed']-timedelta(days=1)).isoformat(),
            **{k:str(r[k]) for k in ('beds','baths','area_m2')}}
        if r['observed']<=date(1990,1,1): continue
        y=estimate(rows,qt,exclude=r['listing_id'])
        if y['median'] is not None:
            lo,hi=map(Decimal,y['empirical_middle_80'])
            common.append((abs(r['amount']-Decimal(y['median'])),
                           abs(r['amount']-Decimal(y['equal_weight_median'])),lo<=r['amount']<=hi))
    n=len(common)
    return dict(attempted=len(targets),scored=n,abstained=len(targets)-n,
                median_mae=None if not n else float(round(sum(x[0] for x in common)/n,2)),
                equal_mae=None if not n else float(round(sum(x[1] for x in common)/n,2)),
                range_hits=sum(x[2] for x in common))

def cache(state):
    if state is None: raise ValueError('Use serve --state-dir to register private input or save scenarios')
    p=Path(state)/'comparables'
    p.mkdir(mode=0o700,parents=True,exist_ok=True)
    return p

def verified(path,h,limit):
    with path.open('rb') as f: raw=f.read(limit+1)
    if len(raw)>limit or digest(raw)!=h: raise ValueError('Saved content failed its exact-byte integrity check')
    return raw

def write_once(path,data):
    if path.exists():
        if verified(path,digest(data),len(data))!=data: raise ValueError('Stored bytes changed')
    else:
        atomic(path,data)

def register(state,csv_path,rights):
    if not rights: raise ValueError('Confirm the dataset is anonymized and authorized for private local analysis')
    with csv_path.open('rb') as f: raw=f.read(1_000_001)
    parsed=parse(raw)
    h=digest(raw)
    write_once(cache(state)/f'input-{h}.csv',raw)
    return dict(source=h, observations=len(parsed), distinct=len({r['listing_id'] for r in parsed}),
                browser_path='/?'+urlencode({'provider':'comparables','source':h}),
                note='Private registered input, not a verified listing-feed source; never publish.')

def source_data(state,source):
    if source=='demo': return DEMO
    if not re.fullmatch('[0-9a-f]{64}',source): raise ValueError('Use a registered source fingerprint')
    return verified(cache(state)/f'input-{source}.csv',source,1_000_000)

def run(params,state):
    unknown=set(params)-({'provider','source','saved'}|{k+suffix for k in DEFAULTS for suffix in ('','_b')})
    if unknown or any(len(v)!=1 for v in params.values()): raise ValueError('Unknown or repeated scenario fields')
    val=lambda k,default:params.get(k,[default])[0]
    source=val('source','demo')
    saved=val('saved','')
    if saved:
        if set(params)!={'provider','saved'} or not re.fullmatch('[0-9a-f]{64}',saved):
            raise ValueError('Use an exact saved-scenario link with no overrides')
        record=json.loads(verified(cache(state)/f'view-{saved}.json',saved,200000))
        if record['algorithm']!=VERSION: raise ValueError('Saved scenario algorithm version has changed; original result not silently replaced')
        raw=source_data(state,record['source'])
        if digest(raw)!=record['source_sha256']: raise ValueError('Saved scenario source bytes changed')
        q1,q2=record['a']['query'],record['b']['query']
        candidate=build(record['source'],raw,q1,q2)
        if encoded(candidate)!=encoded(record): raise ValueError('Saved result no longer reproduces exactly')
        return record,saved
    raw=source_data(state,source)
    if source=='demo':
        left=DEFAULTS
        right={**DEFAULTS,'area_m2':'90'}
    else:
        newest=max(parse(raw),key=lambda r:(r['observed'],r['listing_id']))
        left={**DEFAULTS,**{k:str(newest[k]) for k in DEFAULTS if k in newest},
              'as_of':newest['observed'].isoformat()}
        right=left
    q1={k:val(k,v) for k,v in left.items()}
    q2={k:val(k+'_b',v) for k,v in right.items()}
    return build(source,raw,q1,q2),None

def build(source,raw,q1,q2):
    rows=parse(raw)
    panels=[]
    for q in (q1,q2):
        panels.append(dict(query=q,result=estimate(rows,q),replay=evaluate(rows,q)))
    return dict(algorithm=VERSION,source=source,source_sha256=digest(raw),observations=len(rows),
                a=panels[0],b=panels[1])

def save(state,params):
    result,saved=run(params,state)
    if saved: raise ValueError('This scenario is already pinned')
    raw=encoded(result); h=digest(raw)
    write_once(cache(state)/f'view-{h}.json',raw)
    return result,h

def page(document,r,saved,enabled,error=None):
    esc=lambda s:escape(str(s),quote=True)
    r=r or dict(source='demo',a=dict(query=DEFAULTS),b=dict(query=DEFAULTS))
    out=['<section class="card"><h2>Dated property comparables</h2><p>Separate from Zillow and Statistics Canada. '
         'Compare two scenarios against one address-free source snapshot. Asking and paid observations never mix. '
         'Not an appraisal, realised-revenue forecast, rent recommendation or negotiating target.</p>',
         '<p><a href="/?provider=comparables">Open fictional study</a> · <a href="/comparables-template.csv">Download blank CSV schema</a></p>',
         '<p>To use a private file, register it through <code>f02.py import-comps</code> and open the printed localhost path. '
         'Use anonymized property identifiers and market codes only.</p>']
    if error: out.append(f'<p role="alert"><strong>{esc(error)}</strong></p>')
    if saved: out.append(f'<p><strong>Pinned snapshot</strong> · <a href="/?provider=comparables&amp;saved={saved}">Reopen exact saved result</a> '
                         'after checking the original source bytes and reproducing the calculation.</p>')
    if 'source_sha256' in r:
        out.append('<p><a href="#scenario-a">Review scenario A</a> · <a href="#scenario-b">Review scenario B</a></p>')
        out.append('<p><strong>'+('Independently authored fictional observations' if r['source']=='demo' else
                    'Operator-authorized private observations · provider not independently verified')+
                    f'</strong> · {r["observations"]} rows · <span style="overflow-wrap:anywhere">SHA-256 {r["source_sha256"]}</span></p>')
    out.append('</section><section class="card"><form method="get" action="/"><input type="hidden" name="provider" value="comparables">'
               f'<input type="hidden" name="source" value="{esc(r["source"])}">')
    labels=dict(market='Market code',unit='Unit class',beds='Beds',baths='Baths',area_m2='Area (m²)',currency='Currency',
                period='Price period',basis='Price basis',as_of='As-of date',days='Lookback (days)')
    form={'provider':'comparables','source':r['source']}
    for key,suffix in (('a',''),('b','_b')):
        out.append(f'<fieldset style="min-width:0;width:100%;box-sizing:border-box"><legend>Scenario {key.upper()}</legend><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(9rem,1fr));gap:.5rem">')
        for k,v in r[key]['query'].items():
            name=k+suffix; form[name]=v
            out.append(f'<label for="{name}">{labels[k]}')
            if k in OPTIONS:
                out.append(f'<select id="{name}" name="{name}">'+''.join(
                    f'<option value="{x}"'+(' selected' if x==v else '')+f'>{x.title()}</option>' for x in OPTIONS[k])+'</select>')
            else:
                typ='date' if k=='as_of' else 'text'
                mode=' inputmode="decimal"' if k in ('beds','baths','area_m2','days') else ''
                out.append(f'<input style="width:100%;box-sizing:border-box" required id="{name}" name="{name}" type="{typ}" value="{esc(v)}" maxlength="24"{mode}>')
            out.append('</label>')
        out.append('</div></fieldset>')
    out.append('<button type="submit">Compare scenarios</button></form>')
    if enabled and not saved and 'source_sha256' in r:
        out.append(f'<form method="post" action="/save-comps"><input type="hidden" name="view" value="{esc(urlencode(form))}">'
                   '<button>Pin exact source &amp; result locally</button></form>')
    out.append('</section>')
    if all('result' in r[k] for k in ('a','b')):
        a,b=(r[k] for k in ('a','b'))
        same=all(a['query'][k]==b['query'][k] for k in ('market','unit','currency','period','basis','as_of','days'))
        if not same:
            out.append('<section class="card"><p>Scopes differ; no median difference is calculated. Review each scenario separately.</p></section>')
        elif all(v['result']['median'] is not None for v in (a,b)):
            delta=Decimal(b['result']['median'])-Decimal(a['result']['median'])
            out.append(f'<section class="card"><h2>Matched-scope comparison</h2><p>B minus A: <strong>{delta:+,.2f} '
                       f'{a["query"]["currency"]}</strong> in the observed weighted medians. The difference is descriptive, not the causal value of a property change.</p></section>')
    for k in ('a','b'):
        if 'result' not in r[k]: continue
        panel=r[k]; result=panel['result']; replay=panel['replay']; q=panel['query']
        out.append(f'<section class="card" id="scenario-{k}"><h2>Scenario {k.upper()} · {esc(q["market"])} {esc(q["unit"])}</h2>')
        label=f'{q["currency"]} {q["basis"]} {q["period"]}'
        if result['abstention']:
            out.append('<p><strong>Insufficient support; estimate withheld.</strong> '+esc('; '.join(result['abstention']))+'.</p>')
        else:
            lo,hi=result['empirical_middle_80']
            out.append(f'<p><strong>Weighted median: {esc(label)} {esc(result["median"])}</strong> · '
                       f'Empirical middle 80%: {esc(lo)}–{esc(hi)}; equal-weight median: {esc(result["equal_weight_median"])}. '
                       'The range describes these sampled observations; it is not a prediction interval.</p>')
        out.append(f'<p>{result["counts"]["used"]} eligible comparables used · effective count {result["effective_count"]} · '
                   f'{result["observed_dates"]} distinct observation dates. </p><details><summary>Eligibility audit</summary><ul>')
        out.extend(f'<li>{esc(key.replace("_"," ").capitalize())}: {n}</li>' for key,n in result['counts'].items())
        out.append('</ul></details>')
        out.append(f'<p><strong>Chronological replay:</strong> {replay["scored"]}/{replay["attempted"]} single-property targets supported. '
                   'Same-day and later observations and all target-history rows are unavailable to each replay prediction.</p>')
        if replay['scored']:
            out.append(f'<p>Matched absolute error, weighted / equal: {replay["median_mae"]} / {replay["equal_mae"]} {q["currency"]}; '
                       f'{replay["range_hits"]}/{replay["scored"]} fell in the descriptive range. No coverage guarantee.</p>')
        out.append('<div style="overflow:auto" tabindex="0" aria-label="Comparable observations"><table><thead><tr>'
                   '<th scope="col">ID</th><th scope="col">Observed</th><th scope="col">Beds / baths</th><th scope="col">m²</th>'
                   '<th scope="col">Observed amount</th><th scope="col">Weight</th></tr></thead><tbody>')
        for c in result['comparables']:
            out.append('<tr>'+''.join(f'<td>{esc(v)}</td>' for v in
                       (c['id'],c['observed'],f'{c["beds"]} / {c["baths"]}',c['area_m2'],c['amount'],f'{100*c["weight"]:.2f}%'))+'</tr>')
        out.append('</tbody></table></div></section>')
    out.append('<section class="card"><h2>How comparisons work</h2><p>Same market code, unit class, currency, price period and price basis only. '
               'Keep latest eligible day per property, then require ±1 bed, ±1 bath and ±25% floor area. '
               'Rank by bedroom and bathroom gaps, four times proportional area gap, and age divided by lookback. '
               'Weight by one divided by one plus that score; cap at 30. No automatic paid/asking conversion, currency conversion, or fee adjustment.</p></section>')
    return document(''.join(out),'comparables')
