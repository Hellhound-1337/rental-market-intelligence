"""F02 provider contracts: source currency, cadence and meaning are never pooled."""
from __future__ import annotations

import base64
import calendar
import csv
import hashlib
import io
import json
import os
import tempfile
from dataclasses import dataclass, asdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from market import zori_reference, public_providers as public
from statcan_chart_replay import replay as statcan

ZORI_URL = "https://files.zillowstatic.com/research/public_csvs/zori/Metro_zori_uc_sfrcondomfr_sm_month.csv"
ZORI_VARIANT = "metro/country · all homes · smoothed · monthly (uc_sfrcondomfr_sm_month)"
SNAPSHOT_LIMIT = 24 * 1024 * 1024
CSV_LIMIT = 16 * 1024 * 1024


@dataclass(frozen=True)
class Descriptor:
    name: str
    country: str
    frequency: str
    unit: str
    measure: str
    source: str
    attribution: str
    rights: str
    access: str


@dataclass(frozen=True)
class Source:
    info: Descriptor
    loader: Callable


def stats_panels(_state):
    path = statcan.HERE
    pin = json.loads((path / 'SNAPSHOT.json').read_text(encoding='utf-8'))
    raw = (path / 'snapshot.csv').read_bytes()
    provenance = (path / 'PROVENANCE.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin['sha256'] or hashlib.sha256(provenance).hexdigest() != pin['provenance_sha256']:
        raise ValueError('Statistics Canada archive fingerprint mismatch')
    points = statcan.parse(raw)
    if len(points) != pin['rows'] or points.keys() != {
        (g,c,q) for g in statcan.CMAS for c in statcan.CATEGORIES for q in range(statcan.LO,statcan.HI+1)
    }:
        raise ValueError('Statistics Canada archive shape mismatch')
    return {'snapshot_sha256': pin['sha256'], 'publication_date': '2025-06-25',
            'last_success': None, 'freshness': 'Frozen archive, not a live feed',
            'caution': statcan.CAUTION, 'series': [
                {'id': f'{g}/{c}', 'name': f'{g} / {c}', 'category': c,
                 'points': [(statcan.qlabel(q), points[g,c,q]) for q in range(statcan.LO,statcan.HI+1)]}
                for g in statcan.CMAS for c in statcan.CATEGORIES]}


def zori_normalize(raw: bytes, ids: set[str], vintage: str):
    if len(raw) > CSV_LIMIT:
        raise ValueError('CSV exceeds 16 MiB limit')
    hdr = next(csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline='')), None)
    if not hdr or hdr[:5] != ['RegionID','SizeRank','RegionName','RegionType','StateName'] or len(hdr)>400:
        raise ValueError('Expected the verified metro/country monthly Zillow column layout')
    previous = None
    for p in hdr[5:]:
        day = date.fromisoformat(p)
        if day.isoformat() != p or day.day != calendar.monthrange(day.year,day.month)[1]:
            raise ValueError('Period must be a calendar month end')
        ordinal = day.year*12+day.month
        if previous is not None and ordinal != previous+1:
            raise ValueError('Month headers must be ordered and contiguous; blank cells record missing values')
        previous = ordinal
    answer = zori_reference.normalize(raw,region_ids=ids,vintage=vintage,series_variant=ZORI_VARIANT)
    panels = {}
    for o in answer['observations']:
        if o['region_type'] not in ('country','msa'):
            raise ValueError('Selected rows must be metro or national ZORI')
        p = panels.setdefault(o['region_id'], {'id':o['region_id'], 'name':o['region_name'],
                              'category':o['region_type'], 'measure_key':'zori-repeat-rent-asking',
                              'comparison_key':('zori-metro-all-homes-smoothed-monthly',o['region_type']),
                              'declared_series_variant':o['series_variant'], 'points':[]})
        p['points'].append((o['period'][:7],None if o['value'] is None else float(o['value'])))
    if any(not any(v is not None for _,v in x['points']) for x in panels.values()):
        raise ValueError('At least one actual observation is required per selected series')
    return answer['input_sha256'], list(panels.values())


def bounded_bytes(path: Path, limit: int):
    with path.open('rb') as f:
        raw=f.read(limit+1)
    if len(raw)>limit:
        raise ValueError('Input exceeds byte limit')
    return raw


