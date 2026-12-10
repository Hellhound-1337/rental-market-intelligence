#!/usr/bin/env python3
"""Reference-only, offline normalizer for user-authorized Zillow Research wide ZORI CSV.
Not an official Zillow client or validated market-data integration. No network calls.
"""
import argparse, csv, hashlib, io, json, re, sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

MAX_BYTES = 64 * 1024 * 1024
MAX_RECORDS = 200_000
DATE = re.compile(r'\d{4}-\d{2}-\d{2}\Z')
REQUIRED = {'RegionID', 'RegionName', 'RegionType'}
SOURCE = 'https://www.zillow.com/research/data/'


def normalize(raw: bytes, *, region_ids: set[str], vintage: str, series_variant: str) -> dict:
    if not region_ids or len(region_ids) > 100:
        raise ValueError('Specify 1–100 explicit RegionID values')
    if not DATE.fullmatch(vintage):
        raise ValueError("Vintage must be YYYY-MM-DD")
    date.fromisoformat(vintage)
    if not series_variant.strip() or len(series_variant) > 200:
        raise ValueError('Specify the exact published series variant')
    if len(raw) > MAX_BYTES:
        raise ValueError('Input exceeds local byte limit')
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''))
    headers = reader.fieldnames or []
    if len(set(headers)) != len(headers) or not REQUIRED.issubset(headers):
        raise ValueError('Missing required headers or duplicate header')
    dates = [h for h in headers if DATE.fullmatch(h)]
    if not dates:
        raise ValueError('No YYYY-MM-DD observation columns')
    for d in dates:
        date.fromisoformat(d)
        if d > vintage:
            raise ValueError('Observation date exceeds declared snapshot vintage')
    rows, seen = [], set()
    for r in reader:
        if None in r or any(v is None for v in r.values()):
            raise ValueError('Malformed CSV row')
        rid = r['RegionID'].strip()
        if rid not in region_ids:
            continue
        if rid in seen:
            raise ValueError('Duplicate selected RegionID; resolve source ambiguity')
        seen.add(rid)
        if not r['RegionName'].strip() or not r['RegionType'].strip():
            raise ValueError('Missing selected geography metadata')
        for d in sorted(dates):
            value = r[d].strip()
            if value == '':
                status, normalized = 'missing', None
            else:
                try:
                    number = Decimal(value)
                except InvalidOperation as e:
                    raise ValueError('Invalid observation number') from e
                if not number.is_finite() or number <= 0 or number > Decimal('1000000'):
                    raise ValueError('Invalid or implausible positive rent value')
                status, normalized = 'observed', str(number)
            rows.append({'provider':'zillow_research', 'measure':'zori_typical_market_asking_rent',
                         'country':'US','currency':'USD','unit':'month','frequency':'monthly',
                         'region_id':rid,'region_name':r['RegionName'].strip(),
                         'region_type':r['RegionType'].strip(),'state_name':r.get('StateName','').strip(),
                         'series_variant':series_variant,'period':d,'snapshot_vintage':vintage,
                         'value':normalized,'status':status})
            if len(rows) > MAX_RECORDS:
                raise ValueError('Selected observations exceed limit')
    if seen != region_ids:
        raise ValueError('Requested regions not present: ' + ', '.join(sorted(region_ids-seen)))
    rows.sort(key=lambda r:(r['region_id'],r['period']))
    return {'schema':'f02.market_observation.v1','source_url':SOURCE,
            'input_sha256':hashlib.sha256(raw).hexdigest(),
            'vintage_basis':'operator-declared snapshot date; not independently verified',
            'rights':'operator must verify exact dataset terms and redistribution rights',
            'observations':rows}


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv',type=Path)
    parser.add_argument('--region-id',action='append',required=True)
    parser.add_argument('--vintage',required=True,help='YYYY-MM-DD snapshot date, not publication certification')
    parser.add_argument('--variant',required=True,help='Exact selected ZORI product, e.g. metro all homes smoothed')
    a=parser.parse_args()
    try:
        with a.csv.open('rb') as f: raw=f.read(MAX_BYTES+1)
        result=normalize(raw,region_ids=set(a.region_id),vintage=a.vintage,series_variant=a.variant)
        print(json.dumps(result,sort_keys=True,indent=2,allow_nan=False))
        return 0
    except (OSError,ValueError,csv.Error) as e:
        print(f'Import refused: {e}',file=sys.stderr)
        return 2

if __name__=='__main__': raise SystemExit(main())
