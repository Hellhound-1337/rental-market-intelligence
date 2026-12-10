"""Matched same-indicator Canadian geography comparisons; descriptive only."""
from decimal import Decimal
import re
from statistics import median

Q=re.compile(r'(20[0-9]{2})Q([1-4])')


def period_index(q):
    m=Q.fullmatch(q)
    if not m: raise ValueError('Matched Canadian comparison requires quarterly period labels')
    return int(m[1])*4+int(m[2])-1


def source_values(series):
    out={}
    for period,value in series['points']:
        index=period_index(period)
        if index in out: raise ValueError('Duplicate WDS period in selected series')
        detail=series['details'].get(period,{})
        status_code=detail.get('status_code')
        if value is not None and status_code==7:
            reason='E quality; display only'
        elif value is None:
            reason=detail.get('status','Unavailable')
        else:
            reason=None
        out[index]=(period,Decimal(str(value)) if reason is None and value is not None else None,reason)
    return out


def study(series,anchor=None):
    if anchor is not None and anchor not in {s['id'] for s in series}:
        raise ValueError('Choose a comparison anchor from the selected Canadian series')
    if len(series)<2:
        return None
    if len({s['source_measure'] for s in series})!=1 or len({s['category'] for s in series})!=1:
        raise ValueError('Paired WDS results require an identical measure and rental category')
    reference=next((s for s in series if s['id']==anchor),series[0])
    base=source_values(reference)
    result={'anchor':reference['id'],'anchor_name':reference['name'],'pairs':[]}
    for s in series:
        if s['id']==reference['id']:continue
        data=source_values(s)
        keys=sorted(base.keys()|data.keys())
        b=lambda i:base.get(i,(None,None,'Outside anchor coverage'))
        o=lambda i:data.get(i,(None,None,'Outside comparison coverage'))
        rows=[];valid={}
        for i in keys:
            p,x,reason1=b(i)
            q,y,reason2=o(i)
            matched=x is not None and y is not None
            gap=y-x if matched else None
            if matched: valid[i]=(x,y)
            def changes(lag):
                if not matched or i-lag not in valid:
                    return None
                a,c=valid[i-lag]
                if a<=0 or c<=0:return None
                change=lambda later,earlier:float(round((later/earlier-1)*100,4))
                return dict(anchor_pct=change(x,a),market_pct=change(y,c))
            rows.append(dict(period=p or q,anchor=float(x) if x is not None else None,
                             market=float(y) if y is not None else None,
                             anchor_status=reason1 or 'Admitted',market_status=reason2 or 'Admitted',
                             gap_cad=float(gap) if gap is not None else None,
                             qoq=changes(1),yoy=changes(4)))
        evaluated=[r for r in rows if r['gap_cad'] is not None]
        result['pairs'].append(dict(series=s['id'],name=s['name'],possible=len(rows),matched=len(evaluated),
             latest=evaluated[-1] if evaluated else None,median_gap=median(r['gap_cad'] for r in evaluated) if evaluated else None,rows=rows))
    return result
