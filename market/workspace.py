"""F02 market workspace; no network access to providers at runtime."""
from __future__ import annotations
import argparse
import csv
from hashlib import sha256
import hmac
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from market.analysis import scores
from market import hud_schedule, fictional_study, comparables, paired_wds, provider_contracts, robust_replay, rolling_policy, wds_release_screen
from market import public_providers as public, wds_refresh
from market.providers import SOURCES, describe, import_zori

DEFAULT='statcan-archive'
ALLOWED=(DEFAULT,'zillow-zori',*public.PROVIDERS)
BROWSER_EXPORT=(DEFAULT,'statcan-wds')


def export_json(obj):
    return json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)


class WdsComparisonError(ValueError):
    def __init__(self,message,repairs):
        super().__init__(message)
        self.repairs=repairs


def wds_repair(message,selected,groups,start,end,horizon,search,previous,anchor,published_through):
    shared=[('provider','statcan-wds'),('horizon',str(horizon))]
    shared.extend((k,v) for k,v in (('start',start),('end',end),('search',search),('published_through',published_through)) if v)
    if previous:shared.append(('previous','1'))
    repairs=[]
    for part in groups:
        kept=[s['id'] for s in part]
        if not kept:continue
        values=shared+[('series',i) for i in kept]
        keep_anchor=anchor if anchor in kept else None
        if keep_anchor:values.append(('anchor',keep_anchor))
        repairs.append({'href':'/?'+urlencode(values),'names':[s['name'] for s in part],
                        'removed':len(selected)-len(kept),'anchor_reset':bool(anchor and not keep_anchor)})
    return WdsComparisonError(message,repairs)


def wds_recovery(exc):
    out='<section class="card"><h2>Comparison needs compatible selections</h2>'
    out+=f'<p role="alert">{escape(str(exc))}.</p><p>The local Statistics Canada snapshot is unchanged. This is a comparison selection issue, not a reason to refresh.</p>'
    for r in exc.repairs:
        out+=f'<section><h3>Keep this group</h3><ul>'+''.join(f'<li>{escape(n)}</li>' for n in r['names'])+'</ul>'
        out+=f'<p><a href="{escape(r["href"],quote=True)}">Apply this compatible selection</a> · {r["removed"]} selected series removed.'
        if r['anchor_reset']:out+=' The previous anchor was outside this group, so the link returns to a visible automatic anchor.'
        out+=' The same date filter, release screen, horizon and local cache slot are kept.</p></section>'
    return document(out+'</section>','statcan-wds')


def verified_wds_status(state,prior,data_hash,metadata_hash):
    if any(not re.fullmatch('[0-9a-f]{64}',v) for v in (data_hash,metadata_hash)):
        raise ValueError('Provide both exact lowercase SHA-256 fingerprints.')
    src=public.load_provider('statcan-wds',state,prior)
    if not hmac.compare_digest(src['snapshot_sha256'],data_hash) or not hmac.compare_digest(src['metadata_sha256'],metadata_hash):
        raise ValueError('Local WDS data or metadata do not match the expected exact source.')
    return dict(provider='statcan-wds',slot='previous' if prior else 'active',data_sha256=data_hash,
                metadata_sha256=metadata_hash,matched=True,publisher_release_time=src['publisher_release_time'])

def workspace(provider,state,selection=(),start=None,end=None,horizon=1,search="",previous=False,anchor=None,published_through=None):
    if provider not in ALLOWED:
        raise ValueError('Unknown or disabled market provider')
    if horizon not in robust_replay.HORIZONS or len(search)>64:
        raise ValueError('Invalid replay horizon or market search length')
    info=describe()[provider]
    if previous and provider!='statcan-wds':raise ValueError('Previous snapshot is only available from Canada WDS')
    if anchor is not None and provider!='statcan-wds':raise ValueError('Paired anchor is only available from Canada WDS')
    if published_through is not None:
        if provider!='statcan-wds':raise ValueError('Recorded publication screening is only supported for WDS rows with publisher timestamps')
        public.wds_stamp(published_through)

    source=public.load_provider(provider,state,True) if previous else SOURCES[provider].loader(state)
    if provider=='statcan-wds':
        source['refresh_receipt']=wds_refresh.status(state)
        source['previous_available']=state is not None and (state/'statcan-wds.previous.snapshot').is_file()
        if previous:
            source['freshness']='Previous verified local snapshot; not active'
    all_series=source.pop('series')
    menu=[(s['id'],s['name']) for s in all_series]
    if not selection:
        selection=('toronto/apartment-2br','toronto/room') if provider==DEFAULT else ('1675425048',) if provider=='statcan-wds' and any(s['id']=='1675425048' for s in all_series) else (menu[0][0],)
    known=dict(menu)
    if len(selection)>4 or len(set(selection))!=len(selection) or not set(selection)<=known.keys():
        raise ValueError('Choose 1–4 distinct series from this provider')
    monthly=info['frequency']=='monthly'
    quarterly=info['frequency']=='quarterly'
    pattern=(r'20\d\d-(?:0[1-9]|1[0-2])' if monthly else r'20\d\dQ[1-4]' if quarterly else r'20\d\d')
    if any(x is not None and not re.fullmatch(pattern,x) for x in (start,end)) or start and end and start>end:
        raise ValueError('Invalid date range for this source')
    requested=[s for s in all_series if s['id'] in selection]
    keys={s.get('comparison_key') for s in requested}
    if provider=='statcan-wds' and (len(keys)>1 or anchor is not None and anchor not in selection):
        parts={}
        for s in requested: parts.setdefault(s['comparison_key'],[]).append(s)
        msg=('Use the same estimate type and dwelling category; asking and paid rents are separate' if len(keys)>1 else
             'The geographic anchor must be one of the selected Statistics Canada series')
        raise wds_repair(msg,requested,parts.values(),start,end,horizon,search,previous,anchor,published_through)
    if len(keys)>1:
        if provider=='zillow-zori':
            raise ValueError('ZORI national and metropolitan series cannot share a comparison; select one geographic level and stock variant')
        raise ValueError('Select comparable series with the same estimate type and rental category')
    selected=[]
    for s in all_series:
        if s['id'] not in selection:
            continue
        if published_through is not None:
            s=wds_release_screen.apply(s,published_through)
        points=s['points']
        visible=[(p,v) for p,v in points if (start is None or p>=start) and (end is None or p<=end)]
        if not visible:
            raise ValueError('Date range contains no periods; broaden the view')
        # Dates filter the chart only: the prespecified evaluation does not change when chart controls move.
        evaluation=(scores(s.get('replay_points',points),12 if monthly else 4,prospective=monthly)
                    if monthly or quarterly else {'status':'No forecast: annual snapshot or overlapping survey windows'})
        selected.append(dict(id=s['id'],name=s['name'],category=s['category'],points=visible,evaluation=evaluation,
                             details={k:v for k,v in s.get('details',{}).items() if k in dict(visible)},
                             source_measure=s.get('measure_key'),coordinate=s.get('coordinate'),
                             horizon_replay=robust_replay.evaluate(s.get('replay_points',points),12 if monthly else 4,horizon)
                             if (monthly or quarterly) else None,
                             rolling_policy=rolling_policy.run(s.get('replay_points',points),12 if monthly else 4,horizon)
                             if provider in ('statcan-wds','zillow-zori') else None))
        if provider=='statcan-archive':
            selected[-1]['archive_horizons']=[
                {k:v for k,v in robust_replay.evaluate(points,4,h,calibration_metrics=True).items() if k!='rows'}
                for h in robust_replay.HORIZONS]
        if published_through is not None:
            selected[-1]['publisher_screen']=wds_release_screen.count(s['publisher_verdicts'],visible)
    return dict(provider=provider,descriptor=info,snapshot=source,source_event=rolling_policy.event(provider,source),menu=menu,selection=list(selection),series=selected,
                filter=dict(start=start,end=end),horizon=horizon,search=search,previous=previous,anchor=anchor,published_through=published_through,
                paired_wds=paired_wds.study(selected,anchor) if provider=='statcan-wds' else None,
                note='Aggregate indicators only. Only comparable observations can be contrasted within a provider; do not pool incompatible geography, methodology or cadence.',
                evaluation_scope='Chart dates do not retune the replay. Calibration is the preceding season; holdout is the final season.')


