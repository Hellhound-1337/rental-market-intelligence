"""Offline F02 historical Chart 2/3 reproduction; Python standard library."""
import argparse
import csv
import hashlib
import html
import io
import json
import math
import re
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
CATEGORIES = ('apartment-2br', 'room')
SERIES = ('persistence', 'seasonal')
HEADER = ('quarter', 'cma', 'dwelling_type', 'asking_cad_month')
CMAS = ('montreal','ottawa-gatineau-qc','ottawa-gatineau-on','toronto','calgary','vancouver')
SOURCE = ['https://www150.statcan.gc.ca/n1/daily-quotidien/250625/cg-b002-png-eng.htm',
          'https://www150.statcan.gc.ca/n1/daily-quotidien/250625/cg-b003-png-eng.htm']
CAUTION = ('June 25, 2025 archived experimental estimates. Nominal CAD/month average advertised asking rent; '
           'not paid rent. Listing/platform mix may vary. The charts carry no row-level quality or sample-support flags; underlying support is unknown. Not a point-in-time vintage reconstruction, '
           'unit estimate, current forecast, or recommendation. Intervals are low-confidence descriptive '
           'replay bands, not survey uncertainty or prospective coverage guarantees.')
def qnum(s):
    if not re.fullmatch(r'20[0-9]{2}Q[1-4]', s):
        raise ValueError('Use a quarter like 2024Q1')
    return 4*int(s[:4])+int(s[-1])-1

def qlabel(n):
    return f'{n//4}Q{n%4+1}'

LO, HI = qnum('2019Q1'), qnum('2025Q1')
CAL, TEST = qnum('2022Q1'), qnum('2023Q3')

def parse(b):
    rows = csv.DictReader(io.StringIO(b.decode('utf-8'), newline=''))
    if tuple(rows.fieldnames or ()) != HEADER:
        raise ValueError('snapshot schema mismatch')
    points = {}
    for row in rows:
        if None in row or any(v is None for v in row.values()):
            raise ValueError('snapshot row shape mismatch')
        q, g, c, value = (row[k] for k in HEADER)
        n = qnum(q)
        if not LO <= n <= HI or c not in CATEGORIES or g not in CMAS:
            raise ValueError('snapshot dimension mismatch')
        if (g,c,n) in points:
            raise ValueError('duplicate geography/category/quarter')
        if value not in ('', 'NA', 'X', 'F'):
            if not re.fullmatch(r'[1-9][0-9]{0,5}',value):
                raise ValueError('invalid asking amount')
            points[g,c,n] = int(value)
        else:
            points[g,c,n] = None
    return points

def metrics(rows, radius=None, pick=None):
    out = {'n':len(rows)}
    for method in SERIES:
        out[method] = round(statistics.mean(r['errors'][method] for r in rows),4)
    if pick:
        out['coverage_n'] = sum(r['errors'][pick] <= radius for r in rows)
        out['coverage_denominator'] = len(rows)
    return out

def evaluation(points, g, c):
    values = {q:points.get((g,c,q)) for q in range(LO, HI+1)}
    replay = []
    for q in range(CAL, HI+1):
        observed = values[q]
        prev = [values[q-i] for i in range(1,5)]
        item = {'quarter':qlabel(q),'split':'calibration' if q<TEST else 'holdout',
                'observed':observed,'predictions':None,'errors':None}
        if observed is not None and None not in prev:
            preds = dict(zip(SERIES,(prev[0],prev[3])))
            item.update(predictions=preds,errors={k:abs(v-observed) for k,v in preds.items()})
        replay.append(item)
    cal = [r for r in replay if r['split']=='calibration' and r['errors'] is not None]
    test = [r for r in replay if r['split']=='holdout' and r['errors'] is not None]
    out = {'category':c,'calibration_n':len(cal),'holdout_n':len(test),'selected':None,
           'calibration':None,'holdout':None,'radius_cad':None,'rows':replay}
    if len(cal)<6 or len(test)<6:
        out['status']='withheld: insufficient paired chronological support'
        return out
    cm = metrics(cal)
    pick = min(SERIES,key=lambda m:sum(r['errors'][m] for r in cal))
    radius = sorted(r['errors'][pick] for r in cal)[math.ceil(.8*len(cal))-1]
    out.update(status='historical replay only; low-confidence band',selected=pick,calibration=cm,
               holdout=metrics(test,radius,pick),radius_cad=radius,band_rank=math.ceil(.8*len(cal)))
    for row in replay:
        if row['split']=='holdout' and row['predictions'] is not None:
            center = row['predictions'][pick]
            row['selected_band']=[center-radius,center+radius]
            row['selected_band_scope']='historical holdout only; frozen calibration radius'
    return out

def report(points,g,start,end):
    if g not in {a for a,_,_ in points}:
        raise ValueError('Unknown geography. Use --list-geographies.')
    lo,hi = qnum(start),qnum(end)
    if not LO <= lo <= hi <= HI:
        raise ValueError('Display range must be ordered and within 2019Q1–2025Q1')
    dated=[]
    for q in range(lo,hi+1):
        apt, room = (points.get((g,c,q)) for c in CATEGORIES)
        dated.append({'quarter':qlabel(q),'apartment':apt,'room':room,
                      'descriptive_gap_cad':apt-room if None not in (apt,room) else None})
    return {'geography':g,'caution':CAUTION,'sources':SOURCE,'dated':dated,
            'replay':[evaluation(points,g,c) for c in CATEGORIES]}