def load_zori(state):
    if state is None:
        raise ValueError('No private state selected. Run f02.py import first.')
    b=bounded_bytes(state/'zillow-zori.snapshot', SNAPSHOT_LIMIT)
    item=json.loads(b)
    if item.get('schema')!='f02.zillow-local.v1':
        raise ValueError('Snapshot shape mismatch')
    raw=base64.b64decode(item['csv'],validate=True)
    sha, series=zori_normalize(raw,set(item['region_ids']),item['operator_vintage'])
    if sha!=item['sha256']:
        raise ValueError('Snapshot fingerprint mismatch')
    imported=datetime.fromisoformat(item['last_success'])
    if imported.tzinfo is None:
        raise ValueError('Snapshot time must have a timezone')
    reference=max(p for s in series for p,v in s['points'] if v is not None)
    now=datetime.now(timezone.utc)
    lag=(now.year-int(reference[:4]))*12+now.month-int(reference[5:])
    return {'snapshot_sha256':sha,'publication_date':None,
            'operator_vintage':item['operator_vintage'],
            'last_success':imported.isoformat(),
            'latest_observation_month':reference,
            'freshness':'Latest selected observation is over two calendar months old' if lag>2 else 'Latest selected observation is within two calendar months',
            'caution':'Operator-declared snapshot date, not verified publication or point-in-time vintage. Local operator-supplied CSV, not a Zillow API or an individual-property estimate.',
            'series':series}


def load_public(name):
    return lambda state:public.load_provider(name,state)


SOURCES={
 'statcan-archive': Source(Descriptor('Statistics Canada: 2025 Q1 chart archive','CA','quarterly','CAD/month',
                            'Mean advertised asking rent, selected dwelling categories',
                            'https://www150.statcan.gc.ca/n1/daily-quotidien/250625/dq250625b-eng.htm',
                            'Statistics Canada; adapted from Quarterly Rent Statistics, Charts 2–3; not endorsed',
                            'Statistics Canada Open Licence', 'Bundled, fingerprint-verified historical replay'),stats_panels),
 'zillow-zori': Source(Descriptor('Zillow Research ZORI: metro all homes','US','monthly','USD/month',
                       'Typical observed market rate rent; weighted, smoothed repeat-rent index based on asking rents, not lease transactions',
                       'https://www.zillow.com/research/data/', 'Data Provided by Zillow Group',
                       'Local analysis only in this workspace. Raw snapshots not distributed. Check exact terms before sharing.',
                       'Operator-downloaded official CSV; local import and replay'),load_zori),
 'acs-gross-rent': Source(Descriptor('Census ACS B25031','US','annual rolling five-year estimate','USD/month',
                           'Median gross rent by bedroom, estimate and margin of error',
                           'https://api.census.gov/data/2024/acs/acs5/groups/B25031.html','U.S. Census Bureau',
                           'Check source terms before reuse', 'Validated local response import; authenticated endpoint disabled'),load_public('acs-gross-rent')),
 'hud-fmr': Source(Descriptor('HUD Fair Market Rent','US','annual','USD/month','Policy benchmark, not observed rent',
                    'https://www.huduser.gov/portal/dataset/fmr-api.html','HUD',
                    'Check source terms before reuse', 'Validated local response import; authenticated endpoint disabled'),load_public('hud-fmr')),
 'statcan-wds': Source(Descriptor('Statistics Canada WDS 46100092','CA','quarterly','CAD/month','Experimental mean asking or paid rent; separate series',
                       public.WDS_TABLE,'Statistics Canada, Table 46-10-0092-01, adapted; not endorsed',
                       'Statistics Canada Open Licence', 'Validated local WDS response import; bounded publisher recipe'),load_public('statcan-wds')),
}


def describe():
    return {key:asdict(source.info) for key,source in SOURCES.items()}


def import_zori(state: Path, path: Path, ids: set[str], vintage: str):
    now=datetime.now(timezone.utc)
    if date.fromisoformat(vintage)>now.date():
        raise ValueError('Operator vintage cannot be in the future')
    raw=bounded_bytes(path,CSV_LIMIT)
    sha, panels=zori_normalize(raw,ids,vintage)
    receipt={'schema':'f02.zillow-local.v1','sha256':sha,'region_ids':sorted(ids),
             'operator_vintage':vintage,'last_success':now.isoformat(),'csv':base64.b64encode(raw).decode('ascii')}
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    out=state/'zillow-zori.snapshot'
    fd,tmp=tempfile.mkstemp(prefix='.incoming-',dir=state)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(receipt,f,separators=(',',':')); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,out)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return {'provider':'zillow-zori','source_sha256':sha,'last_success':now.isoformat(),
            'operator_vintage':vintage,'series_count':len(panels),
            'attribution':SOURCES['zillow-zori'].info.attribution}