def export_csv(result):
    # Do not turn user-supplied names into spreadsheet formulas.
    def cell(x):
        if isinstance(x,str) and x.lstrip().startswith(('=','+','-','@')):
            return "'"+x
        return x
    out=io.StringIO(newline='')
    writer=csv.writer(out)
    columns=['provider','series_id','series_name','period','value','unit','status','attribution']
    detail_columns=['source_measure','source_status','source_release_time','source_status_code','moe_90_usd']
    is_extended=result['provider'] in public.PROVIDERS
    writer.writerow(columns+detail_columns if is_extended else columns)
    for s in result['series']:
        for p,v in s['points']:
            base=[result['provider'],s['id'],s['name'],p,v,result['descriptor']['unit'],
                  'missing' if v is None else 'observed',result['descriptor']['attribution']]
            if is_extended:
                d=s.get('details',{}).get(p,{})
                base.extend([s.get('source_measure'),d.get('status'),d.get('release_time_source'),
                             d.get('status_code'),d.get('moe_90_usd')])
            writer.writerow([cell(x) for x in base])
    return out.getvalue()


CSS="""
:root{font:16px/1.55 system-ui;color:#112b38;background:#eef4f2}body{margin:0}
header,main{max-width:68rem;margin:auto;padding:1rem 1.25rem}header p{margin:0;color:#3c625b}
h1{font-size:clamp(1.7rem,4vw,2.7rem);line-height:1.12;margin:.6rem 0}
h2{margin:.3rem 0}.card{background:#fff;border:1px solid #bacdc5;border-radius:.8rem;padding:1rem;margin-block:.75rem}
form{display:flex;gap:1rem;flex-wrap:wrap;align-items:end}label{display:flex;flex-direction:column;font-weight:600}
input,select,button{font:inherit;padding:.4rem;border:1px solid #607c72;border-radius:.3rem}button{background:#174e43;color:white}
nav{display:flex;gap:1.3rem;flex-wrap:wrap}a{color:#0b574d;text-underline-offset:.2em}a:focus,input:focus,select:focus,button:focus,div:focus,summary:focus{outline:3px solid #186db0;outline-offset:2px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:.4rem;border-bottom:1px solid #d2e0d9}
caption{text-align:left;font-weight:700}.table{overflow:auto}svg{width:100%;height:auto;display:block}
small{font-size:.85rem}.warning{border-inline-start:.35rem solid #975b27;padding-inline-start:.8rem}
.controls small{display:block;margin-top:.4rem}.controls label{min-width:0;max-width:100%}.controls select{box-sizing:border-box;max-width:100%;width:min(100%,35rem)}code{overflow-wrap:anywhere}.pill{display:inline-block;background:#d6ece4;padding:.15rem .5rem;border-radius:2rem}
"""


def document(content, provider):
    links=''.join(f'<a href="/?provider={k}"' + (' aria-current="page"' if k==provider else '') +f'>{label}</a>'
                  for k,label in ((DEFAULT,'Canada · 2025 chart'),('statcan-wds','Canada · WDS'),('zillow-zori','US · Zillow ZORI'),('acs-gross-rent','US · ACS'),('hud-schedule','US · HUD FY2026 schedule'),('hud-fmr','US · optional HUD import'),('comparables','Property comparables'),('fictional-study','Fictional pricing study'),('compatibility','Provider compatibility')))
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>F02 | Rental Market Intelligence</title><style>{CSS}</style><a href="#main">Skip to workspace</a><header><p>F02 · Rental research</p>'
            f'<h1>Rental Market Intelligence</h1><nav aria-label="Select source">{links}</nav></header><main id="main" tabindex="-1">{content}</main></html>')


