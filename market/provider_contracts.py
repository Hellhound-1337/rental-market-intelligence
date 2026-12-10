"""Offline typed-source audit; no comparison of forecast or rent levels."""
from calendar import monthrange
import csv
from hashlib import sha256
from hmac import compare_digest
from html import escape
from io import StringIO
import json
import re
from urllib.parse import urlencode

from . import public_providers as public
from .providers import ZORI_VARIANT, zori_normalize

FIXTURE_VINTAGE='2026-02-28'
FIXTURE_CHOICES={'9001':'Fictional US contract · national',
                 '9002':'Fictional Beryl metro · MSA',
                 '9003':'Fictional Cedar metro · MSA'}


def fixture_bytes():
    """Original fictional values using the required monthly wide-column shape."""
    out=StringIO(newline='')
    w=csv.writer(out,lineterminator='\n')
    months=[(2025,m) for m in range(9,13)]+[(2026,m) for m in range(1,3)]
    w.writerow(['RegionID','SizeRank','RegionName','RegionType','StateName']+
               [f'{y}-{m:02}-{monthrange(y,m)[1]:02}' for y,m in months])
    w.writerow(['9001',0,FIXTURE_CHOICES['9001'],'country','',2100,2104,'',2115,2120,2121])
    w.writerow(['9002',1,FIXTURE_CHOICES['9002'],'msa','',1640,1648,1651,1652,'',1655])
    w.writerow(['9003',2,FIXTURE_CHOICES['9003'],'msa','',1790,1793,1800,1802,1804,1806])
    return out.getvalue().encode()


def wds_contract(source,series,previous=False):
    periods=[p for p,v in series['points'] if v is not None and series['details'][p].get('status_code')!=7]
    name=series['name']
    return dict(name=name,source='Statistics Canada WDS 46-10-0092-01',sample_kind='archived publisher data',
                country='CA',currency='CAD',rent_unit='per month',observation_cadence='quarterly',
                measure=series['measure_key'],rent_category=series['category'],
                geography_namespace='Statistics Canada census metropolitan area (CMA)',
                geography_id=series['id'],release_status='verified local previous WDS cache' if previous else 'verified local WDS cache',
                publication=source['publication_date'],vintage_basis='publisher cube release; current-vintage archive, not historical as-of',
                periods=len(series['points']),observed=len(periods),first_period=min(periods,default=None),
                latest_period=max(periods,default=None),data_sha256=source['snapshot_sha256'],metadata_sha256=source['metadata_sha256'])


def fictional_contract(source_id):
    if source_id not in FIXTURE_CHOICES:
        raise ValueError('Choose an explicitly authored fixture from the menu.')
    checksum,series=zori_normalize(fixture_bytes(),{source_id},FIXTURE_VINTAGE)
    s=series[0]
    obs=[d for d,v in s['points'] if v is not None]
    return dict(name=FIXTURE_CHOICES[source_id],source='Authored Zillow-schema format trial (not Zillow observations)',
                sample_kind='fictional, format only',country='US',currency='USD',rent_unit='per month',
                observation_cadence='monthly',measure=s['measure_key'],rent_category='all homes',
                geography_namespace='US nationwide aggregate' if s['category']=='country' else 'US metropolitan statistical area (MSA)',
                geography_id=s['id'],release_status='no publisher release: fictional input',publication=None,
                vintage_basis=f'authored fixture cutoff {FIXTURE_VINTAGE}; not a source release date',
                periods=len(s['points']),observed=len(obs),first_period=min(obs),latest_period=max(obs),
                data_sha256=checksum,metadata_sha256=None,declared_schema_variant=ZORI_VARIANT)


DIMENSIONS=(('country','Country'),('currency','Currency'),('rent_unit','Rent unit'),
            ('observation_cadence','Observation cadence'),('measure','Rent estimator'),
            ('rent_category','Rental category'),('geography_namespace','Geography namespace'),
            ('sample_kind','Evidence class'),('vintage_basis','Vintage basis'))


class ContractChanged(ValueError):
    pass


def verify(result,expected):
    if not re.fullmatch('[0-9a-f]{64}',expected or '') or not compare_digest(expected,result['contract_sha256']):
        raise ContractChanged('The exact source, selected contract, or computed audit changed. Nothing was substituted.')
    return result


def audit(state,vector,fixture_id,previous=False,expected=None):
    report=from_snapshot(public.load_provider('statcan-wds',state,previous),vector,fixture_id,previous)
    return report if expected is None else verify(report,expected)


def compact_receipt(report,previous):
    wds=report['wds']; fixture=report['fixture']
    return dict(schema='f02.provider-contract-receipt.v1',
                options=dict(wds_vector=wds['geography_id'],fictional_id=fixture['geography_id'],
                             wds_slot='previous' if previous else 'active'),
                source_hashes=dict(wds_data=wds['data_sha256'],wds_metadata=wds['metadata_sha256'],
                                   authored_format_fixture=fixture['data_sha256']),
                recorded_wds_publication=wds['publication'],expected_contract_sha256=report['contract_sha256'],
                numeric_comparison=None,scope='Metadata-only exact local receipt; not publisher authorization or comparability.')



