"""Availability screening of recorded WDS row timestamps; not as-of reconstruction."""
from collections import Counter
from .public_providers import wds_stamp


def apply(series,cutoff):
    at=wds_stamp(cutoff)
    points=[]
    replay=[]
    verdicts={}
    details={}
    allowed=set()
    for period,value in series['points']:
        d={**series['details'].get(period,{})}
        release=d.get('release_time_source')
        if release is None:
            reason='No recorded publisher release'
        elif wds_stamp(release)>at:
            reason='Recorded publisher release after cutoff'
        elif value is None:
            reason='Unavailable in selected source'
        elif d.get('status_code')==7:
            reason='E quality; display only'
            allowed.add(period)
        else:
            reason='Admitted by recorded release and quality'
            allowed.add(period)
        verdicts[period]=reason
        if period not in allowed:
            d['status']=reason
        d['release_screen']=reason
        details[period]=d
        points.append((period,value if period in allowed else None))
    last=None
    for period,value in series['replay_points']:
        replay.append((period,value if period in allowed else None))
        if period in allowed and value is not None: last=len(replay)
    return {**series,'points':points,'replay_points':replay[:last] if last is not None else [],
            'details':details,'publisher_verdicts':verdicts}


def count(verdicts,visible):
    return dict(sorted(Counter(verdicts[p] for p,_ in visible).items()))