def plot(series, unit):
    colors=('#195d76','#a1441f','#6558a1','#46732e')
    all_points=sorted({k for s in series for k,_v in s['points']})
    numbers=[v for s in series for _,v in s['points'] if v is not None]
    if not numbers:
        return '<p>No numeric observations in this view.</p>'
    low,high=min(numbers),max(numbers)
    scale=max(high-low,1)
    idx={p:j for j,p in enumerate(all_points)}
    lines=''
    legend=''
    for i,s in enumerate(series):
        current=[]
        for p,v in s['points']+[(None,None)]:
            if v is None:
                if current:
                    lines+=f'<polyline fill="none" stroke="{colors[i]}" stroke-width="2" points="{" ".join(current)}"/>'
                    current=[]
            else:
                x=45+610*idx[p]/max(len(all_points)-1,1)
                y=110-95*(v-low)/scale
                current.append(f'{x:.2f},{y:.2f}')
                lines+=f'<circle cx="{x:.2f}" cy="{y:.2f}" r="2" fill="{colors[i]}"/>'
        legend+=f'<li>{escape(s["name"])} (<span style="color:{colors[i]}">series {i+1}</span>)</li>'
    return (f'<svg viewBox="0 0 675 140" role="img" aria-label="Selected historical trend; numeric equivalent follows">'
            f'<path d="M45,10 V110 H655" fill="none" stroke="#607c72"/><text x="2" y="18" font-size="10">{high:,.0f}</text>'
            f'<text x="2" y="112" font-size="10">{low:,.0f}</text><text x="45" y="132" font-size="10">{all_points[0]}</text>'
            f'<text x="610" y="132" font-size="10">{all_points[-1]}</text>{lines}</svg><p>{escape(unit)}</p><ul>{legend}</ul>')


def view_query(result):
    # Serialize every resolved view control shared by bookmarks, presets and links.
    controls=[('provider',result['provider']),*(('series',i) for i in result['selection'])]
    controls.extend((k,v) for k,v in result['filter'].items() if v)
    controls.extend((('horizon',result['horizon']),('search',result['search'])))
    if result['anchor'] is not None: controls.append(('anchor',result['anchor']))
    if result['published_through'] is not None: controls.append(('published_through',result['published_through']))
    if result['previous']: controls.append(('previous','1'))
    return urlencode(controls)


