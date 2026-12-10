"""F02: fictional nightly asking-price scenarios, not a price recommender."""
import argparse, html, json, math, random, statistics
from collections import namedtuple
R=namedtuple('Listing','zone month beds baths km entire ask')
def fixtures():
    rng=random.Random(8021)
    for zone,offset in [('Aster',1),('Beryl',-3),('Cedar',5),('Dune',6),('Elm',-6)]:
        for m in range(1,10):
            for _ in range(20):
                b,a=rng.randrange(1,5),rng.randrange(1,4)
                k=round(rng.uniform(.3,14),1); e=rng.random()<.68
                p=62+29*b+16*a-3.7*k+35*e+offset+.6*m+rng.gauss(0,9)
                yield R(zone,m,b,a,k,e,round(max(35,p),2))
def split(rs):
    return ([r for r in rs if r.month<=5 and r.zone in ('Aster','Beryl','Cedar')],
            [r for r in rs if 6<=r.month<=7 and r.zone=='Dune'],
            [r for r in rs if 8<=r.month<=9 and r.zone=='Elm'])
def x(r):
    return (1,r.beds,r.baths,r.km/5,int(r.entire))
def fit(rs):
    data=[(x(r),r.ask) for r in rs]
    n=5
    A=[[sum(v[i]*v[j] for v,y in data)+int(i==j and i!=0) for j in range(n)]+
       [sum(v[i]*y for v,y in data)] for i in range(n)]
    for i in range(n):
        pivot=max(range(i,n),key=lambda j:abs(A[j][i]))
        A[i],A[pivot]=A[pivot],A[i]; div=A[i][i]
        if abs(div)<1e-10: raise ValueError('singular regression')
        A[i]=[v/div for v in A[i]]
        for j in range(n):
            if j!=i:
                m=A[j][i]; A[j]=[v-m*w for v,w in zip(A[j],A[i])]
    return [r[-1] for r in A]
def predict(r,b):
    return max(0,sum(v*w for v,w in zip(x(r),b)))
def band(rs,b):
    e=sorted(abs(predict(r,b)-r.ask) for r in rs)
    return e[min(len(e),math.ceil(.9*(len(e)+1)))-1]
def report(q,rs=None):
    tr,ca,te=split(list(fixtures()) if rs is None else rs)
    b=fit(tr); rad=band(ca,b); pt=predict(q,b)
    med=statistics.median(r.ask for r in tr)
    err=[abs(predict(r,b)-r.ask) for r in te]
    nn=sorted(tr,key=lambda r:abs(r.beds-q.beds)/3+abs(r.baths-q.baths)/2+
              abs(r.km-q.km)/14+int(r.entire!=q.entire))[:5]
    return dict(scope='Fictional advertised asking prices only; not booked price, realized revenue, or pricing advice.',
                split='Train Aster/Beryl/Cedar months 1–5; calibrate Dune months 6–7; test unseen Elm months 8–9.',
                fit_count=len(tr), calibration_count=len(ca), test_count=len(te),
                mae=round(statistics.mean(err),4), baseline_mae=round(statistics.mean(abs(med-r.ask) for r in te),4),
                nominal=.9, covered=sum(e<=rad for e in err), half_width=round(rad,6),
                interval_note='Empirical residual band; geographic and temporal shift mean nominal coverage is not guaranteed.',
                scenario=q._asdict(), asking_point=round(pt,2), asking_range=[round(max(0,pt-rad),2),round(pt+rad,2)],
                one_more_bed=round(predict(q._replace(beds=q.beds+1),b)-pt,2) if q.beds<4 else None,
                coefficients=dict(zip(('intercept','beds','baths','five_km','entire'),[round(v,6) for v in b])),
                comparables=[r._asdict() for r in nn])

