"""Offline execution of all five Streamlit tabs; not a browser/server test."""
import sys,types,runpy,os
from pathlib import Path
base=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(base))
figures=[]
recorded_tables=[]
recorded_tabs=[]
class FakeWidget:
    def __init__(self,name='fake'):
        self.name=name;self.column_config=self;self.sidebar=self
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def __getattr__(self,name):return FakeWidget(name)
    def __call__(self,*args,**kwargs):
        n=self.name
        if n=='cache_data':return lambda f:f
        if n=='selectbox':
            assert kwargs.get('key')!='hkerm_granularity', 'Classification switch must not exist'
            opts=kwargs.get('options',args[1] if len(args)>1 else [])
            if len(opts) and args and args[0]=='Language / 语言':return os.environ.get('FAKE_LANG','中文')
            return opts[kwargs.get('index',0)] if len(opts) else None
        if n=='date_input':return __import__('datetime').date.fromisoformat(os.environ['FAKE_DATE']) if os.environ.get('FAKE_DATE') else kwargs['value']
        if n=='slider':
            if args and ('Lookback period' in args[0] or args[0]=='观察周期') and os.environ.get('FAKE_HORIZON'):return int(os.environ['FAKE_HORIZON'])
            if kwargs.get('key')=='hkerm_sma_tail':return int(os.environ.get('FAKE_TAIL',4))
            return kwargs.get('value',args[3] if len(args)>3 else 1)
        if n=='checkbox':return kwargs.get('value',False)
        if n=='columns':
            length=args[0] if args else kwargs.get('spec',1)
            return [FakeWidget('col') for _ in range(length if isinstance(length,int) else len(length))]
        if n=='tabs':
            recorded_tabs.extend(args[0]);return [FakeWidget('tab') for _ in args[0]]
        if n=='dataframe':
            recorded_tables.append((args[0],kwargs.get('column_config',{})));return None
        if n=='multiselect':return kwargs.get('default',[])
        if n=='text_input':return ''
        if n=='plotly_chart':
            if kwargs.get('key')=='hkerm_sma_rotation':figures.append(args[0])
            return None
        if n=='stop':raise RuntimeError('Application called st.stop()')
        return None
fake=FakeWidget();mod=types.ModuleType('streamlit')
for key in ['set_page_config','markdown','selectbox','caption','divider','cache_data','slider','date_input','columns','metric','info','warning','error','plotly_chart','tabs','multiselect','download_button','dataframe','link_button','text_input','title','latex','write','stop','checkbox']:
    setattr(mod,key,FakeWidget(key))
mod.sidebar=fake;mod.column_config=fake;sys.modules['streamlit']=mod
ns=runpy.run_path(str(base/'app.py'),run_name='__main__')
assert recorded_tabs[0] in ('Rotation map','轮动地图')
assert len(ns['tax'])==38
assert not {'original_sector','original_sector_id'}.intersection(ns['master'].columns)
assert all(not {'original_sector','original_sector_id','Original subindustry','原细分赛道'}.intersection(df.columns) for df,_ in recorded_tables if hasattr(df,'columns'))
if not os.environ.get('FAKE_DATE'):
    stage=[df for df,_ in recorded_tables if 'Stage' in df.columns or '当前象限' in df.columns]
    assert stage and all('&' not in str(v) for df in stage for v in df['Stage' if 'Stage' in df.columns else '当前象限'])
    links=[(df,c) for df,c in recorded_tables if 'Company' in c or '公司名称' in c]
    assert links and all('TradingView ↗' not in df.columns for df,c in links)
    assert figures, 'Latest-date map should render with valid data'
if figures:
    f=figures[0];assert len(f.layout.shapes)==6, 'four quadrant backgrounds + two neutral lines required'
    n=int(os.environ.get('FAKE_TAIL',4));assert all(len(trace.x)<=n+1 for trace in f.data)
    assert len(f.layout.annotations)==4
    # Explicitly confirm a missing point truncates the trail, never bridges it.
    import pandas as pd,numpy as np
    d=pd.bdate_range('2020-01-01',periods=5)
    h=pd.DataFrame({'date':d,'sector_id':'test','x':[101,102,np.nan,103,104],'y':[100,101,np.nan,102,103]})
    t=ns['contiguous_tail'](h,'test',d[-1],4);assert len(t)==2
    assert ns['contiguous_tail'](h,'test',d[2],4).empty
print('All five HKERM tabs executed with mocked Streamlit widgets; chart invariants checked when plotted.')