def page(result):
    e=lambda x:escape(str(x))
    info=result['descriptor']; s=result['snapshot']; p=result['provider']
    options=''.join(f'<option value="{e(i)}"'+(' selected' if i in result['selection'] else '')+f'>{e(n)}</option>'
                    for i,n in result['menu'] if i in result['selection'] or result['search'].casefold() in n.casefold())
    q=view_query(result)
    rows=''
    details=''
    for x in result['series']:
        v=x['evaluation']
        raw=''
        for d,val in x['points']:
            status=x.get('details',{}).get(d,{})
            n=f'{val:,.2f}' if val is not None else 'Missing'
            flags=status.get('status','')+(f'; 90% MOE USD {status["moe_90_usd"]:,.0f}' if status.get('moe_90_usd') is not None else '')
            if status.get('release_time_source'):
                flags+=f'; published {status["release_time_source"]}'
            raw+=f'<tr><td>{e(d)}</td><td>{e(n)}</td><td>{e(flags)}</td></tr>'
        details+=f'<details><summary>{e(x["name"])}</summary><div class="table" tabindex="0"><table><caption>Observations ({e(info["unit"])})</caption><thead><tr><th scope="col">Period</th><th scope="col">Value</th><th scope="col">Quality / provenance</th></tr></thead><tbody>{raw}</tbody></table></div></details>'
        for key, m in v.get('models',{}).items():
            rows+=(f'<tr><td>{e(x["name"])}</td><td>{e(key)}{" (selected)" if key==v["selected"] else ""}</td>'
                   f'<td>{m["mae"]:,.2f}</td><td>{m["bias_prediction_minus_actual"]:,.2f}</td><td>{v["calibration_n"]}/{v["holdout_n"]}</td></tr>')
        details+=f'<p><strong>{e(x["name"])}:</strong> {e(v["status"])}. '
        if 'models' in v:
            details+=f'Band covered {v["holdout_covered"]}/{v["holdout_n"]}; width {v["interval_width"]:.2f} {e(info["unit"])}. Shift warning: {e({True:"yes",False:"no",None:"unknown"}[v["median_change_shift_warning"]])}. '
        if v.get('next_month_scenario') and x['rolling_policy'] is None:
            b=v['next_month_scenario'];lo,hi=b['historical_error_scenario']
            details+=f'Next-month scenario {b["estimate"]:,.2f} {e(info["unit"])} (historical error span {lo:,.2f}–{hi:,.2f}; not a guarantee).'
        details+='</p>'
    anchors=''
    if p=='statcan-wds':
        anchors='<label>Geographic comparison anchor<select name="anchor"><option value="">Automatic (first admitted series)</option>'
        anchors+=''.join(f'<option value="{e(i)}"'+(' selected' if i==result['anchor'] else '')+f'>{e(n)}</option>'
                         for i,n in result['menu'])
        anchors+='</select></label>'
        cutoff=e(result['published_through'] or '')
        anchors+=f'<label>Recorded publisher release through<input type="datetime-local" name="published_through" value="{cutoff}"></label>'
    controls=('<div class="card controls"><h2>Compare series</h2><form method="get" action="/">'
              f'<input type="hidden" name="provider" value="{p}">'+('<input type="hidden" name="previous" value="1">' if result['previous'] else '')+f'<label>Up to four series<select name="series" multiple size="5">{options}</select></label>'
              +''.join(f'<label>{k.title()} period<input name="{k}" value="{e(v or "")}" placeholder="{"2025-01" if p=="zillow-zori" else "2024Q1" if p in BROWSER_EXPORT else "2024"}"></label>' for k,v in result['filter'].items())+
              f'<label>Find city or market<input name="search" maxlength="64" value="{e(result["search"])}"></label><label>Replay horizon<select name="horizon">'
              +''.join(f'<option value="{h}"'+(' selected' if h==result['horizon'] else '')+f'>{h} reporting period(s)</option>' for h in robust_replay.HORIZONS)
              +'</select></label>'+anchors+'<button>Apply</button></form><small>Use arrow keys and Space, or Ctrl/Command-click, to choose multiple series.</small></div>')
    downloads=f'<a href="/?{e(q)}&amp;format=json">Private JSON export</a> · <a href="/?{e(q)}&amp;format=csv">Private CSV export</a>' if p in BROWSER_EXPORT else '<p>US export is disabled in the browser to avoid accidental redistribution. Review source terms before sharing any derived output.</p>'
    publication=''
    if result['published_through'] is not None:
        publication=f'<section class="card"><h2>Recorded publisher release screen</h2><p>Cutoff: <strong>{e(result["published_through"])}</strong> in the publisher clock as recorded, inclusive. '
        publication+='Rows with later or unknown release times cannot enter chart values, paired comparison, or model replay. Period labels are not publication dates. This filters the selected retained snapshot; it does not recreate its earlier revision history or certify that a value was available historically.</p>'
        for si in result['series']:
            summary='; '.join(f'{cause}: {n}' for cause,n in si['publisher_screen'].items())
            publication+=f'<p><strong>{e(si["name"])}</strong> · {e(summary)}</p>'
        publication+='</section>'
    geography=''
    if p=='statcan-wds':
        g=result['paired_wds']
        if g is None:
            geography='<section class="card"><h2>Matched geography comparison</h2><p>Select two or more geographies with the same measure and dwelling type. Asking and paid indicators cannot mix.</p></section>'
        else:
            geography=f'<section class="card"><h2>Matched geography comparison</h2><p>Anchor: <strong>{e(g["anchor_name"])}</strong>. '
            geography+='Amounts are experimental aggregate CAD/month indicators. Same-quarter difference = comparison minus anchor. E-quality and unavailable quarters are excluded, never treated as zero. Growth uses exact adjacent (or same quarter last year) endpoints inside the selected view only. This is descriptive, not an affordability or causal estimate.</p>'
            fmt=lambda x: f'{x:,.2f}' if x is not None else 'Unavailable'
            growth=lambda v: f'{v["market_pct"]:+.2f}% / {v["anchor_pct"]:+.2f}%' if v is not None else 'Unavailable'
            for pair in g['pairs']:
                geography+=f'<h3>{e(pair["name"])}</h3><p>{pair["matched"]}/{pair["possible"]} quarters paired. '
                last=pair['latest']
                if last:
                    geography+=f'Latest shared quarter {e(last["period"])}: difference CAD {fmt(last["gap_cad"])}; median matched difference CAD {fmt(pair["median_gap"])}. '
                else:
                    geography+='No same-quarter values passed admission. '
                geography+='</p><details><summary>Review matched quarters, missingness and growth</summary><div class="table" tabindex="0" aria-label="Scrollable matched geography evidence"><table><caption>Comparison minus anchor, with growth shown comparison / anchor</caption><thead><tr><th scope="col">Quarter</th><th scope="col">Comparison</th><th scope="col">Anchor</th><th scope="col">CAD gap</th><th scope="col">QoQ</th><th scope="col">YoY</th></tr></thead><tbody>'
                for row in pair['rows']:
                    value=lambda market: fmt(row[market]) if row[market] is not None else e(row[market+'_status'])
                    geography+=f'<tr><th scope="row">{e(row["period"])}</th><td>{value("market")}</td><td>{value("anchor")}</td><td>{fmt(row["gap_cad"])}</td><td>{growth(row["qoq"])}</td><td>{growth(row["yoy"])}</td></tr>'
                geography+='</tbody></table></div></details>'
            geography+='</section>'
    horizon_rows=''
    for si in result['series']:
        h=si.get('horizon_replay')
        if h is None:
            continue
        horizon_rows+=f'<h3>{e(si["name"])}</h3><p>{e(h["status"])}. Paired calibration {h["calibration_n"]}, holdout {h["holdout_n"]}/{h["planned_holdout_periods"]}; calibration closes {e(h["calibration_through"])}.</p>'
        if h['models']:
            lines=''.join(f'<tr><th scope="row">{e(k)}{" (selected)" if k==h["selected"] else ""}</th><td>{m["mae"]:,.2f}</td><td>{m["bias"]:,.2f}</td><td>{m["smape_pct"]:,.2f}%</td></tr>' for k,m in h['models'].items())
            horizon_rows+=f'<div class="table" tabindex="0"><table><caption>Paired MAE, bias and symmetric percentage error</caption><thead><tr><th scope="col">Model</th><th scope="col">MAE</th><th scope="col">Bias</th><th scope="col">sMAPE</th></tr></thead><tbody>{lines}</tbody></table></div>'
            bands='; '.join(f'{method.replace("_"," ")}: {h[method]["covered"]}/{h[method]["n"]} covered, mean width {h[method]["mean_width"] if h[method]["mean_width"] is not None else "withheld"}' for method in ('fixed_band','rolling_band'))
            horizon_rows+=f'<p>Empirical 80% error bands, not guaranteed: {e(bands)}. Retrospective change diagnostic: {e(h["holdout_change_diagnostic"])}.</p>'
    horizon_panel=f'<section class="card"><h2>Horizon replay · {result["horizon"]} reporting period(s)</h2><p>Chronological common-support comparison. At the target minus the horizon, the model may only see admitted data released in this downloaded vintage. This does not reconstruct historical as-of releases.</p>{horizon_rows}</section>' if horizon_rows else ''
    matrix=''
    if p=='statcan-archive':
        tab=''
        for series in result['series']:
            for h in series['archive_horizons']:
                methods=h['models']
                selected=h.get('selected')
                def metric(value):
                    return f'{value:.2f}' if value is not None else 'Withheld'
                cal=h['calibration_mae']
                band=h.get('fixed_band')
                tab+=f'<tr><th scope="row">{e(series["name"])}</th><td>{h["horizon"]}</td><td>{h["calibration_n"]} through {e(h["calibration_through"])}</td><td>{h["holdout_n"]}/{h["planned_holdout_periods"]} from {e(h["holdout_from"])}</td><td>{e(selected.replace("_"," ") if selected else "Withheld")}</td><td>{metric(cal.get(selected))} / {metric(cal.get("persistence"))}</td><td>{metric(methods.get(selected,{}).get("mae"))} / {metric(methods.get("persistence",{}).get("mae"))}</td><td>{e(f'{band["covered"]}/{band["n"]}; mean width {band["mean_width"]:.2f}' if band and band["n"] else 'Withheld')}</td></tr>'
        matrix=('<section class="card"><h2>Archived Canadian metro and horizon audit</h2>'
                '<p>Compare fixed one-, two- and four-quarter experiments for every selected series. Calibration closes no later than the first holdout issue quarter. Only identical targets are scored within each metro, dwelling type and horizon. Small holdouts are descriptive and overlap across horizons; coverage is not a forecast guarantee. This frozen chart study is separate from WDS and HUD.</p>'
                '<div class="table" tabindex="0"><table><caption>Retrospective calibration and holdout · CAD/month</caption><thead><tr><th scope="col">Metro and dwelling</th><th scope="col">Horizon (quarters)</th><th scope="col">Calibration targets / cutoff</th><th scope="col">Held-out targets / start</th><th scope="col">Selected on calibration</th><th scope="col">Calibration MAE: selected / persistence</th><th scope="col">Held-out MAE: selected / persistence</th><th scope="col">Fixed 80% band: inside / n; width</th></tr></thead>'
                f'<tbody>{tab}</tbody></table></div></section>')
    policy=''
    for series in result['series']:
        m=series.get('rolling_policy')
        if m is None: continue
        policy+=f'<section class="card"><h2>Rolling forecast evidence · {e(series["name"])}</h2><p><strong>{e(m["status"])}</strong>. '
        policy+=f'Matched targets {m["paired_target_periods"]}/{m["expected_target_periods"]}; bands inside {m["inside"]}/{m["band_target_periods"]}. '
        if m['policy_mae'] is not None:
            policy+=f'Rolling-selection / persistence MAE {m["policy_mae"]:.3f} / {m["persistence_mae"]:.3f} {e(info["unit"])}. '
        policy+='Dates filter the chart, not this fixed 16-period replay. Issue periods emulate chronology within the downloaded snapshot, not actual publication availability.</p>'
        if m['reasons']:
            policy+='<ul>'+''.join(f'<li>{e(reason)}</li>' for reason in m['reasons'])+'</ul>'
        u=m['uncertainty_comparison']
        policy+=f'<h3>Uncertainty benchmark against persistence</h3><p>{e(u["status"])}. Shared banded targets: {u["targets"]}/{u["minimum_targets"]} minimum.</p>'
        if u['rolling'] is not None:
            policy+='<p>Both rules use the same earlier calibration targets at each issue. The 80% interval score penalizes misses and width; lower is better in this replay only.</p>'
            for rule,label in (('rolling','Rolling selection'),('persistence','Persistence')):
                b=u[rule]
                policy+=f'<p>{label}: {b["inside"]}/{u["targets"]} inside; mean width {b["mean_width"]:.3f}; mean interval score {b["mean_interval_score"]:.3f} {e(info["unit"])}.</p>'
        if m['change']:
            change=m['change']
            policy+=f'<p>Recent versus earlier median movement {change["recent_median_step"]:.2f} vs {change["earlier_median_step"]:.2f}; review threshold {change["movement_threshold"]:.2f} {e(info["unit"])}. Not a significance test.</p>'
        if m['rows']:
            def val(v): return e(f'{v:,.2f}') if v is not None else 'Withheld'
            def band(r): return f'{val(r["band"][0])} to {val(r["band"][1])}' if r['band'] else 'Withheld'
            audit=''.join(f'<tr><th scope="row">{e(r["period"])}</th><td>{e(r["issue_period"])}</td><td>{e(r["selected"].replace("_"," "))}</td><td>{val(r["prediction"])}</td><td>{val(r["actual"])}</td><td>{band(r)}</td><td>{band({"band":r["persistence_band"]})}</td></tr>' for r in m['rows'])
            policy+=('<details><summary>Review exact target, issue period and historical intervals</summary><div class="table" tabindex="0" aria-label="Scrollable chronological evidence">'
                     '<table><caption>Rolling policy evidence per reporting period</caption><thead><tr><th scope="col">Target</th><th scope="col">Issue</th><th scope="col">Selected rule</th><th scope="col">Model</th><th scope="col">Observed</th><th scope="col">Rolling 80% range</th><th scope="col">Persistence 80% range</th></tr></thead>'
                     f'<tbody>{audit}</tbody></table></div></details>')
        policy+='</section>'
    replay=('<div class="table" tabindex="0"><table><caption>Identical chronological holdout targets</caption><thead><tr>'
            '<th scope="col">Series</th><th scope="col">Model</th><th scope="col">MAE</th><th scope="col">Bias</th>'
            f'<th scope="col">Calibration/holdout</th></tr></thead><tbody>{rows}</tbody></table></div>')
    if not rows:
        replay='<p>No series has sufficient chronological support for a scored replay.</p>'
    ops=''
    if result.get('operator_controls'):
        ops=(f'<form method="post" action="/save-view"><input type="hidden" name="view" value="{e(q)}"><button>Save this view locally</button></form>'
             f'<p><a href="/?provider={p}&amp;use_saved=1">Reopen saved view</a></p>')
        if p=='statcan-wds':
            if result['previous']:
                ops+='<p><a href="/?provider=statcan-wds">Return to active WDS snapshot</a></p>'
            elif s.get('previous_available'):
                ops+='<p><a href="/?provider=statcan-wds&amp;previous=1">Inspect previous verified WDS snapshot</a></p>'
            audit=s.get('refresh_receipt')
            refresh_note=f'Last refresh attempt: {audit["attempt_utc"]}; {audit["state"].replace("_"," ")}.' if audit else 'No refresh attempt on this machine.'
            ops+=(f'<form method="post" action="/refresh-wds"><input type="hidden" name="view" value="{e(q)}"><button>Refresh official Canada WDS</button></form>'
                  f'<p>{e(refresh_note)} One fixed eight-series profile, no automatic retries. Cached view remains usable if offline.</p>')
    notice=f'<p class="warning">{e(result["operator_notice"])}</p>' if result.get('operator_notice') else ''
    pinned=urlencode({'pin':view_receipt(result)})
    label='Exact source and evidence verified' if result.get('exact_bookmark_verified') else 'Bookmark exact source and evidence'
    exact=f'<p><a href="/?{e(q)}&amp;{e(pinned)}">{label}</a> · Local-only; refuses changed evidence instead of updating silently.</p>'
    source_event=result['source_event']
    event=(f'<p><strong>Source verification:</strong> {e(source_event["statement"])} · '
           f'<code>{e(s.get("snapshot_sha256","Unavailable"))}</code></p>')
    return document(f'<section class="card"><span class="pill">{e(s["freshness"])}</span><h2>{e(info["name"])}</h2>'
        f'<p>{e(info["measure"])} · {e(info["country"])} · {e(info["frequency"])} · {e(info["unit"])}</p>'
        f'<p class="warning">{e(s["caution"])}</p><p><a href="{e(info["source"])}">{e(info["attribution"])}</a> · '
        f'Last successful import: {e(s["last_success"] or "Frozen archive")}; '
        f'publication: {e(s.get("publication_date") or "unverified")}; '
        f'operator snapshot: {e(s.get("operator_vintage") or "not applicable")}.</p>'
        f'<p><a href="/?{e(q)}">Reload last local snapshot</a> · {downloads}</p>{event}{exact}{notice}{ops}</section>{controls}'
        f'{publication}<section class="card"><h2>Historical trends</h2><p>{e(result["note"])}</p>{plot(result["series"],info["unit"])}</section>'
        f'{geography}{matrix}{policy}{horizon_panel}<section class="card"><h2>Original forecast replay and source table</h2><p>{e(result["evaluation_scope"])}</p>{replay}{details}</section>',p)