def render(r):
    esc=lambda s:html.escape(str(s))
    cols=('zone','beds','baths','km','entire','ask')
    labels=('Fictional zone','Beds','Baths','Distance, km','Entire unit','Asking USD/night')
    th=''.join('<th scope="col">'+esc(v)+'</th>' for v in labels)
    body=''.join('<tr>'+''.join('<td>'+esc(c[k])+'</td>' for k in cols)+'</tr>' for c in r['comparables'])
    p=r['asking_point']; lo,hi=r['asking_range']; q=r['scenario']; d=r['one_more_bed']
    delta=f'USD {d:.2f}' if d is not None else 'not estimated outside the fitted range'
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>F02: Rental asking-price scenarios</title>
<style>body{{font:16px/1.55 system-ui;color:#172033;max-width:60rem;margin:2rem auto;padding:0 1rem}}p{{color:#475569}} th,td{{padding:.5rem;text-align:left;border-bottom:1px solid #64748b}}caption{{text-align:left;font-weight:bold}} .scroll{{overflow:auto}} .scroll:focus{{outline:2px solid #1d4ed8}}</style></head>
<body><main><h1>F02: Rental asking-price scenarios</h1><p>{esc(r['scope'])}</p><h2>Scenario</h2>
<p>{q['beds']} beds, {q['baths']} baths, {q['km']} km, {'entire unit' if q['entire'] else 'shared unit'}.</p>
<p><strong>USD {p:.2f} per night</strong>; empirical band USD {lo:.2f}–{hi:.2f}. One more bed: {delta}. Association only, not a causal effect.</p>
<h2>Held-out evaluation</h2><p>MAE USD {r['mae']:.2f}; training-median baseline USD {r['baseline_mae']:.2f}. Nominal 90% band covered {r['covered']}/{r['test_count']}.</p><p>{esc(r['split'])} {esc(r['interval_note'])}</p>
<h2>Comparables</h2><div class="scroll" tabindex="0" aria-label="Scrollable table of fictional comparable listings"><table><caption>Training examples only</caption><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div></main></body></html>
"""
def checks(q):
    rs=list(fixtures()); rep=report(q,rs); tr,ca,te=split(rs)
    assert rs==list(fixtures()) and len(rs)==900
    assert list(map(len,(tr,ca,te)))==[300,40,40]
    for key in ('zone','month'):
        s=[{getattr(r,key) for r in grp} for grp in (tr,ca,te)]
        assert all(not s[i]&s[j] for i,j in ((0,1),(0,2),(1,2)))
    changed=[r._replace(ask=r.ask+999) if r in te else r for r in rs]
    r2=report(q,changed)
    assert all(r2[k]==rep[k] for k in ('coefficients','half_width','asking_point','comparables'))
    assert rep['mae']<rep['baseline_mae']
    assert all(r['month']<=5 and r['zone'] in ('Aster','Beryl','Cedar') for r in rep['comparables'])
    assert report(q._replace(beds=4),rs)['one_more_bed'] is None
    assert '<caption>Training examples only</caption>' in render(rep)
    assert rep['asking_range'][0]<=rep['asking_point']<=rep['asking_range'][1]
    return rep
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--beds',type=int,choices=range(1,5),default=2)
    p.add_argument('--baths',type=int,choices=range(1,4),default=1)
    p.add_argument('--km',type=float,default=4.5)
    p.add_argument('--shared',action='store_true')
    p.add_argument('--format',choices=('json','html'),default='json')
    p.add_argument('--self-test',action='store_true')
    a=p.parse_args()
    if not .3<=a.km<=14: p.error('distance must be between 0.3 and 14 km')
    q=R('Fictional scenario',9,a.beds,a.baths,a.km,not a.shared,None)
    r=checks(q) if a.self_test else report(q)
    if a.self_test: r['checks_passed']=10
    print(render(r) if a.format=='html' else json.dumps(r,indent=2,allow_nan=False))
if __name__=='__main__':
    import sys
    if len(sys.argv)>1 and sys.argv[1] in {'providers','import','refresh','market','serve','refresh-wds','import-comps','verify-wds','provider-contracts','hud-schedule'}:
        from market.workspace import main as market_main
        market_main(sys.argv[1:])
    else:
        main()

