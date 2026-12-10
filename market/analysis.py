"""Chronological aggregate replay; models compete on identical test targets."""
import math
import statistics

MODELS=('persistence','seasonal','local_trend')


def scores(points, period, prospective=True):
    n=len(points)
    values=[v for _,v in points]
    structure_length=2*period
    calibration_start=max(structure_length, n-2*period)
    holdout_start=n-period
    errors=[]
    dev_errors=[]
    rows=[]

    def predictions(i):
        window=values[max(0,i-5):i]
        if len(window)<5 or i<period or None in window or values[i-period] is None:
            return None
        # Five preceding values; LS slope uses centered x=-2,-1,0,1,2.
        slope=sum((j-2)*v for j,v in enumerate(window))/10
        trend=max(0,statistics.mean(window)+3*slope)
        return dict(zip(MODELS,(window[-1],values[i-period],trend)))

    for i in range(calibration_start,n):
        p=predictions(i)
        if p is None or values[i] is None:
            continue
        error={m:p[m]-values[i] for m in MODELS}
        if i<holdout_start:
            dev_errors.append(error)
        else:
            errors.append(error)
            rows.append(dict(period=points[i][0], observed=values[i], predicted=p))
    if min(len(dev_errors),len(errors))<max(4,period//2):
        return {'status':'Withheld: insufficient complete chronological calibration and holdout pairs',
                'calibration_n':len(dev_errors),'holdout_n':len(errors)}
    pick=min(MODELS,key=lambda m: sum(abs(r[m]) for r in dev_errors))
    # Fixed time-split, conservative residual order statistic; no guarantee under shift.
    rank=min(len(dev_errors),math.ceil(.8*(len(dev_errors)+1)))
    radius=sorted(abs(r[pick]) for r in dev_errors)[rank-1]
    available=predictions(n) if prospective else None
    candidates=({m:{'mae':round(statistics.mean(abs(r[m]) for r in errors),2),
                    'bias_prediction_minus_actual':round(statistics.mean(r[m] for r in errors),2)}
                 for m in MODELS})
    coverage=sum(abs(r[pick])<=radius for r in errors)
    nonzero=[abs(values[i]-values[i-1]) for i in range(1,n)
             if values[i] is not None and values[i-1] is not None]
    shift=None
    if len(nonzero)>=2*period:
        past=statistics.median(nonzero[:-period])
        recent=statistics.median(nonzero[-period:])
        shift=recent>2*max(past,.01)
    return {'status':'Historical replay on revised snapshot; low confidence' if len(dev_errors)<12 or shift or not prospective else
                     'Historical replay on one revised source vintage, not real-time vintage simulation',
            'calibration_n':len(dev_errors),'holdout_n':len(errors),'selected':pick,'models':candidates,
            'radius':round(radius,2),'interval_width':round(2*radius,2),'holdout_covered':coverage,
            'median_change_shift_warning':shift,'rows':rows,
            'next_month_scenario': None if available is None else {
                'method':pick,'estimate':round(available[pick],2),
                'historical_error_scenario':[round(max(0,available[pick]-radius),2),round(available[pick]+radius,2)],
                'note':'One-period scenario from last complete endpoint, not a coverage guarantee or property estimate.'}}