def saved_views(state):
    if state is None:return {}
    path=state/'rental-market-views.json'
    if not path.exists():return {}
    obj=json.loads(public.bounded(path,16_384))
    if not isinstance(obj,dict) or any(k not in ALLOWED or type(v) is not str or len(v)>2048 for k,v in obj.items()):
        raise ValueError('Stored views invalid')
    return obj


class ViewChanged(ValueError):
    pass


def view_receipt(data):
    """Fingerprint evidence and source, excluding changing refresh-attempt UI state."""
    source=data['snapshot']
    payload={'schema':'f02.aggregate-view-receipt.v1',
             'data':{k:data[k] for k in ('provider','descriptor','selection','filter','horizon','search','previous','anchor','series','paired_wds')},
             'source':{k:source.get(k) for k in ('snapshot_sha256','metadata_sha256','publisher_release_time',
                                                 'publication_date','operator_vintage','vintage_scope')}}
    if data['published_through'] is not None:
        payload['data']['published_through']=data['published_through']
    return sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def from_view(query,state,allow_saved=True):
    if len(query)>2048:
        raise ValueError('View parameter length exceeds limit')
    submitted=parse_qs(query,max_num_fields=20,keep_blank_values=True)
    params={k:[x for x in v if x] for k,v in submitted.items() if any(v)}
    p=params.get('provider',[DEFAULT])[0]
    if 'pin' in submitted:
        known={'provider','series','start','end','horizon','search','previous','pin','format','anchor','published_through'}
        if (set(submitted)-known or any(len(v)!=1 for k,v in submitted.items() if k!='series') or
                not re.fullmatch(r'[0-9a-f]{64}',submitted['pin'][0])):
            raise ViewChanged('An exact bookmark must have one valid fingerprint and unambiguous scope controls.')
    if allow_saved and params.get('use_saved')==['1']:
        saved=saved_views(state).get(p)
        if not saved:
            data=from_view('provider='+p,state,False)
            data['operator_notice']='No saved view for this source yet.'
            return data
        restored=from_view(saved,state,False)
        if restored['provider']!=p:
            raise ValueError('Saved view no longer matches source')
        restored['operator_notice']='Restored saved provider view from this private workspace.'
        return restored
    h=int(params.get('horizon',['1'])[0])
    try:
        data=workspace(p,state,params.get('series',[]),params.get('start',[None])[0],
                       params.get('end',[None])[0],h,params.get('search',[''])[0],params.get('previous')==['1'],params.get('anchor',[None])[0],
                       params.get('published_through',[None])[0])
    except WdsComparisonError:
        if 'pin' in submitted: raise ViewChanged('The exact bookmark scope is no longer valid.') from None
        raise
    data['operator_controls']=state is not None
    if pin:=params.get('pin'):
        if not hmac.compare_digest(pin[0],view_receipt(data)):
            raise ViewChanged('The exact snapshot, scope, or computed evidence no longer matches this bookmark.')
        data['exact_bookmark_verified']=True
    return data


