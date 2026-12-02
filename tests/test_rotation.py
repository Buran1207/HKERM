"""USERM SMA regression, original HKERM fixed/flexible horizons, and no look-ahead."""
from pathlib import Path
import sys
import unittest
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hkerm_rotation import (resolve_asof, rrg_coordinates, rrg_state, sector_horizon_snapshot,
                            stock_period_returns, sector_horizon_history, RRG_METHOD_VERSION)


class RotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = ROOT / 'data'
        cls.sectors = pd.read_csv(d/'sector_daily.csv.gz', parse_dates=['date'], dtype={'sector_id':str})
        cls.prices = pd.read_csv(d/'stock_daily.csv.gz', parse_dates=['date'], dtype={'code':str})
        cls.master = pd.read_csv(d/'stock_master.csv', dtype={'code':str,'sector_id':str})
        cls.bench = pd.read_csv(d/'benchmark.csv', parse_dates=['date']).sort_values('date')
        cls.calendar = pd.DatetimeIndex(cls.bench.date)
        cls.coords = rrg_coordinates(cls.sectors, cls.bench)

    def test_calendar_dynamic(self):
        self.assertEqual(resolve_asof(self.calendar.min(), self.calendar), self.calendar.min())
        for prior, later in zip(self.calendar[:-1], self.calendar[1:]):
            if later-prior > pd.Timedelta(days=1):
                self.assertEqual(resolve_asof(prior+pd.Timedelta(days=1),self.calendar),prior)
                break
        self.assertEqual(resolve_asof(self.calendar.max()+pd.Timedelta(days=7), self.calendar), self.calendar.max())

    def test_exact_userm_formula_on_real_history(self):
        self.assertEqual(RRG_METHOD_VERSION, 'SMA10_30_9')
        n = 0
        # Compare against USERM's direct price/benchmark implementation,
        # using a separately reconstructed sector price index on each segment.
        for sid, group in self.sectors.groupby('sector_id'):
            returns = group.set_index('date').ret_1.reindex(self.calendar)
            bench = self.bench.set_index('date').close.reindex(self.calendar)
            valid = np.isfinite(returns) & (returns > -1) & (bench > 0)
            expected = pd.DataFrame(index=self.calendar, columns=['x','y'], dtype=float)
            for _, part in returns[valid].groupby((~valid).cumsum()[valid]):
                price = (1+part).cumprod()
                rs = price / bench.reindex(part.index)
                x = 100 * rs.rolling(10,min_periods=10).mean() / rs.rolling(30,min_periods=30).mean()
                y = 100 * x / x.rolling(9,min_periods=9).mean()
                expected.loc[part.index,'x'] = x
                expected.loc[part.index,'y'] = y
            got = self.coords[self.coords.sector_id==sid].set_index('date')[['x','y']]
            np.testing.assert_allclose(got.to_numpy(),expected.to_numpy(),atol=1e-10,rtol=1e-10,equal_nan=True)
            n += int(expected.y.notna().sum())
        self.assertGreater(n,1000)

    def test_no_future_leak(self):
        day=self.calendar[-12]
        expected=self.coords.loc[self.coords.date<=day].reset_index(drop=True)
        actual=rrg_coordinates(self.sectors[self.sectors.date<=day],self.bench[self.bench.date<=day])
        pd.testing.assert_frame_equal(expected,actual.reset_index(drop=True))

    def test_warmup_and_missing_sector_or_index(self):
        dates=pd.bdate_range('2020-01-01',periods=100)
        b=pd.DataFrame({'date':dates,'close':100*1.002**np.arange(100)})
        s=pd.DataFrame({'date':dates,'sector_id':'T','ret_1':.004})
        r=rrg_coordinates(s,b)
        self.assertTrue(r.x.iloc[:29].isna().all());self.assertTrue(np.isfinite(r.x.iloc[29]))
        self.assertTrue(r.y.iloc[:37].isna().all());self.assertTrue(np.isfinite(r.y.iloc[37]))
        # No fake 0% return across a suspended/missing sector day.
        s.loc[45,'ret_1']=np.nan;r=rrg_coordinates(s,b)
        self.assertTrue(r.loc[45:74,'x'].isna().all());self.assertTrue(np.isfinite(r.x.iloc[75]))
        self.assertTrue(r.loc[45:82,'y'].isna().all());self.assertTrue(np.isfinite(r.y.iloc[83]))
        b.loc[45,'close']=np.nan;r=rrg_coordinates(s,b)
        self.assertTrue(r.loc[45:83,'y'].isna().all());self.assertTrue(np.isfinite(r.y.iloc[84]))
        self.assertTrue(rrg_coordinates(s,b.iloc[0:0]).empty)

    def test_quadrants(self):
        self.assertEqual(rrg_state(100,100),'领先强化')
        self.assertEqual(rrg_state(101,99),'领先减弱')
        self.assertEqual(rrg_state(99,101),'落后改善')
        self.assertEqual(rrg_state(99,99),'落后持续')
        self.assertEqual(rrg_state(np.nan,100),'历史不足')

    def test_fixed_horizons_original_values(self):
        for day in (self.calendar.min(), self.calendar[-12], self.calendar.max()):
            src=self.sectors[self.sectors.date==day].set_index('sector_id')
            for h in (1,5,20,60):
                got,bm=sector_horizon_snapshot(self.sectors,self.prices,self.master,self.bench,day,h)
                got=got.set_index('sector_id')
                for col in [f'n_{h}',f'ret_{h}',f'excess_{h}',f'equal_{h}',f'breadth_{h}',f'concentration_{h}']:
                    np.testing.assert_allclose(got[col],src.loc[got.index,col],equal_nan=True)
                self.assertAlmostEqual(bm,float(self.bench.loc[self.bench.date==day,f'hsciret_{h}'].iloc[0]))

    def test_arbitrary_horizon_and_history(self):
        day=self.calendar.max()
        for h in (2,7,11,17,28,59):
            got,bm=sector_horizon_snapshot(self.sectors,self.prices,self.master,self.bench,day,h)
            self.assertGreater(got[f'ret_{h}'].notna().sum(),60)
            self.assertAlmostEqual(bm,self.bench.close.iloc[-1]/self.bench.close.iloc[-h-1]-1)
            self.assertGreater(stock_period_returns(self.prices,self.bench,day,h).ret_custom.notna().sum(),400)
            for sid in ('S01-01','S03-02','S08-03'):
                curve=sector_horizon_history(self.prices,self.master,self.bench,sid,day,h)
                np.testing.assert_allclose(curve.loc[curve.date==day,'excess'].iloc[0],got.loc[got.sector_id==sid,f'excess_{h}'].iloc[0],equal_nan=True,atol=1e-10)
        first=self.calendar.min()
        got,bm=sector_horizon_snapshot(self.sectors,self.prices,self.master,self.bench,first,7)
        self.assertTrue(got.ret_7.isna().all());self.assertTrue(np.isnan(bm))
        self.assertTrue(stock_period_returns(self.prices,self.bench,first,7).ret_custom.isna().all())

if __name__=='__main__':unittest.main()
