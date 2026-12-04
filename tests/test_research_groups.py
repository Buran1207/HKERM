"""Deterministic regression tests using the exact 581-security classification and synthetic EOD history."""
import unittest,sys,re
from pathlib import Path
import numpy as np,pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from hkerm_groups import classification_tables,research_view,company_link,COMPANY_LINK_PATTERN
from hkerm_rotation import rrg_coordinates,sector_horizon_snapshot,sector_horizon_history

def fixture(periods=110):
    groups,stock=classification_tables()
    m=stock[['code']].copy();m['name']=m.code;m['sector_id']='input_only';m['sector']='input_only';m['mapping_review']='input_only';m['mapping_source']='input_only';m['HSI']=0;m['HSCEI']=0;m['HSTECH']=0;m['cap_latest']=1e8;m['qa']='PASS'
    t=pd.DataFrame({'sector_id':['input_only'],'industry':['input_only'],'sector':['input_only']})
    dates=pd.bdate_range('2025-01-01',periods=periods);b=pd.DataFrame({'date':dates,'close':100*np.power(1.001,np.arange(len(dates)))})
    for h in (1,5,20,60):b[f'hsciret_{h}']=b.close.pct_change(h,fill_method=None)
    p=pd.MultiIndex.from_product([dates,m.code],names=['date','code']).to_frame(index=False)
    dt=p.date.map(dict(zip(dates,np.arange(len(dates)))));i=p.code.map(dict(zip(m.code,np.arange(len(m)))))
    p['close']=(10+i)*np.power(1.0005+.000007*i,dt);p['cap']=p.close*(1000+i*23);p['amount']=p.close*1000
    for h in (1,5,20,60):p[f'ret_{h}']=p.groupby('code').close.pct_change(h,fill_method=None)
    return p,m,t,b

class TestGroups(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p,cls.m,cls.t,cls.b=fixture();cls.s,cls.mm,cls.tt=research_view(cls.p,cls.m,cls.t,cls.b)
    def test_partition(self):
        g,stock=classification_tables();self.assertEqual(len(g),38);self.assertEqual(len(stock),581);self.assertEqual(stock.code.nunique(),581);self.assertEqual(g.industry.nunique(),13);self.assertEqual(len(self.s),38*len(self.b))
        self.assertEqual(len(self.mm),581);self.assertEqual(self.mm.code.nunique(),581)
    def test_corrected_members(self):
        m=self.mm.set_index('code');expected={'1191.HK':'R03-02','1879.HK':'R03-02','2476.HK':'R03-02','2726.HK':'R03-01','0066.HK':'R11-02','0001.HK':'R13-01','0027.HK':'R06-04','1928.HK':'R06-04','6823.HK':'R10-01','1066.HK':'R04-03','0853.HK':'R04-03','1681.HK':'R04-05','2697.HK':'R04-03','2228.HK':'R04-02','2057.HK':'R11-01','0670.HK':'R11-02','2318.HK':'R07-02','6030.HK':'R07-02','1109.HK':'R08-01','0016.HK':'R08-01'}
        for code,g in expected.items():self.assertEqual(m.loc[code,'sector_id'],g,code)
        self.assertIn('硅光芯片',m.loc['1191.HK','industry_tags'])
    def test_all_sectors_exact_start_cap(self):
        p,m,b,s=self.p,self.mm,self.b,self.s;day=b.date.iloc[-1]
        for h in (1,5,20,60):
            a=p[p.date==b.date.iloc[-h-1]].set_index('code');z=p[p.date==day].set_index('code');r=z.close/a.close-1
            for sid,g in m.groupby('sector_id'):
                codes=g.code;row=s[(s.date==day)&(s.sector_id==sid)].iloc[0];w=a.loc[codes,'cap'];v=r.loc[codes]
                self.assertAlmostEqual(row[f'ret_{h}'],float((v*w).sum()/w.sum()));self.assertAlmostEqual(row[f'concentration_{h}'],w.max()/w.sum());self.assertEqual(row[f'n_{h}'],len(codes));self.assertAlmostEqual(row[f'excess_{h}'],row[f'ret_{h}']-b.close.iloc[-1]/b.close.iloc[-h-1]+1)
    def test_no_future_and_rrg(self):
        p,m,t,b,s=self.p,self.m,self.t,self.b,self.s;cutoff=b.date.iloc[-10];v,_,_=research_view(p[p.date<=cutoff],m,t,b[b.date<=cutoff]);pd.testing.assert_frame_equal(s[s.date<=cutoff].reset_index(drop=True),v.reset_index(drop=True));r=rrg_coordinates(s,b);r0=rrg_coordinates(v,b[b.date<=cutoff]);pd.testing.assert_frame_equal(r[r.date<=cutoff].reset_index(drop=True),r0.reset_index(drop=True));self.assertEqual(r.loc[r.date==b.date.iloc[-1],'y'].notna().sum(),38);self.assertTrue(s.loc[s.date==b.date.iloc[0],'ret_1'].isna().all())
    def test_custom_horizons(self):
        s,p,m,b=self.s,self.p,self.mm,self.b;day=b.date.iloc[-1]
        for h in (2,7,28,59):
            snap,bm=sector_horizon_snapshot(s,p,m,b,day,h)
            self.assertEqual(len(snap),38);self.assertEqual(snap[f'ret_{h}'].notna().sum(),38)
            for sid in ('R03-02','R07-02','R08-01'):
                curve=sector_horizon_history(p,m,b,sid,day,h);self.assertAlmostEqual(snap.loc[snap.sector_id==sid,f'excess_{h}'].iloc[0],curve.loc[curve.date==day,'excess'].iloc[0])
    def test_missing_and_links(self):
        p,m,t,b=self.p,self.m,self.t,self.b;day=b.date.iloc[-1];sid='R01-01';codes=self.mm.loc[self.mm.sector_id==sid,'code'];p=p[~((p.date==day)&p.code.isin(codes))];s,_,_=research_view(p,m,t,b);g=s[(s.date==day)&(s.sector_id==sid)].iloc[0];self.assertEqual(g.n_1,0);self.assertTrue(np.isnan(g.ret_1));r=rrg_coordinates(s,b);self.assertTrue(r.loc[(r.date==day)&(r.sector_id==sid),'y'].isna().all());url=company_link('0700.HK','腾讯控股');self.assertEqual(url.split('#')[0],'https://www.tradingview.com/symbols/HKEX-700/');self.assertEqual(re.search(COMPANY_LINK_PATTERN,url).group(1),'腾讯控股')
    def test_reject_unmapped(self):
        with self.assertRaises(ValueError):research_view(self.p,self.m.iloc[:-1],self.t,self.b)
    def test_inputs_unchanged(self):
        p,m,t,b=self.p.copy(),self.m.copy(),self.t.copy(),self.b.copy();research_view(p,m,t,b);pd.testing.assert_frame_equal(p,self.p);pd.testing.assert_frame_equal(m,self.m);pd.testing.assert_frame_equal(t,self.t);pd.testing.assert_frame_equal(b,self.b)
if __name__=='__main__':unittest.main()