def serve(port,state):
    class Handler(BaseHTTPRequestHandler):
        def trusted_host(self):
            expected=f'127.0.0.1:{self.server.server_port}'
            return len(self.headers.get_all('Host',[]))==1 and hmac.compare_digest(self.headers['Host'].encode('latin-1'),expected.encode('ascii'))

        def send_payload(self,status,mime,payload,filename=None):
            blob=payload.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type',mime+'; charset=utf-8')
            if mime!='text/html':
                self.send_header('Content-Disposition',f'attachment; filename="{filename or ("f02-canada.csv" if mime=="text/csv" else "f02-canada.json")}"')
            self.send_header('Content-Length',str(len(blob)))
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Cache-Control','no-store')
            self.end_headers()
            self.wfile.write(blob)

        def unavailable(self,p,status,hint):
            boot=('<form method="post" action="/refresh-wds"><input type="hidden" name="view" value="provider=statcan-wds">'
                  '<button>Refresh official Canada WDS</button></form>') if p=='statcan-wds' and state is not None else ''
            self.send_payload(status,'text/html',document(f'<section class="card"><h2>Source not available</h2><p>{escape(hint)}</p>{boot}</section>',p))

        def do_GET(self):
            if not self.trusted_host():
                self.send_error(403);return
            target=urlsplit(self.path)
            if target.scheme or target.netloc or target.path not in ('/','/comparables-template.csv'):
                self.send_error(404);return
            p=DEFAULT
            try:
                if target.path=='/comparables-template.csv' and not target.query:
                    self.send_payload(200,'text/csv',','.join(comparables.FIELDS)+'\n','f02-comparables-template.csv')
                    return
                params=parse_qs(target.query,max_num_fields=24)
                p=params.get('provider',[DEFAULT])[0]
                if p=='compatibility':
                    try:
                        content=provider_contracts.page(document,state,parse_qs(target.query,keep_blank_values=True,max_num_fields=8))
                        self.send_payload(200,'text/html',content)
                    except provider_contracts.ContractChanged as exc:
                        self.send_payload(409,'text/html',document(f'<section class="card"><h2>Exact provider audit no longer matches</h2><p role="alert">{escape(str(exc))}</p><p><a href="/?provider=compatibility">Start a new explicit audit separately</a>. No fallback or refresh was used.</p></section>','compatibility'))
                    except (ValueError,OSError,TypeError,KeyError) as exc:
                        hint=str(exc) if isinstance(exc,ValueError) else 'The selected approved local WDS cache is unavailable.'
                        self.send_payload(422,'text/html',document(f'<section class="card"><h2>Provider contract audit not available</h2><p>{escape(hint)}</p><p>No raw U.S. source or numeric comparison was used.</p></section>','compatibility'))
                    return
                if p=='hud-schedule':
                    try:
                        content=hud_schedule.page(document,target.query,state)
                    except (OSError,ValueError) as exc:
                        self.send_payload(422,'text/html',document(f'<p role="alert">{escape(str(exc))}</p><a href="/?provider=hud-schedule">Open included HUD schedule extract</a>',p))
                        return
                    self.send_payload(200,'text/html',content)
                    return
                if p=='fictional-study':
                    try:
                        status,content=fictional_study.page(document,target.query)
                    except ValueError as exc:
                        status,content=422,document(f'<p role="alert">{escape(str(exc))}</p><a href="/?provider=fictional-study">Reset fictional study</a>',p)
                    self.send_payload(status,'text/html',content)
                    return
                if p=='comparables':
                    r,saved=comparables.run(parse_qs(target.query,keep_blank_values=True,max_num_fields=24),state)
                    self.send_payload(200,'text/html',comparables.page(document,r,saved,state is not None))
                    return
                fmt=params.get('format',['html'])[0]
                data=from_view(target.query,state)
                if fmt in ('json','csv') and p in BROWSER_EXPORT:
                    mime,payload=('application/json',export_json(data)) if fmt=='json' else ('text/csv',export_csv(data))
                elif fmt=='html':
                    mime,payload='text/html',page(data)
                else:
                    raise ValueError('Browser export is not available for the selected provider/format')
                self.send_payload(200,mime,payload)
            except WdsComparisonError as exc:
                self.send_payload(422,'text/html',wds_recovery(exc))
            except ViewChanged as exc:
                target='/?'+urlencode({'provider':p})
                self.send_payload(409,'text/html',document(
                    f'<section class="card"><h2>Exact bookmark no longer matches</h2><p role="alert">{escape(str(exc))}</p>'
                    f'<p><a href="{escape(target)}">Inspect the current local snapshot separately</a>. Nothing was modified or fetched.</p></section>',p))
            except (ValueError,OSError,KeyError,TypeError,AttributeError,OverflowError,csv.Error) as exc:
                detail=str(exc) if isinstance(exc,ValueError) else 'Snapshot unavailable or invalid. Import an authorized file or use WDS refresh if available.'
                if p=='comparables':
                    self.send_payload(400,'text/html',comparables.page(document,None,None,False,detail))
                else:
                    self.unavailable(p,400,detail)

        def do_POST(self):
            if not self.trusted_host() or self.headers.get_all('Origin',[])!=[f'http://127.0.0.1:{self.server.server_port}']:
                self.send_error(403);return
            if self.path not in ('/refresh-wds','/save-view','/save-comps') or state is None:
                self.send_error(404);return
            if self.headers.get_content_type()!='application/x-www-form-urlencoded' or self.headers.get('Transfer-Encoding'):
                self.send_error(415);return
            p='statcan-wds' if self.path=='/refresh-wds' else 'comparables' if self.path=='/save-comps' else DEFAULT
            try:
                lens=self.headers.get_all('Content-Length',[])
                if len(lens)!=1 or not lens[0].isdecimal() or not 0<int(lens[0])<=3072:
                    self.send_error(413);return
                f=parse_qs(self.rfile.read(int(lens[0])).decode('utf-8'),max_num_fields=2)
                if set(f)!={'view'} or len(f['view'])!=1 or len(f['view'][0])>2048:
                    raise ValueError('Malformed local view action')
                q=f['view'][0]
                if self.path=='/save-comps':
                    valid=parse_qs(q,keep_blank_values=True,max_num_fields=24)
                    if valid.get('provider')!=['comparables']:
                        raise ValueError('Only a property-comparables scenario may be pinned here')
                    r,h=comparables.save(state,valid)
                    self.send_payload(200,'text/html',comparables.page(document,r,h,True))
                elif self.path=='/save-view':
                    if any(k in parse_qs(q,max_num_fields=20) for k in ('pin','use_saved','format')):
                        raise ValueError('Save an ordinary provider view as a preset; exact bookmarks use the local browser link.')
                    data=from_view(q,state,False)
                    p=data['provider']
                    old=saved_views(state)
                    state.mkdir(mode=0o700,parents=True,exist_ok=True)
                    old[p]=q
                    wds_refresh.atomic(state/'rental-market-views.json',json.dumps(old,sort_keys=True).encode())
                    data['operator_notice']='Saved the current selection, search, dates and horizon as a preset. It can follow the latest local snapshot; use an exact bookmark to pin evidence.'
                    self.send_payload(200,'text/html',page(data))
                else:
                    valid=parse_qs(q,max_num_fields=20)
                    if valid.get('provider')!=['statcan-wds']:
                        raise ValueError('Only the official WDS tab may request this refresh')
                    try:
                        r=wds_refresh.refresh(state)
                        notice=('Verified source event; the WDS snapshot was '+r['state']+'.')
                        status=200
                    except wds_refresh.Refused as exc:
                        notice=str(exc)
                        status=429 if exc.kind in ('cooldown','rate_limited') else 503
                    try:
                        data=from_view(q,state,False)
                    except (ValueError,OSError,KeyError,TypeError):
                        data=from_view('provider=statcan-wds',state,False)
                    data['operator_notice']=notice
                    self.send_payload(status,'text/html',page(data))
            except (ValueError,OSError,KeyError,TypeError,AttributeError,OverflowError,csv.Error) as exc:
                self.unavailable(p,400,str(exc) if isinstance(exc,ValueError) else 'The locally cached source is unavailable. Use a valid local import.')

        def log_message(self, fmt, *args):
            pass
    class LocalServer(HTTPServer):
        def get_request(self):
            connection,address=super().get_request()
            connection.settimeout(4)
            return connection,address

    with LocalServer(('127.0.0.1',port),Handler) as http:
        print(f'F02 listening on http://127.0.0.1:{http.server_port}',flush=True)
        http.serve_forever()