def from_snapshot(source,vector,fixture_id,previous=False):
    match=next((x for x in source['series'] if x['id']==vector),None)
    if match is None:
        raise ValueError('Choose a WDS series present in this exact cache slot.')
    a,b=wds_contract(source,match,previous),fictional_contract(fixture_id)
    checks=[dict(field=title,wds=a[k],fixture=b[k],matches=a[k]==b[k]) for k,title in DIMENSIONS]
    report=dict(schema='f02.provider-contract-compatibility.v1',wds=a,fixture=b,checks=checks,
                disposition='Numeric cross-source comparison refused',numeric_comparison=None,
                why='Equal rent period units do not resolve currency, observation cadence, geography, estimator, prior availability or evidence-class differences.')
    report['contract_sha256']=sha256(json.dumps(report,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    return report


def page(document,state,params):
    v=lambda k,default=None:params.get(k,[default])[0]
    selected=v('wds'); target=v('fixture'); prior=v('previous')=='1'
    pin=v('pin')
    if set(params)-{'provider','wds','fixture','previous','pin'} or any(len(items)!=1 for items in params.values()):
        if 'pin' in params: raise ContractChanged('A frozen provider audit requires unambiguous source controls.')
        raise ValueError('Only these explicit scalar source controls are accepted.')
    if pin is not None and (not selected or not target or not re.fullmatch('[0-9a-f]{64}',pin)):
        raise ContractChanged('Reopen the exact provider audit with both original selections and its valid receipt.')
    if v('previous') not in (None,'1'):
        raise ValueError('Choose active WDS or its available previous slot.')
    if (selected is None)!=(target is None):
        raise ValueError('Select both contracts before running the audit.')
    src=public.load_provider('statcan-wds',state,prior)
    if prior or (state/'statcan-wds.previous.snapshot').is_file():
        slots='<p><a href="/?provider=compatibility">Active WDS menu</a> · <a href="/?provider=compatibility&amp;previous=1">Previous WDS menu</a></p>'
    else:slots=''
    esc=lambda x:escape(str(x),quote=True)
    out='<section class="card controls"><h2>Provider compatibility audit</h2><p>Typed source checks, not a cross-market rent comparison. Statistics Canada reads a verified local snapshot. The U.S. side is an authored <strong>Zillow-schema format test</strong>, not observed Zillow data. No provider is contacted or read on the U.S. side.</p>'+slots
    out+='<form method="get" action="/"><input type="hidden" name="provider" value="compatibility">'
    if prior:out+='<input type="hidden" name="previous" value="1">'
    def menus(label,name,chosen,items):
        return f'<label>{label}<select name="{name}" required><option value="">Choose a source contract</option>'+''.join(
            f'<option value="{esc(k)}"'+(' selected' if k==chosen else '')+f'>{esc(n)}</option>' for k,n in items)+'</select></label>'
    out+=menus('WDS source series','wds',selected,[(x['id'],x['name']) for x in src['series']])
    out+=menus('Fictional format fixture','fixture',target,FIXTURE_CHOICES.items())
    out+='<button>Audit selected contracts</button></form></section>'
    if not selected:return document(out,'compatibility')
    result=from_snapshot(src,selected,target,prior)
    if pin is not None: verify(result,pin)
    receipt={'provider':'compatibility','wds':selected,'fixture':target,'pin':result['contract_sha256']}
    if prior: receipt['previous']='1'
    anchor='Exact audit receipt verified' if pin is not None else 'Bookmark exact provider audit'
    out+=f'<p><a href="/?{esc(urlencode(receipt))}">{anchor}</a> · Local only; reruns the two original contracts and refuses drift.</p>'
    out+='<section class="card"><h2>Numeric cross-source comparison refused</h2><p>No gap, ratio, common index or forecast is computed. A currency conversion alone would not make the estimators, dates or areas equivalent.</p>'
    out+='<div class="table" tabindex="0" aria-label="Scrollable provider contract comparison"><table><caption>Typed metadata: official cache versus fictional schema trial</caption><thead><tr><th scope="col">Dimension</th><th scope="col">Statistics Canada</th><th scope="col">Fictional U.S. fixture</th><th scope="col">Compatible?</th></tr></thead><tbody>'
    for row in result['checks']:
        out+=f'<tr><th scope="row">{esc(row["field"])}</th><td>{esc(row["wds"])}</td><td>{esc(row["fixture"])}</td><td>{"Same field" if row["matches"] else "Different"}</td></tr>'
    out+='</tbody></table></div>'
    for side in ('wds','fixture'):
        x=result[side]
        out+=f'<h3>{esc(x["name"])}</h3><p>{esc(x["release_status"])} · publication {esc(x["publication"] or "not applicable")} · {x["observed"]}/{x["periods"]} admitted periods, {esc(x["first_period"])} to {esc(x["latest_period"])}.</p>'
    out+=f'<p>Exact contract receipt SHA-256 <code>{result["contract_sha256"]}</code>. This identifies the two input contract summaries, not authorization or statistical equivalence.</p></section>'
    return document(out,'compatibility')