def page(r):
    e=lambda x: html.escape(str(x) if x is not None else 'Unavailable')
    def cells(items): return '<tr>'+''.join('<td>'+e(x)+'</td>' for x in items)+'</tr>'
    summary=''.join(cells([x['category'],x['status'],x['calibration_n'],x['holdout_n'],x['selected'],
          x['holdout']['persistence'] if x['holdout'] else None,
          x['holdout']['seasonal'] if x['holdout'] else None,x['radius_cad'],
          f"{x['holdout']['coverage_n']}/{x['holdout_n']}" if x['holdout'] else None]) for x in r['replay'])
    dated=''.join(cells(x.values()) for x in r['dated'])
    forecasts=''.join('<h3>'+e(x['category'])+'</h3><table><caption>Fixed holdout replay</caption>'
      '<thead><tr><th scope="col">Quarter</th><th scope="col">Observed CAD</th><th scope="col">Persistence</th>'
      '<th scope="col">Seasonal</th><th scope="col">Selected historical band</th></tr></thead><tbody>'+
      ''.join(cells([y['quarter'],y['observed'],*(y['predictions'] or dict.fromkeys(SERIES)).values(),
                     y.get('selected_band')]) for y in x['rows'] if y['split']=='holdout')+
      '</tbody></table>' for x in r['replay'])
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>F02 | Canadian asking-rent archive</title><style>body{{font:1rem/1.55 system-ui;color:#172839;background:#f4f8fa;margin:auto;max-width:64rem;padding:1rem}}table{{border-collapse:collapse;width:100%;background:white}}th,td{{padding:.5rem;border:1px solid #b8c7d4;text-align:left}}section{{overflow:auto}}caption{{text-align:left;font-weight:600}}a{{color:#00487c}}</style></head><body><main><h1>Canadian asking-rent archive: {e(r['geography'])}</h1><p>{e(r['caution'])}</p><section aria-label="Historical comparison"><table><caption>Same-quarter advertised listing categories; no causal or per-bedroom interpretation</caption><thead><tr><th scope="col">Quarter</th><th scope="col">Whole two-bedroom apartment</th><th scope="col">One room</th><th scope="col">Difference in CAD/month</th></tr></thead><tbody>{dated}</tbody></table></section><h2>Chronological error and band audit</h2><p>Calibration: 2022Q1–2023Q2. Holdout: 2023Q3–2025Q1. Radius uses the fifth of six ordered absolute calibration errors when supported.</p><section aria-label="Historical replay"><table><caption>Fixed holdout errors after calibration-only selection</caption><thead><tr><th scope="col">Category</th><th scope="col">Status</th><th scope="col">Calibration n</th><th scope="col">Holdout n</th><th scope="col">Selected</th><th scope="col">Persistence MAE CAD</th><th scope="col">Seasonal MAE CAD</th><th scope="col">Radius CAD</th><th scope="col">Historical coverage</th></tr></thead><tbody>{summary}</tbody></table>{forecasts}</section><h2>Source and attribution</h2><p>Adapted from Statistics Canada, Quarterly Rent Statistics, first quarter 2025, Chart 2 and Chart 3, released June 25, 2025. <a href="{SOURCE[0]}">Chart 2</a> · <a href="{SOURCE[1]}">Chart 3</a> · <a href="https://www.statcan.gc.ca/en/terms-conditions/open-licence">Open Licence</a>. This adaptation is not endorsed by Statistics Canada.</p></main></body></html>'''

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--geography')
    p.add_argument('--start',default='2024Q1')
    p.add_argument('--end',default='2025Q1')
    p.add_argument('--list-geographies',action='store_true')
    p.add_argument('--format',choices=('json','html'),default='json')
    a=p.parse_args()
    try:
        pin=json.loads((HERE/'SNAPSHOT.json').read_text(encoding='utf-8'))
        b=(HERE/'snapshot.csv').read_bytes()
        if len(b)>65536 or hashlib.sha256(b).hexdigest()!=pin['sha256']:
            raise ValueError('snapshot fingerprint mismatch')
        source=(HERE/'PROVENANCE.json').read_bytes()
        if hashlib.sha256(source).hexdigest()!=pin['provenance_sha256']:
            raise ValueError('provenance fingerprint mismatch')
        values=parse(b)
        expected={(g,c,q) for g in CMAS for c in CATEGORIES for q in range(LO,HI+1)}
        if values.keys()!=expected or len(values)!=pin['rows']:
            raise ValueError('snapshot panel shape mismatch')
        if a.list_geographies:
            print('\n'.join(sorted({g for g,_,_ in values})))
            return
        if not a.geography: raise ValueError('--geography is required')
        r=report(values,a.geography,a.start,a.end)
        provenance=json.loads(source)
        r['snapshot']=pin
        r['source_attribution']={k:provenance[k] for k in ('attribution','licence','common_release','reference_date')}
        print(page(r) if a.format=='html' else json.dumps(r,ensure_ascii=False,indent=2,allow_nan=False))
    except (ValueError, OSError, KeyError) as exc:
        p.error(str(exc))

if __name__ == '__main__':
    main()