def main(argv):
    p=argparse.ArgumentParser(prog='f02.py',description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('providers',help='List providers, status, units and source terms')
    for command in ('import','refresh'):
        s=sub.add_parser(command,help='Import an operator-downloaded CSV and replace the last-known-good private snapshot')
        s.add_argument('--provider',choices=('zillow-zori',*public.PROVIDERS),required=True)
        s.add_argument('--state-dir',type=Path,required=True)
        s.add_argument('--csv',type=Path)
        s.add_argument('--region-id',action='append')
        s.add_argument('--response',type=Path,help='Authorized publisher JSON body only')
        s.add_argument('--metadata',type=Path,help='Matching WDS cube metadata')
        s.add_argument('--year',type=int,help='ACS end year or HUD fiscal year')
        s.add_argument('--entity',help='HUD entity identifier')
        s.add_argument('--vintage',required=True)
    s=sub.add_parser('hud-schedule',help='Import, refresh or verify the exact offline HUD schedule extract')
    s.add_argument('action',choices=('import','refresh','verify'))
    s.add_argument('--state-dir',type=Path,required=True)
    s.add_argument('--extract',type=Path)
    s=sub.add_parser('refresh-wds',help='Explicit official Canada WDS refresh; always honors local cooldown')
    s.add_argument('--state-dir',type=Path,required=True)
    s=sub.add_parser('verify-wds',help='Check exact local WDS data and metadata without connection or exporting rows')
    s.add_argument('--state-dir',type=Path,required=True)
    s.add_argument('--expected-data-sha256',required=True)
    s.add_argument('--expected-metadata-sha256',required=True)
    s.add_argument('--previous',action='store_true')
    s=sub.add_parser('provider-contracts',help='Compare an approved WDS contract and explicitly fictional Zillow-shaped contract, without values')
    s.add_argument('--state-dir',type=Path,required=True)
    s.add_argument('--wds-vector',required=True)
    s.add_argument('--fictional-id',choices=tuple(provider_contracts.FIXTURE_CHOICES),required=True)
    s.add_argument('--previous',action='store_true')
    s.add_argument('--format',choices=('metadata','receipt'),default='metadata')
    s.add_argument('--expect-contract-sha256',help='Require the original browser or terminal audit fingerprint')
    s=sub.add_parser('market',help='View a selected aggregate panel')
    s.add_argument('--provider',choices=ALLOWED,default=DEFAULT)
    s.add_argument('--state-dir',type=Path)
    s.add_argument('--series',action='append')
    s.add_argument('--start'); s.add_argument('--end')
    s.add_argument('--horizon',type=int,choices=robust_replay.HORIZONS,default=1)
    s.add_argument('--search',default='')
    s.add_argument('--published-through',help='WDS-only recorded publisher release screen, YYYY-MM-DDTHH:MM')
    s.add_argument('--previous-wds',action='store_true',help='Read the prior verified WDS cache without promoting it')
    s.add_argument('--format',choices=('json','html','csv'),default='json')
    s.add_argument('--private-output',action='store_true',help='Acknowledge US output is for private analysis')
    s=sub.add_parser('import-comps',help='Register an authorized anonymized property observation CSV for private local use')
    s.add_argument('--state-dir',type=Path,required=True)
    s.add_argument('--csv',type=Path,required=True)
    s.add_argument('--authorized-anonymized',action='store_true')
    s=sub.add_parser('serve',help='Open localhost workspace with attended optional WDS refresh')
    s.add_argument('--state-dir',type=Path)
    s.add_argument('--port',type=int,default=8769)
    a=p.parse_args(argv)
    try:
        if a.command=='providers':
            print(export_json(describe()))
        elif a.command=='import-comps':
            print(export_json(comparables.register(a.state_dir,a.csv,a.authorized_anonymized)))
        elif a.command=='hud-schedule':
            if (a.action=='verify')!=(a.extract is None):
                raise ValueError('Supply --extract only for import or refresh.')
            print(export_json(hud_schedule.run(a.action,a.state_dir,a.extract)))
        elif a.command=='refresh-wds':
            print(export_json(wds_refresh.refresh(a.state_dir)))
        elif a.command=='verify-wds':
            print(export_json(verified_wds_status(a.state_dir,a.previous,a.expected_data_sha256,a.expected_metadata_sha256)))
        elif a.command=='provider-contracts':
            result=provider_contracts.audit(a.state_dir,a.wds_vector,a.fictional_id,a.previous,a.expect_contract_sha256)
            print(export_json(provider_contracts.compact_receipt(result,a.previous) if a.format=='receipt' else result))
        elif a.command in ('import','refresh'):
            if a.provider=='zillow-zori':
                if a.csv is None or not a.region_id or a.response or a.metadata or a.year or a.entity:
                    raise ValueError('Zillow requires --csv and one or more --region-id values')
                result=import_zori(a.state_dir,a.csv,set(a.region_id),a.vintage)
            else:
                if a.response is None or a.csv or a.region_id:
                    raise ValueError('This source requires an authorized JSON --response')
                if a.provider=='statcan-wds':
                    if a.metadata is None or a.year or a.entity:
                        raise ValueError('WDS requires matching metadata only')
                elif a.metadata or (a.entity is not None and a.provider!='hud-fmr'):
                    raise ValueError('Unsupported provider options')
                result=public.install(a.provider,a.state_dir,public.bounded(a.response),a.vintage,
                                      public.bounded(a.metadata) if a.metadata else None,a.year,a.entity)
            print(export_json(result))
        elif a.command=='serve':
            serve(a.port,a.state_dir)
        else:
            if a.provider not in BROWSER_EXPORT and not a.private_output:
                p.error('Confirm US analysis stays private with --private-output')
            r=workspace(a.provider,a.state_dir,a.series or [],a.start,a.end,a.horizon,a.search,a.previous_wds,published_through=a.published_through)
            print({'json':export_json,'html':page,'csv':export_csv}[a.format](r))
    except (ValueError,OSError,KeyError,TypeError,AttributeError,OverflowError,csv.Error) as exc:
        p.error(str(exc))
    except KeyboardInterrupt:
        return
