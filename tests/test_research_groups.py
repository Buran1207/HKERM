import unittest,sys,re
from pathlib import Path
import numpy as np,pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from hkerm_groups import GROUPS,crosswalk,research_view,company_link,COMPANY_LINK_PATTERN
from hkerm_rotation import rrg_coordinates,sector_horizon_snapshot

class TestGroups(unittest.TestCase):
    def fixture(self):
        tax=pd.DataFrame([(f'{p}-{s}',p,f'Original {p}-{s}') for p,g in GROUPS.items() for _,ss in g for s in ss.split()],columns=['sector_id','industry','sector'])
        master=tax.copy();master['code']=[f'{i+1:04d}.HK' for i in range(len(tax))];master['name']=master.code
        dates=pd.bdate_range('2025-01-01',periods=100);b=pd.DataFrame({'date':dates,'close':100*np.power(1.001,np.arange(len(dates)))})
        for h in (1,5,20,60):b[f'hsciret_{h}']=b.close.pct_change(h,fill_method=None)
        p=pd.MultiIndex.from_product([dates,master.code],names=['date','code']).to_frame(index=False)
        t=p.date.map(dict(zip(dates,np.arange(len(dates)))));i=p.code.map(dict(zip(master.code,np.arange(len(master)))))
        p['close']=(10+i)*np.power(1.0005+.00007*i,t);p['cap']=p.close*(1000+i*23)
        return p,master,tax,b
    def test_partition(self):
        p,m,t,b=self.fixture();x=crosswalk(t);self.assertEqual(len(x),80);self.assertEqual(x.group_id.nunique(),42)
        s,mm,tt=research_view(p,m,t,b);self.assertEqual(len(mm),len(m));self.assertEqual(mm.code.nunique(),len(m));self.assertEqual(len(tt),42);self.assertEqual(len(s),42*len(b))
    def test_exact_start_cap_and_no_future(self):
        p,m,t,b=self.fixture();s,mm,tt=research_view(p,m,t,b)
        day=b.date.iloc[-1];sid=tt.sector_id.iloc[0];codes=mm.loc[mm.sector_id==sid,'code'];g=s[(s.date==day)&(s.sector_id==sid)].iloc[0]
        for h in (1,5,20,60):
            a=p[(p.date==b.date.iloc[-h-1])&p.code.isin(codes)].set_index('code');z=p[(p.date==day)&p.code.isin(codes)].set_index('code');r=z.close/a.close-1
            self.assertAlmostEqual(g[f'ret_{h}'],float((r*a.cap).sum()/a.cap.sum()));self.assertAlmostEqual(g[f'concentration_{h}'],a.cap.max()/a.cap.sum())
        self.assertTrue(s.loc[s.date==b.date.iloc[0],'ret_1'].isna().all())
        cutoff=b.date.iloc[-10];v,_,_=research_view(p[p.date<=cutoff],m,t,b[b.date<=cutoff]);pd.testing.assert_frame_equal(s[s.date<=cutoff].reset_index(drop=True),v.reset_index(drop=True))
        self.assertEqual(rrg_coordinates(s,b).loc[lambda x:x.date==day,'y'].notna().sum(),42)
    def test_gap_and_links(self):
        p,m,t,b=self.fixture();day=b.date.iloc[-1];sid='R01-01';x=crosswalk(t);codes=m.loc[m.sector_id.isin(x.loc[x.group_id==sid,'sector_id']),'code'];p=p[~((p.date==day)&p.code.isin(codes))]
        s,_,_=research_view(p,m,t,b);g=s[(s.date==day)&(s.sector_id==sid)].iloc[0];self.assertEqual(g.n_1,0);self.assertTrue(np.isnan(g.ret_1))
        url=company_link('0700.HK','腾讯控股');self.assertEqual(url.split('#')[0],'https://www.tradingview.com/symbols/HKEX-700/');self.assertEqual(re.search(COMPANY_LINK_PATTERN,url).group(1),'腾讯控股');self.assertIsNone(company_link('invalid','X'))
if __name__=='__main__':unittest.main()
