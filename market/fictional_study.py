"""Explicit fictional R03 regression through the primary local workbench."""
from html import escape
from urllib.parse import parse_qs

from f02 import R, report

FIELDS = ('beds', 'baths', 'km', 'unit')
DEFAULTS = ('2', '2', '4.5', 'entire')


def page(document, query):
    args = parse_qs(query, keep_blank_values=True, max_num_fields=5)
    if set(args)-{'provider', *FIELDS} or any(len(v)!=1 for v in args.values()):
        raise ValueError('Use each fictional scenario control once.')
    picked = tuple(args.get(k, [v])[0] for k, v in zip(FIELDS, DEFAULTS))
    b, a, k, unit = map(escape, picked)
    form = f'''<section class="card"><h2>Fictional nightly asking-price study</h2>
<p>This authored training study is separate from the monthly property-comparable tool and from observed market aggregates. Do not enter an address or use these results to price a listing.</p>
<form method="get" action="/"><input type="hidden" name="provider" value="fictional-study">
<label for="study-beds">Bedrooms</label><input id="study-beds" name="beds" type="number" required min="1" max="4" value="{b}">
<label for="study-baths">Bathrooms</label><input id="study-baths" name="baths" type="number" required min="1" max="3" value="{a}">
<label for="study-km">Center distance (km)</label><input id="study-km" name="km" type="number" required min="0.3" max="14" step="0.1" value="{k}">
<label for="study-unit">Unit type</label><select id="study-unit" name="unit"><option value="entire"{" selected" if unit=="entire" else ""}>Entire unit</option><option value="shared"{" selected" if unit=="shared" else ""}>Shared unit</option></select>
<button>Run fictional study</button></form></section>'''
    if not (set(args) & set(FIELDS)):
        return 200, document(form+'<p>No scenario run yet.</p>','fictional-study')
    try:
        if set(FIELDS)-args.keys():
            raise ValueError
        beds, baths, km = int(b), int(a), float(k)
        if not (1<=beds<=4 and 1<=baths<=3 and .3<=km<=14 and unit in ('entire','shared')):
            raise ValueError
    except ValueError:
        return 422, document(form+'<p role="alert">Use 1–4 bedrooms, 1–3 bathrooms, 0.3–14 km and a valid unit type. No study was run.</p>','fictional-study')
    r=report(R('Fictional scenario',9,beds,baths,km,unit=='entire',None))
    low,high=r['asking_range']
    names={'intercept':'Intercept (not a valid listing by itself)','beds':'One more bedroom','baths':'One more bathroom','five_km':'Five more km','entire':'Entire vs shared unit'}
    rows=''.join(f'<tr><th scope="row">{names[key]}</th><td>{v:+.2f}</td></tr>' for key,v in r['coefficients'].items())
    cs=''.join(f'<tr><td>{x["zone"]}</td><td>{x["month"]}</td><td>{x["beds"]}</td><td>{x["baths"]}</td><td>{x["km"]:.1f}</td><td>{"Entire" if x["entire"] else "Shared"}</td><td>{x["ask"]:.2f}</td></tr>' for x in r['comparables'])
    panel=f'''<section class="card"><h2>Fictional scenario result</h2>
<p><strong>USD {r["asking_point"]:.2f} per night</strong>; empirical 90% band USD {low:.2f}–{high:.2f}. Fictional asking prices, not paid rent or realized revenue.</p>
<h3>Geographic and time holdout</h3><p>{escape(r["split"])} Held-out MAE USD {r["mae"]:.2f} versus USD {r["baseline_mae"]:.2f} for the training median; band included {r["covered"]}/{r["test_count"]} held-out outcomes. {escape(r["interval_note"])}</p>
<div class="table" tabindex="0"><table><caption>Signed ridge feature contributions: associations, not effects</caption><thead><tr><th scope="col">Input change</th><th scope="col">Change in fictional USD/night</th></tr></thead><tbody>{rows}</tbody></table></div>
<div class="table" tabindex="0"><table><caption>Fictional comparables from training only</caption><thead><tr>{''.join(f'<th scope="col">{x}</th>' for x in ('Zone','Relative month','Beds','Baths','Distance (km)','Unit','Asking USD/night'))}</tr></thead><tbody>{cs}</tbody></table></div></section>'''
    return 200, document(form+panel,'fictional-study')
