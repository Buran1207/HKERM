"""HKERM research grouping; production taxonomy and quote tables stay untouched."""
import numpy as np
import pandas as pd
import re

# Fixed disjoint crosswalk: (Chinese research group, original sector suffixes).
GROUPS = {
 'S01': [('互联网平台与本地生活','01 02 03'),('游戏与数字文娱','04 06'),('在线旅游','05')],
 'S02': [('AI模型与应用','01 02 06'),('云计算与企业软件','03 04'),('数据安全与数字基础设施','05 07 08')],
 'S03': [('半导体','01 02 03'),('光通信','04'),('消费电子与零组件','05 06')],
 'S04': [('创新药与生物技术','01 03'),('CXO','02'),('医疗器械','04'),('医疗服务','05'),('传统制药','06')],
 'S05': [('新能源与传统整车','01 02'),('汽车零部件与智能驾驶','03 04 08'),('机器人与自动化','05 07'),('家电制造','06')],
 'S06': [('食品与餐饮','02'),('饮料酒类与烟草','03 08 09'),('服饰美妆与零售','01 04 10 11 13'),('博彩酒店','05'),('教育与商业服务','06 07 12')],
 'S07': [('银行','01 02'),('保险','03 07'),('券商交易所与金融科技','04 05 06')],
 'S08': [('住宅开发','01'),('物业与商业地产','02 03'),('建筑工程','04')],
 'S09': [('油气','01'),('煤炭','02'),('黄金矿业','03'),('工业金属与资源','04 05')],
 'S10': [('电信运营商','01'),('电力与绿电运营','02 04'),('燃气水务','03')],
 'S11': [('航运港口与物流','01 02'),('航空与机场','03'),('工程机械与通用工业','04 05 06')],
 'S12': [('电池与储能','01 02'),('光伏与环保低碳','03 05 06')],
 'S13': [('综合控股与贸易','01 02')],
}
GROUP_VERSION='medium_v1'

def crosswalk(tax):
    rows=[]
    for parent,groups in GROUPS.items():
        for i,(name,suffixes) in enumerate(groups,1):
            for suffix in suffixes.split():rows.append((f'{parent}-{suffix}',f'R{parent[1:]}-{i:02d}',name))
    x=pd.DataFrame(rows,columns=['sector_id','group_id','group_name'])
    if x.sector_id.duplicated().any() or tax.sector_id.duplicated().any() or set(x.sector_id)!=set(tax.sector_id):
        raise ValueError('Research crosswalk does not match production taxonomy exactly')
    x=x.merge(tax[['sector_id','industry','sector']],on='sector_id',validate='one_to_one')
    return x

def research_view(prices,master,tax,benchmark):
    """Rebuild fixed-horizon research aggregates from exact observed endpoints.

    Same start-cap weights and no fixed-horizon jump filter as production.
    Cannot recover pre-bundle starting caps: leave early windows missing.
    Never alter the underlying master, prices, taxonomy or stored sector tables.
    """
    x=crosswalk(tax)
    m=master.merge(x[['sector_id','group_id','group_name']],on='sector_id',validate='many_to_one',how='left')
    if m.group_id.isna().any() or m.code.duplicated().any():raise ValueError('Unmapped or duplicate stock')
    m=m.rename(columns={'sector_id':'original_sector_id','sector':'original_sector','group_id':'sector_id','group_name':'sector'})
    t=x[['group_id','industry','group_name']].drop_duplicates().rename(columns={'group_id':'sector_id','group_name':'sector'})
    if t.sector_id.duplicated().any():raise ValueError('Cross-parent group')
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
