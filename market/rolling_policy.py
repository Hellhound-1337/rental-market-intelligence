"""Sequential aggregate evidence: fixed-vintage retrospective replay only."""
from statistics import mean, median
import re

from .robust_replay import METHODS, interval_radius, point_forecasts

TRAIL=16
MIN_SELECTION=8
MIN_POLICY_BAND=8
MIN_EVIDENCE=12


def run(points,season,horizon):
    pattern=re.compile(r'(20[0-9]{2})-(0[1-9]|1[0-2])' if season==12 else r'(20[0-9]{2})Q([1-4])')
    if season not in (4,12): raise ValueError('Rolling policy requires monthly or quarterly period labels')
    def index(label):
        m=pattern.fullmatch(label)
        if m is None: raise ValueError('Unexpected source cadence label')
        return int(m[1])*season+int(m[2])-1
    first=index(points[0][0]) if points else 0
    if any(index(label)!=first+i for i,(label,_) in enumerate(points)):
        raise ValueError('Rolling policy requires an explicit position for each calendar period')
    values=[v for _,v in points]
    candidates=[]   # Comparable scored model forecasts from completed periods only.
    policy=[]
    for target,y in enumerate(values):
        row=point_forecasts(values,target,season,horizon)
        if y is None or row is None:
            continue
        issue=target-horizon
        histories=[(i,p,z) for i,p,z in candidates if issue-TRAIL<i<=issue]
        candidates.append((target,row,y))
        if len(histories)<MIN_SELECTION:
            continue
        winner=min(METHODS,key=lambda m:sum(abs(p[m]-z) for _,p,z in histories))
        comparable=[r for r in policy if issue-TRAIL<r['index']<=issue]
        previous=[abs(r['prediction']-r['actual']) for r in comparable]
        persistence_errors=[abs(r['persistence']-r['actual']) for r in comparable]
        # Policy errors use the model that had actually been selected at each older issue.
        radius=interval_radius(previous) if len(previous)>=MIN_POLICY_BAND else None
        baseline_radius=interval_radius(persistence_errors) if radius is not None else None
        center=row[winner]
        base=row['persistence']
        policy.append(dict(index=target,period=points[target][0],issue_period=points[issue][0],
                           selected=winner,prior_pairs=len(histories),prior_policy_errors=len(previous),
                           actual=y,prediction=center,persistence=row['persistence'],
                           band=None if radius is None else [max(0,center-radius),center+radius],
                           persistence_band=None if baseline_radius is None else
                               [max(0,base-baseline_radius),base+baseline_radius]))
    latest=len(values)-1
    # Report a fixed tail of labeled *calendar positions*; missing periods don't silently expand it.
    tail=policy[-TRAIL:]
    tail=[r for r in tail if latest-TRAIL<r['index']]
    banded=[r for r in tail if r['band'] is not None]
    band_count=len(banded)
    cover=sum(r['band'][0]<=r['actual']<=r['band'][1] for r in banded)
    shift=rolling_change(values,latest)
    reasons=[]
    if len(tail)<MIN_EVIDENCE: reasons.append('Fewer than 12 supported paired target periods in the fixed 16-period tail')
    if band_count<MIN_EVIDENCE: reasons.append('Fewer than 12 rolling intervals with sufficient earlier policy-error support')
    if tail and mean(abs(r['actual']-r['prediction']) for r in tail)>=mean(abs(r['actual']-r['persistence']) for r in tail):
        reasons.append('Rolling selection did not improve on persistence for the same observed targets')
    if band_count>=MIN_EVIDENCE and cover/band_count<.75:
        reasons.append('Descriptive interval coverage fell below the predeclared 75% review threshold')
    if shift is None: reasons.append('Insufficient adjacent eligible observations to assess change')
    elif shift['flagged']: reasons.append('Snapshot ends with a material change in adjacent-period movements')
    return dict(status='No prospective inference' if reasons else 'Retrospective support checks passed; not an as-of validation',
                reasons=reasons,expected_target_periods=min(TRAIL,len(points)),paired_target_periods=len(tail),
                band_target_periods=band_count,inside=cover,policy_mae=round(mean(abs(r['actual']-r['prediction']) for r in tail),3) if tail else None,
                persistence_mae=round(mean(abs(r['actual']-r['persistence']) for r in tail),3) if tail else None,
                mean_band_width=round(mean(r['band'][1]-r['band'][0] for r in banded),3) if band_count else None,
                uncertainty_comparison=compare_bands(banded),change=shift,rows=[{k:v for k,v in r.items() if k!='index'} for r in tail])


def compare_bands(rows):
    # Central 80% interval score: width plus 2/alpha times any miss distance.
    def summary(key):
        widths, scores, inside = [], [], 0
        for row in rows:
            low, high = row[key]
            y = row['actual']
            width = high-low
            widths.append(width)
            scores.append(width+10*max(0,low-y,y-high))
            inside += low <= y <= high
        return dict(inside=inside, mean_width=round(mean(widths),3),
                    mean_interval_score=round(mean(scores),3))
    n = len(rows)
    return dict(targets=n, minimum_targets=MIN_EVIDENCE, interval_level=.8,
                status=('Withheld comparison: fewer than 12 identical banded targets' if n<MIN_EVIDENCE else
                        'Descriptive same-target comparison only; dependence and source revisions preclude a prospective claim'),
                rolling=summary('band') if n>=MIN_EVIDENCE else None,
                persistence=summary('persistence_band') if n>=MIN_EVIDENCE else None)


def rolling_change(values,latest):
    def adjacent(start,end):
        return [values[i]-values[i-1] for i in range(max(1,start),end+1)
                if values[i] is not None and values[i-1] is not None]
    before=adjacent(latest-15,latest-6)
    after=adjacent(latest-5,latest)
    if len(before)<6 or len(after)<4:
        return None
    old=median(before); new=median(after)
    limit=max(10,2*median(abs(x-old) for x in before))
    return dict(earlier_pairs=len(before),recent_pairs=len(after),earlier_median_step=old,recent_median_step=new,
                movement_threshold=limit,flagged=abs(new-old)>limit)


def event(provider,snapshot):
    receipt=snapshot.get('refresh_receipt')
    if provider=='statcan-wds':
        same=bool(receipt and receipt.get('state') in ('updated','unchanged') and
                  receipt.get('snapshot_sha256')==snapshot.get('snapshot_sha256') and
                  receipt.get('metadata_sha256')==snapshot.get('metadata_sha256') and
                  receipt.get('publisher_release_time')==snapshot.get('publisher_release_time'))
        if same: text='Latest successful refresh receipt matches these exact data and metadata bytes and publisher release.'
        elif receipt and receipt.get('state') in ('updated','unchanged'):
            text='Latest successful refresh refers to a different snapshot. It is not the provenance of this view.'
        elif receipt: text='Latest attempt did not verify this view. Previously validated cache remains distinct from that attempt.'
        else: text='No local refresh receipt for this snapshot; operator-import provenance only.'
    elif provider=='zillow-zori':
        same=False
        text='Operator-imported Zillow Research vintage; no automated refresh or verified publication/as-of time.'
    else:
        same=False
        text='No matching publisher refresh receipt is established for this viewed snapshot.'
    return dict(matches_view=same,kind=receipt.get('state') if provider=='statcan-wds' and receipt else None,
                attempted_at=receipt.get('attempt_utc') if provider=='statcan-wds' and receipt else None,statement=text)
