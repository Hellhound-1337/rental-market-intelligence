"""Pinned two-area public HUD FY2026 schedule: offline, not quotes or a model."""
import csv
import hashlib
from html import escape
import io
from pathlib import Path
from urllib.parse import parse_qs

from .wds_refresh import atomic

SOURCE='https://www.huduser.gov/portal/datasets/fmr/fmr2026/FY2026_FMR_Schedule.pdf'
METHOD='https://www.huduser.gov/portal/datasets/fmr.html'
EXPECTED='e22d4ebbdab2bbe2f601422b2fb5ed54685511def71377e9e1f9ab1a335297bd'
FIXTURE=Path(__file__).with_name('data')/'hud-fy2026-tx.csv'
CACHE='hud-reviewed-fy2026-tx.csv'
FIELDS=['area_id','area_name','area_type','pdf_page','0br','1br','2br','3br','4br']


def read(path):
    with path.open('rb') as f:
        data=f.read(2049)
    if len(data)>2048 or hashlib.sha256(data).hexdigest()!=EXPECTED:
        raise ValueError('Unsupported or altered HUD schedule transcription. Expected the exact reviewed two-area extract.')
    rows=csv.DictReader(io.StringIO(data.decode('ascii')))
    if rows.fieldnames!=FIELDS:
        raise ValueError('Unexpected HUD schedule schema.')
    entries=list(rows)
    if [(r['area_id'],r['area_type'],r['pdf_page']) for r in entries]!=[('austin','MSA','45'),('houston','HMFA','46')]:
        raise ValueError('Unexpected HUD source areas.')
    for r in entries:
        if any(not (0<int(r[k])<10000) for k in FIELDS[4:]):
            raise ValueError('Invalid HUD policy benchmark.')
    return data, entries


def run(action, state, extract=None):
    if not state.is_dir():
        raise ValueError('Use an existing private local state directory.')
    local=state/CACHE
    if action not in ('import','refresh','verify'):
        raise ValueError('Unknown HUD schedule action.')
    if action!='verify':
        data,_=read(extract)
        if action=='import' and local.exists():
            raise ValueError('This cache already exists; use explicit refresh.')
        unchanged=local.exists() and read(local)[0]==data
        if not unchanged:
            atomic(local,data)
    _,rows=read(local)
    return {'action':action,'state':'verified' if action=='verify' else 'unchanged' if unchanged else 'stored',
            'sha256':EXPECTED,'source':SOURCE,'basis':'FY2026 original HUD schedule, 40th percentile gross rent, USD/month','rows':len(rows)}


def page(document, query, state):
    q=parse_qs(query,keep_blank_values=True,max_num_fields=3)
    if set(q)-{'provider','edition','bedrooms'} or any(len(v)!=1 for v in q.values()):
        raise ValueError('Unknown or duplicated HUD schedule control.')
    slot=q.get('edition',['shipped'])[0]; beds=q.get('bedrooms',['all'])[0]
    if slot not in ('shipped','local') or beds not in ('all','0','1','2','3','4'):
        raise ValueError('Select the traced edition and a valid bedroom count.')
    if slot=='local' and state is None:
        raise ValueError('No private HUD state configured. Open the included extract separately; nothing was fetched.')
    path=FIXTURE if slot=='shipped' else state/CACHE
    if not path.is_file():
        raise ValueError('No verified local HUD extract. Import the reviewed source or open the included extract separately.')
    _,rows=read(path)
    selected=range(5) if beds=='all' else [int(beds)]
    opts=lambda k, vals, active: f'<select id="{k}" name="{k}">'+''.join(f'<option value="{v}"'+(' selected' if v==active else '')+f'>{name}</option>' for v,name in vals)+'</select>'
    head=''.join(f'<th scope="col">{b} BR</th>' for b in selected)
    body=''.join(f'<tr><th scope="row">{escape(r["area_name"])} ({r["area_type"]})</th><td><a href="{SOURCE}#page={r["pdf_page"]}">Page {r["pdf_page"]}</a></td>'+''.join(f'<td>USD {int(r[str(b)+"br"]):,}</td>' for b in selected)+'</tr>' for r in rows)
    return document(f'''<section class="card"><h2>U.S. HUD policy benchmarks · FY2026 original schedule</h2>
<p>Published 40th-percentile gross rent estimate, USD/month. This is an archived policy benchmark, not current asking/paid rent, a lease quote, forecast, or guarantee. The schedule edition is associated with October 1, 2025; later revisions and area-specific effective dates are not reconciled.</p>
<p><a href="{METHOD}">U.S. Department of Housing and Urban Development methodology</a>. Austin is an MSA and Houston an HMFA; the two are not pooled with each other, Canada, Zillow or fictional studies.</p>
<form method="get" action="/"><input type="hidden" name="provider" value="hud-schedule"><label for="edition">Extract</label>{opts("edition",[("shipped","Included reviewed extract"),("local","Reopen validated local import")],slot)}<label for="bedrooms">Bedroom count</label>{opts("bedrooms",[("all","All"),*((str(b),str(b)) for b in range(5))],beds)}<button>Show policy benchmarks</button></form>
<p>Exact transcript SHA-256: <code>{EXPECTED}</code>. No API keys or network needed.</p>
<div class="table" tabindex="0"><table><caption>HUD FY2026 original schedule · gross rent USD/month</caption><thead><tr><th scope="col">HUD area and designation</th><th scope="col">Schedule citation</th>{head}</tr></thead><tbody>{body}</tbody></table></div></section>''','hud-schedule')
