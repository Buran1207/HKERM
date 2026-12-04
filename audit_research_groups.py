"""Read-only research classification diagnostics on the repository's real EOD tables.
Optional: python audit_research_groups.py --out classification_audit
No network, no production writes. Correlation is not a rule for reclassifying stocks.
"""
from pathlib import Path
import argparse
import numpy as np
import pandas as pd
from hkerm_groups import research_view
from hkerm_rotation import rrg_coordinates

ROOT=Path(__file__).resolve().parent

def audit(p,m,t,b):
    s,master,tax=research_view(p,m,t,b)
    cal=pd.DatetimeIndex(b.date.sort_values().unique());last=cal[-1]
    closes=p.pivot(index='date',columns='code',values='close').reindex(cal)
    closes=closes.where(closes.gt(0)&np.isfinite(closes))
    stock_ret=closes.pct_change(fill_method=None)
    bm=b.set_index('date').close.reindex(cal).pct_change(fill_method=None)
    excess=stock_ret.sub(bm,axis=0)
    sr=s.pivot(index='date',columns='sector_id',values='excess_1').reindex(cal)
    current=s.loc[s.date==last].set_index('sector_id')
    rr=rrg_coordinates(s,b);latest=rr[rr.date==last].set_index('sector_id')
    records=[];pairs=[]
    for sid,g in master.groupby('sector_id'):
        x={'asof':last.date().isoformat(),'sector_id':sid,'sector':g.sector.iloc[0],'universe_n':len(g),'valid_1d_n':int(current.loc[sid,'n_1']), 'largest_start_cap_weight':current.loc[sid,'concentration_1'],'rrg_x':latest.loc[sid,'x'],'rrg_y':latest.loc[sid,'y']}
        for h in (20,60,120):
            # require the entire requested calendar window and at least 80% paired observations
            x[f'available_{h}d_sessions']=min(h,max(len(cal)-1,0))
            if len(cal)-1<h:
                x[f'within_excess_corr_{h}d']=np.nan;x[f'valid_pairs_{h}d']=0;continue
            z=excess.reindex(columns=g.code).tail(h);cm=z.corr(min_periods=int(np.ceil(.8*h))).to_numpy();v=cm[np.triu_indices(len(cm),1)];v=v[np.isfinite(v)]
            x[f'within_excess_corr_{h}d']=float(v.mean()) if len(v) else np.nan;x[f'valid_pairs_{h}d']=len(v)
        records.append(x)
    for h in (20,60,120):
        if len(cal)-1<h:continue
        cm=sr.tail(h).corr(min_periods=int(np.ceil(.8*h)))
        for i,a in enumerate(cm.index):
            for c in cm.index[i+1:]:
                v=cm.loc[a,c]
                if pd.notna(v):pairs.append({'window':h,'sector_a':a,'sector_b':c,'excess_corr':v})
    return pd.DataFrame(records),pd.DataFrame(pairs,columns=['window','sector_a','sector_b','excess_corr'])

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--out',default='classification_audit');args=ap.parse_args()
    out=Path(args.out).resolve();data=ROOT/'data'
    if out==ROOT or out==data or data in out.parents:raise ValueError('Output must be outside the production data directory and repo root')
    p=pd.read_csv(data/'stock_daily.csv.gz',dtype={'code':str},parse_dates=['date']);m=pd.read_csv(data/'stock_master.csv',dtype={'code':str,'sector_id':str});t=pd.read_csv(data/'taxonomy.csv',dtype={'sector_id':str});b=pd.read_csv(data/'benchmark.csv',parse_dates=['date'])
    a,pairs=audit(p,m,t,b);out.mkdir(parents=True,exist_ok=True)
    a.to_csv(out/'sector_quality.csv',index=False,encoding='utf-8-sig');pairs.to_csv(out/'sector_correlations.csv',index=False,encoding='utf-8-sig');print(f'Classification audit: {len(a)} sectors, through {b.date.max().date()}; outputs {out}')
if __name__=='__main__':main()
