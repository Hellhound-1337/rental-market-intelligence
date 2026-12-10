"""Second replay: same origins and evidence for all models; no future targets."""
from __future__ import annotations
import math
from statistics import mean, median

METHODS=('persistence','seasonal_naive','damped_local_trend','seasonal_level_adjusted')
HORIZONS=(1,2,4)


def point_forecasts(values,target,season,horizon):
    at=target-horizon
    if at<season+3 or target-season>at:
        return None
    known=[(i,values[i]) for i in range(max(0,at-7),at+1) if values[i] is not None]
    if len(known)<4 or at-known[-1][0]>2 or values[target-season] is None:
        return None
    latest,prior=known[-1]
    rates=[(b-a)/(j-i) for (i,a),(j,b) in zip(known,known[1:])]
    differences=[v-values[i-season] for i,v in known if i>=season and values[i-season] is not None]
    if len(differences)<2:
        return None
    return dict(zip(METHODS,(prior,values[target-season],
                  max(0,prior+0.7*median(rates)*(target-latest)),
                  max(0,values[target-season]+0.5*median(differences)))))


def interval_radius(res,tier=.80):
    if len(res)<6:
        return None
    k=min(len(res),math.ceil((len(res)+1)*tier))
    return sorted(res)[k-1]


def evaluate(points,season,horizon,*,calibration_metrics=False):
    if horizon not in HORIZONS or horizon>season:
        raise ValueError('Select one, two or four reporting periods')
    vals=[v for _,v in points]; n=len(vals)
    H=max(6,season//2)
    C=max(8,season)
    first=n-H
    cal_end=first-horizon
    cal_start=max(0,cal_end-C+1)
    measured=[]
    for j in range(max(season+4,cal_start),n):
        forecasts=point_forecasts(vals,j,season,horizon)
        if forecasts is None or vals[j] is None:
            continue
        errors={k:v-vals[j] for k,v in forecasts.items()}
        measured.append((j,errors,forecasts,vals[j]))
    calibration=[r for r in measured if cal_start<=r[0]<=cal_end]
    holdout=[r for r in measured if r[0]>=first]
    out={'horizon':horizon,'calibration_n':len(calibration),'holdout_n':len(holdout),
         'planned_holdout_periods':min(n,H),'method_list':list(METHODS),
         'calibration_through':points[cal_end][0] if 0<=cal_end<n else None,
         'holdout_from':points[max(first,0)][0] if n else None,'band_nominal':.8,
         'method_selection':'Lowest calibration MAE; ties resolved in the displayed method order; no selection on holdout.',
         'availability':'At target t, information stops at t−h. Source quality exclusions stay gaps. An earlier revised source snapshot is not available here; this is not vintage-aware forecasting.'}
    if calibration_metrics:
        out['calibration_mae']={m:round(mean(abs(r[1][m]) for r in calibration),3)
                                for m in METHODS} if len(calibration)>=6 else {}
    if len(calibration)<6 or len(holdout)<3:
        return {**out,'status':'Withheld: too few shared chronological targets, including quality exclusions','models':{}}
    chosen=min(METHODS,key=lambda m:sum(abs(r[1][m]) for r in calibration))
    initial=[abs(r[1][chosen]) for r in calibration]
    fixed=interval_radius(initial)
    candidates={}
    for m in METHODS:
        err=[r[1][m] for r in holdout]
        candidates[m]={'mae':round(mean(abs(e) for e in err),3),'bias':round(mean(err),3),
            'smape_pct':round(100*mean(2*abs(r[1][m])/max(1,r[2][m]+r[3]) for r in holdout),3)}
    rows=[]
    for j,error,p,y in holdout:
        memory=[abs(r[1][chosen]) for r in measured if j-horizon-C+1<=r[0]<=j-horizon]
        rolling=interval_radius(memory)
        center=p[chosen]
        bounds=lambda radius:[max(0,center-radius),center+radius] if radius is not None else None
        rows.append({'period':points[j][0],'through_period':points[j-horizon][0],'actual':y,
                     'forecasts':{k:round(v,3) for k,v in p.items()},'fixed_band':bounds(fixed),
                     'rolling_band':bounds(rolling)})
    def quality(k):
        pairs=[(r['actual'],r[k]) for r in rows if r[k] is not None]
        return {'n':len(pairs),'covered':sum(lo<=y<=hi for y,(lo,hi) in pairs),
                'mean_width':round(mean(hi-lo for _,(lo,hi) in pairs),3) if pairs else None}
    t=max(0,first)
    left=[vals[j]-vals[j-1] for j in range(1,t) if vals[j] is not None and vals[j-1] is not None]
    right=[vals[j]-vals[j-1] for j in range(max(1,t),n) if vals[j] is not None and vals[j-1] is not None]
    warning=(abs(median(right)-median(left))>max(10,median(abs(x) for x in left)) if len(left)>=6 and len(right)>=3 else None)
    return {**out,'status':'Comparable historical targets; low support, descriptive bands only' if min(len(calibration),len(holdout))<12 else
            'Comparable historical targets; no prospective coverage guarantee',
            'selected':chosen,'models':candidates,'fixed_band':quality('fixed_band'),'rolling_band':quality('rolling_band'),
            'holdout_change_diagnostic':warning,'rows':rows}
