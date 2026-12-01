"""Offline regression on existing repo tables; run from HKERM repo root."""
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from update_hk_data import read_inputs, calculate_day, canonical, patch_cache

class TestExistingTables(unittest.TestCase):
    def test_fixed_horizon_reconstruction(self):
        s,q,b,m,t=read_inputs(Path(__file__).resolve().parent)
        # Original data snapshot: compare up to 30 fully observable sessions.
        dates=b.sort_values('date').date.tolist()
        for date in dates[60:90]:
            _,qq,bb=calculate_day(s[s.date<date],q[q.date<date],b[b.date<date],m,t,date,s[s.date==date],b.loc[b.date==date,'close'].iloc[0])
            a=q[q.date==date].set_index('sector_id').sort_index().select_dtypes('number')
            c=qq[qq.date==date].set_index('sector_id').sort_index().select_dtypes('number')
            np.testing.assert_allclose(a,c,rtol=1e-12,atol=1e-12,equal_nan=True)
            np.testing.assert_allclose(b[b.date==date].select_dtypes('number'),bb[bb.date==date].select_dtypes('number'),rtol=1e-12,atol=1e-12)
    def test_mapping(self):
        self.assertEqual(canonical('0700.HK'),'00700')
        self.assertEqual(canonical('00823.HK'),'00823')
    def test_cache_adapter(self):
        patch_cache(Path(__file__).resolve().parent)

if __name__=='__main__': unittest.main()
