"""HKERM V1.5: fixed 38 research sectors, stock-level mapping; data ingestion unchanged."""
from pathlib import Path
import hashlib
import numpy as np
import pandas as pd
import re

BASE=Path(__file__).resolve().parent
# Cache token also changes when the two classification tables are edited.
GROUP_VERSION='research38_v1_5_'+hashlib.sha256((BASE/'RESEARCH_GROUPS.csv').read_bytes()+(BASE/'STOCK_CLASSIFICATION.csv').read_bytes()).hexdigest()[:16]


def classification_tables():
    groups=pd.read_csv(BASE/'RESEARCH_GROUPS.csv',dtype={'group_id':str,'group_name':str,'industry':str})
    stock=pd.read_csv(BASE/'STOCK_CLASSIFICATION.csv',dtype=str,keep_default_na=False)
    if len(groups)!=38 or groups.group_id.duplicated().any() or groups.group_name.duplicated().any() or groups.industry.nunique()!=13:
        raise ValueError('Expected 38 research sectors in 13 industries')
    if len(stock)!=581 or stock.code.duplicated().any() or set(stock.group_id)!=set(groups.group_id):
        raise ValueError('Expected 581 uniquely classified securities and 38 populated research sectors')
    if not (groups.group_id.map(stock.group_id.value_counts())==groups.stock_count).all():
        raise ValueError('Research sector member counts do not match stock classification')
    chk=stock.merge(groups,on='group_id',suffixes=('_stock','_group'),validate='many_to_one')
    for field in ('industry','group_name'):
        if not chk[f'{field}_stock'].eq(chk[f'{field}_group']).all():
            raise ValueError('Conflicting classification metadata: '+field)
    return groups,stock


def research_view(prices,master,tax,benchmark):
    """Rebuild every research sector from exact stock price endpoints and start caps.

    Fixed horizons retain production methodology; no lookahead or fabricated history.
    Production data and daily updater remain untouched. The stock-level mapping is
    authoritative for all research screens, including cross-industry corrections.
    """
    groups,stock=classification_tables()
    if master.code.duplicated().any() or set(master.code)!=set(stock.code):
        raise ValueError('Research stock classification does not match the fixed universe; missing='+str(sorted(set(master.code)-set(stock.code)))+' extra='+str(sorted(set(stock.code)-set(master.code))))
    # Drop legacy display metadata; the new mapping is the only research taxonomy.
    m=master.drop(columns=['sector_id','sector','industry','mapping_source','mapping_review'],errors='ignore').merge(
        stock[['code','group_id','group_name','industry_tags','review_status','source_url']],on='code',how='left',validate='one_to_one')
    m=m.rename(columns={'group_id':'sector_id','group_name':'sector','review_status':'mapping_review'})
    m['mapping_source']=np.where(m.source_url.ne(''),'Business source reviewed','Research classification')
    m=m.drop(columns=['source_url'])
    t=groups[['group_id','group_name','industry']].rename(columns={'group_id':'sector_id','group_name':'sector'})
    b=benchmark.sort_values('date').drop_duplicates('date').reset_index(drop=True)
    dates=pd.DatetimeIndex(b.date)
    p=prices[['date','code','close','cap']].copy()
    if p.duplicated(['date','code']).any():raise ValueError('Duplicate stock/date')
    p=p.merge(m[['code','sector_id']],on='code',validate='many_to_one',how='inner')
    grid=pd.MultiIndex.from_product([dates,t.sector_id],names=['date','sector_id']).to_frame(index=False)
    out=grid.merge(t[['sector_id','sector']],on='sector_id',validate='many_to_one')
    for h in (1,5,20,60):
        shift=dict(zip(dates[:-h],dates[h:]))
        starts=p.loc[p.date.isin(shift),['date','code','close','cap']].rename(columns={'close':'start_close','cap':'start_cap'})
        starts['date']=starts.date.map(shift)
        end=p[['date','code','close','sector_id']]
        z=end.merge(starts,on=['date','code'],validate='one_to_one')
        z=z.loc[np.isfinite(z.close)&np.isfinite(z.start_close)&np.isfinite(z.start_cap)&(z.close>0)&(z.start_close>0)&(z.start_cap>0)].copy()
        z['r']=z.close/z.start_close-1
        z['weighted']=z.r*z.start_cap;z['pos']=(z.r>0).astype(float)
        a=z.groupby(['date','sector_id']).agg(n=('code','size'),total=('start_cap','sum'),weighted=('weighted','sum'),equal=('r','mean'),breadth=('pos','mean'),maxcap=('start_cap','max')).reset_index()
        a['ret']=a.weighted/a.total;a['concentration']=a.maxcap/a.total
        bm=b.set_index('date').close.pct_change(h,fill_method=None)
        a['excess']=a.ret-a.date.map(bm)
        cols=['n','ret','excess','equal','breadth','concentration']
        a=a[['date','sector_id',*cols]].rename(columns={c:f'{c}_{h}' for c in cols})
        out=out.merge(a,on=['date','sector_id'],how='left',validate='one_to_one')
        out[f'n_{h}']=out[f'n_{h}'].fillna(0).astype(int)
    return out,m,t

# Use native Streamlit LinkColumn regex on the raw URL fragment. The fragment is
# client-side only; the destination instrument path remains identical.
COMPANY_LINK_PATTERN=r'#([^#]+)$'
def company_link(code,name):
    match=re.fullmatch(r'(\d{1,5})(?:\.HK)?',str(code).strip().upper())
    if not match:return None
    label=str(name).replace('#','＃').replace('\r',' ').replace('\n',' ')
    return f'https://www.tradingview.com/symbols/HKEX-{int(match[1])}/#{label}'
