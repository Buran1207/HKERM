"""HKERM data-only updater. Single quote provider: Eastmoney. HSCI, raw prices.
Historical rows and fixed classification stay untouched. No synthetic close/amount.
"""
from __future__ import annotations
import argparse
import json
import math
import os
import tempfile
import time
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
HK = ZoneInfo('Asia/Hong_Kong')
HORIZONS = (1, 5, 20, 60)
KLINE = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
SPOT = 'https://push2.eastmoney.com/api/qt/clist/get'
HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://quote.eastmoney.com/'}
MIN_COVERAGE = 0.97
# Compare reported total-cap/close with previous observed share count. A large
# difference can indicate A/H scope, currency, or a corporate action. Never
# substitute an incomparable cap without an audit record.
SHARE_RATIO_MIN, SHARE_RATIO_MAX = 0.8, 1.25


def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else np.nan
    except (ValueError, TypeError):
        return np.nan


# Pace *all* Eastmoney calls, including benchmark and spot pages. Do not
# rotate IPs, hosts or identities, and do not hammer a disconnected endpoint.
REQUEST_INTERVAL = 3.0
_last_request = None
_session = requests.Session()


class EastmoneyUnavailable(RuntimeError):
    pass


def request_json(url, params):
    global _last_request
    if _last_request is not None:
        time.sleep(max(0.0, REQUEST_INTERVAL - (time.monotonic() - _last_request)))
    _last_request = time.monotonic()
    try:
        r = _session.get(url, params=params, headers=HEADERS, timeout=(10, 25))
        r.raise_for_status()
        j = r.json()
        if not isinstance(j, dict) or j.get('rc', 0) != 0:
            raise ValueError(f'Unexpected response: {str(j)[:200]}')
        return j.get('data')
    except (requests.RequestException, ValueError) as exc:
        # A disconnect may be a provider cooldown. Stop this run rather than
        # repeatedly hitting it; the next scheduled/manual run can resume.
        raise EastmoneyUnavailable(
            f'Eastmoney unavailable for {params.get("secid", "spot")}: {exc}; '
            'stopping requests; validated history checkpoint retained; '
            'no production tables published. Do not immediately retry.') from exc


def canonical(code):
    # Preserve the original master spelling in output, e.g. 00823.HK.
    return f'{int(code.split(".")[0]):05d}'


def history(secid, start, end):
    data = request_json(KLINE, {
        'secid': secid, 'klt': '101', 'fqt': '0',
        'beg': start.strftime('%Y%m%d'), 'end': end.strftime('%Y%m%d'),
        'fields1': 'f1,f2,f3,f4,f5,f6',
        'fields2': 'f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61',
        'ut': 'fa5fd1943c7b386f172d6893dbfba10b', 'lmt': '1000000',
    })
    if data is None:
        return pd.DataFrame({'date':pd.Series(dtype='datetime64[ns]'),'close':pd.Series(dtype=float),'amount':pd.Series(dtype=float)})
    if not isinstance(data, dict) or 'klines' not in data:
        raise RuntimeError(f'{secid}: unexpected K-line schema')
    expected_market, expected_code = secid.split('.')
    returned_code = str(data.get('code', expected_code))
    if expected_market == '124':
        if returned_code.upper() != expected_code.upper():
            raise RuntimeError(f'Wrong benchmark returned: {returned_code}')
    elif returned_code.lstrip('0') != expected_code.lstrip('0'):
        raise RuntimeError(f'Wrong security returned: {returned_code}')
    rows = []
    for line in data['klines'] or []:
        parts = line.split(',')
        if len(parts) < 7:
            raise RuntimeError(f'{secid}: invalid K-line record')
        date = pd.Timestamp(parts[0]).normalize()
        close, amount = num(parts[2]), num(parts[6])  # f53 close; f57 actual turnover
        if pd.notna(close) and close > 0:
            rows.append((date, close, amount))
    df = pd.DataFrame(rows, columns=['date','close','amount']).astype({'date':'datetime64[ns]','close':float,'amount':float})
    if df.date.duplicated().any():
        raise RuntimeError(f'{secid}: duplicate dates')
    return df.sort_values('date')


def spot_snapshot(wanted):
    """Current-day exchange quote timestamp, price and reported total cap (f20)."""
    result = {}
    seen = set()
    for page in range(1, 101):
        data = request_json(SPOT, {'pn': page,'pz': 100,'po': 0,'np': 1,
            'fltt': 2,'invt': 2,'fid': 'f12','fs': 'm:128',
            'fields': 'f12,f13,f2,f20,f124','ut': 'bd1d9ddb04089700cf9c27f6f7426281'})
        if not isinstance(data, dict):
            raise RuntimeError('No HK quote snapshot')
        rows = data.get('diff') or []
        if isinstance(rows, dict):
            rows = list(rows.values())
        if not rows:
            break
        for r in rows:
            try:
                c = f'{int(r["f12"]):05d}'
            except (ValueError, KeyError, TypeError):
                continue
            if c in seen:
                raise RuntimeError('Duplicate spot page; cannot validate complete market snapshot')
            seen.add(c)
            if c not in wanted:
                continue
            stamp = num(r.get('f124'))
            if not pd.notna(stamp) or stamp <= 0:
                continue
            try:
                stamp_date = datetime.fromtimestamp(stamp, HK).date()
            except (OSError, OverflowError, ValueError):
                continue
            result[c] = (stamp_date, num(r.get('f2')), num(r.get('f20')))
        if len(seen) >= int(data.get('total', len(seen))) or wanted <= result.keys():
            break
        time.sleep(.15)
    return result


def read_inputs(root):
    d = root / 'data'
    s = pd.read_csv(d/'stock_daily.csv.gz', parse_dates=['date'], dtype={'code':str}, float_precision='round_trip')
    q = pd.read_csv(d/'sector_daily.csv.gz', parse_dates=['date'], dtype={'sector_id':str}, float_precision='round_trip')
    b = pd.read_csv(d/'benchmark.csv', parse_dates=['date'], float_precision='round_trip')
    m = pd.read_csv(d/'stock_master.csv', dtype={'code':str,'sector_id':str})
    t = pd.read_csv(d/'taxonomy.csv', dtype={'sector_id':str})
    assert not m.code.duplicated().any() and not t.sector_id.duplicated().any()
    assert not s.duplicated(['date','code']).any() and not q.duplicated(['date','sector_id']).any()
    assert not b.date.duplicated().any()
    assert set(s.code) <= set(m.code) and set(m.sector_id) <= set(t.sector_id)
    assert set(s.date) == set(b.date) == set(q.date)
    return s,q,b,m,t


def expected_sessions(last, now):
    # Calendar is solely for freshness/holiday checks, not an alternative quote provider.
    today = pd.Timestamp(now.date())
    cal = xcals.get_calendar('XHKG')
    if now.hour < 17:
        today -= pd.Timedelta(days=1)
    if today <= last:
        return pd.DatetimeIndex([])
    sessions = cal.sessions_in_range(last + pd.Timedelta(days=1), today)
    return pd.DatetimeIndex(sessions).tz_localize(None)


def calculate_day(s, q, b, m, t, date, quotes, index_close):
    """Exactly reproduce the existing fixed 1/5/20/60 precomputed table.
    No new jump screen here: historical fixed-window rows demonstrably include
    extreme jumps; current custom-window RRG code remains untouched.
    """
    dates = list(b.date.sort_values()) + [date]
    b_row = {'date':date,'close':float(index_close)}
    z = quotes[['code','close','amount','cap']].copy()
    z.insert(0,'date',date)
    sec = t[['sector_id','sector']].copy()
    sec.insert(0,'date',date)
    for h in HORIZONS:
        start = dates[-1-h]
        old = s.loc[s.date == start,['code','close','cap']].rename(columns={'close':'start_close','cap':'start_cap'})
        ends = z[['code','close']].merge(old,on='code',how='left')
        ends[f'ret_{h}'] = (ends.close/ends.start_close-1).where((ends.close>0)&(ends.start_close>0))
        z = z.merge(ends[['code',f'ret_{h}']],on='code',how='left',validate='one_to_one')
        bm = float(index_close)/float(b.loc[b.date==start,'close'].iloc[0])-1
        b_row[f'hsciret_{h}'] = bm
        valid = ends.merge(m[['code','sector_id']],on='code',how='inner',validate='one_to_one')
        valid = valid[valid[f'ret_{h}'].notna() & (valid.start_cap>0)].copy()
        valid['weighted'] = valid[f'ret_{h}']*valid.start_cap
        valid['positive'] = valid[f'ret_{h}']>0
        agg = valid.groupby('sector_id').agg(n=('code','count'),w=('weighted','sum'),cap=('start_cap','sum'),equal=(f'ret_{h}','mean'),breadth=('positive','mean'),maxcap=('start_cap','max'))
        agg['ret'] = agg.w/agg.cap
        agg['excess'] = agg.ret-bm
        agg['concentration'] = agg.maxcap/agg.cap
        fields = ['n','ret','excess','equal','breadth','concentration']
        sec = sec.merge(agg[fields].rename(columns={v:f'{v}_{h}' for v in fields}),left_on='sector_id',right_index=True,how='left',validate='one_to_one')
        sec[f'n_{h}'] = sec[f'n_{h}'].fillna(0).astype(int)
    return (pd.concat([s,z[s.columns]],ignore_index=True),pd.concat([q,sec[q.columns]],ignore_index=True),pd.concat([b,pd.DataFrame([b_row])[b.columns]],ignore_index=True))


def prepare_checkpoint(root, last, sessions):
    """Resume the exact completed-session interval; never use future bars."""
    cache = root / '.hkerm_quote_cache'
    state_file = cache / 'state.json'
    target = sessions[-1]
    reusable = False
    if state_file.exists():
        try:
            old = json.loads(state_file.read_text(encoding='utf-8'))
            pinned = pd.Timestamp(old['target'])
            reusable = (old['version'] == 1 and old['anchor'] == str(last.date())
                        and pinned in sessions and any(cache.glob('128.*.csv')))
            if reusable:
                target = pinned
        except (ValueError, KeyError, TypeError, OSError):
            pass
    if not reusable and cache.exists():
        shutil.rmtree(cache)
    cache.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({'version':1, 'anchor':str(last.date()),
                                     'target':str(target.date())}), encoding='utf-8')
    return cache, sessions[sessions <= target]


def cached_history(cache, secid, start, end):
    """Only store actual nonempty provider responses, not errors or fake rows."""
    path = cache / f'{secid}.csv'
    if path.exists():
        try:
            frame = pd.read_csv(path, parse_dates=['date'], float_precision='round_trip')
            if (list(frame.columns) == ['date','close','amount'] and not frame.empty
                and not frame.date.duplicated().any() and frame.date.between(start,end).all()
                and (frame.close > 0).all()):
                return frame, True
        except (OSError, ValueError, TypeError, KeyError):
            pass
        path.unlink(missing_ok=True)
    frame = history(secid, start, end)
    if not frame.empty:
        if not frame.date.between(start,end).all():
            raise RuntimeError(f'{secid}: returned dates outside checkpoint interval')
        temp = path.with_suffix('.tmp')
        frame.to_csv(temp,index=False,date_format='%Y-%m-%d')
        os.replace(temp,path)
    return frame, False


def patch_cache(root):
    # The repository's current data loader has no cache key tied to data files.
    # Only touch these two lines, not RRG, UI, or algorithm. Refuse unknown versions.
    p=root/'app.py'
    src=p.read_bytes()
    old1=b'def load():'; old2=b'sectors,prices,master,tax,bench=load()'
    new1=b'def load(data_version):'
    new2=b"sectors,prices,master,tax,bench=load(tuple((BASE/'data'/name).stat().st_mtime_ns for name in ('sector_daily.csv.gz','stock_daily.csv.gz','stock_master.csv','taxonomy.csv','benchmark.csv')))"
    if new1 in src and new2 in src:
        return None
    if src.count(old1)!=1 or src.count(old2)!=1:
        raise RuntimeError('Unknown app.py data-loading signature; do not overwrite model')
    return src.replace(old1,new1).replace(old2,new2)


def update(root, now, dry_run=False):
    # Manual, push and scheduled runs all refresh the latest eligible completed
    # session. Before 17:00 HKT, exclude today but still backfill prior sessions.
    s,q,b,m,t=read_inputs(root)
    last=b.date.max()
    sessions=expected_sessions(last,now)
    if not len(sessions):
        print(f'No completed new XHKG session after {last.date()}; no change.')
        return
    latest_eligible=sessions[-1]
    checkpoint,sessions=prepare_checkpoint(root,last,sessions)
    target=sessions[-1]
    if target < latest_eligible:
        print(f'Resuming saved interval through {target.date()}; latest eligible is '
              f'{latest_eligible.date()}. Subsequent run will catch up.', flush=True)
    current_session = target.date() == now.date()
    print(f'HKT {now.isoformat()}: local data through {last.date()}; '
          f'completed-session target {target.date()}; {len(sessions)} missing sessions.', flush=True)
    # Do not fetch an incomplete current session if the workflow is run manually.
    idx=history('124.HSCI',last,target)
    print('HSCI response received; checking overlap and calendar.',flush=True)
    anchor=idx[idx.date==last]
    if len(anchor)!=1 or not np.isclose(anchor.close.iloc[0],b.loc[b.date==last,'close'].iloc[0],rtol=0,atol=.05):
        raise RuntimeError('HSCI overlap mismatch / missing anchor: refuse to substitute HSI or splice different index.')
    if set(idx.loc[idx.date>last,'date'])!=set(sessions):
        raise RuntimeError(f'HSCI stale or incomplete: expected through {target.date()}, got {idx.date.max()}')
    keys={canonical(c):c for c in m.code}
    if len(keys)!=len(m):
        raise RuntimeError('Ambiguous normalized codes')
    anchor_rows=s.loc[s.date==last].set_index('code')
    active=set(anchor_rows.index)
    # Sequential retrieval with durable checkpoints. Never skip a transport
    # failure or treat it as a suspended stock. Production files stay untouched
    # until the complete interval passes the original coverage checks.
    pieces=[]
    reused=0
    for i,(k,c) in enumerate(keys.items(),1):
        df,hit=cached_history(checkpoint,'128.'+k,last,target)
        reused+=int(hit)
        df['code']=c
        pieces.append(df)
        if i==1 or i%20==0 or i==len(keys):
            print(f'Quotes checked: {i}/{len(keys)} ({reused} cached)',flush=True)
    raw=pd.concat(pieces,ignore_index=True)
    # Verify raw price continuity against old data; no correction of old iFinD rows.
    overlap=raw[raw.date==last].merge(anchor_rows[['close']],left_on='code',right_index=True,suffixes=('','_old'))
    close_match=np.isclose(overlap.close,overlap.close_old,rtol=0.0005,atol=.001)
    if len(overlap)<len(active)*MIN_COVERAGE or close_match.mean()<.99:
        raise RuntimeError(f'Raw close overlap check failed: {len(overlap)}/{len(active)} matched dates; price match {close_match.mean():.2%}')
    mismatch=overlap.loc[~close_match,'code'].tolist()
    if mismatch:
        print('Overlap exceptions (old rows retained):',mismatch)
    # Share anchor comes ONLY from past cap/close, never from a later snapshot.
    shares=(s.sort_values('date').drop_duplicates('code',keep='last').set_index('code').cap / s.sort_values('date').drop_duplicates('code',keep='last').set_index('code').close).to_dict()
    # Fetch current total cap snapshot for latest session if it is available as of target.
    # A stale or missing cap does not turn into a fake close or turnover. It is
    # explicitly marked as a carried-share proxy in the data manifest.
    # A current intraday snapshot must never provide yesterday's share count.
    # On historical-only runs the same carried-share method as backfill applies.
    snap=spot_snapshot(set(keys)) if current_session else {}
    if not current_session:
        print('Historical-only target: using last known shares; no current-day spot data.', flush=True)
    audit=[]
    for day in sessions:
        d=raw[raw.date==day][['code','close','amount']].copy()
        d=d[(d.close>0)&d.amount.notna()&(d.amount>=0)].copy()
        day_audit={'date':str(day.date()),'missing_active':sorted(active-set(d.code)),
                   'reported_cap':0,'carried_share_codes':[],'unavailable_cap_codes':[],
                   'incompatible_cap_codes':[]}
        caps=[]
        for row in d.itertuples(index=False):
            previous=shares.get(row.code,np.nan)
            sp=snap.get(canonical(row.code))
            use=False
            if day==target and sp and sp[0]==day.date() and np.isclose(sp[1],row.close,rtol=.0005,atol=.001) and sp[2]>0:
                candidate=sp[2]/row.close
                if not pd.notna(previous) or SHARE_RATIO_MIN<=candidate/previous<=SHARE_RATIO_MAX:
                    shares[row.code]=candidate
                    use=True
                    day_audit['reported_cap']+=1
                else:
                    day_audit['incompatible_cap_codes'].append(row.code)
            if not use:
                if pd.notna(previous) and previous>0:
                    day_audit['carried_share_codes'].append(row.code)
                else:
                    day_audit['unavailable_cap_codes'].append(row.code)
            caps.append(row.close*shares.get(row.code,np.nan))
        d['cap']=caps
        d=d[d.cap.notna()&(d.cap>0)]
        coverage=len(active&set(d.code))/len(active)
        cap_coverage=float(anchor_rows.loc[anchor_rows.index.intersection(d.code),'cap'].sum()/anchor_rows.cap.sum())
        day_audit.update(stock_count=len(d),active_coverage=coverage,anchor_cap_coverage=cap_coverage)
        if coverage<MIN_COVERAGE or cap_coverage<.97:
            raise RuntimeError(f'Insufficient coverage: {day_audit}')
        if current_session and day==target and day_audit['reported_cap']<.8*len(d):
            raise RuntimeError(f'Fresh compatible total-cap coverage too low: {day_audit["reported_cap"]}/{len(d)}; refuse to silently change weights')
        s,q,b=calculate_day(s,q,b,m,t,day,d,float(idx.loc[idx.date==day,'close'].iloc[0]))
        # If a sector previously had a valid one-day return, do not reset RRG due
        # to an incomplete collection day.
        missing_sectors=q.loc[(q.date==day)&(q.n_1==0),'sector_id'].tolist()
        if missing_sectors:
            prev_valid=set(q.loc[(q.date==b.date.sort_values().iloc[-2])&(q.n_1>0),'sector_id'])
            if prev_valid.intersection(missing_sectors):
                raise RuntimeError(f'New missing sectors: {missing_sectors}')
        audit.append(day_audit)
        print(f'{day.date()}: {len(d)} stocks; {day_audit["reported_cap"]} current caps; {len(day_audit["carried_share_codes"])} carried-share proxies')
    assert not s.duplicated(['date','code']).any() and not q.duplicated(['date','sector_id']).any()
    assert set(s.date)==set(q.date)==set(b.date)
    cache=patch_cache(root)
    old_manifest=json.loads((root/'HK_DATA_SYNC_MANIFEST.json').read_text(encoding='utf-8'))
    previous_audit=old_manifest.get('daily_audit',[])
    manifest={'release_id':f'HK_PUBLIC_{now.strftime("%Y%m%dT%H%M%S")}',
              'asof':str(target.date()),'created':now.isoformat(),'source':'Eastmoney',
              'benchmark':'124.HSCI','price_adjustment':'none','fields':['stock_daily.csv.gz','sector_daily.csv.gz','benchmark.csv'],
              'cap_method':'fresh compatible f20 or close * last known total-share proxy; historical gap never uses future shares',
              'prior_asof':str(last.date()),'current_session_snapshot_required':current_session,'overlap_exceptions':mismatch,'daily_audit':previous_audit+audit}
    if dry_run:
        print(json.dumps(manifest,ensure_ascii=False));return
    # Stage all files before replacing; GitHub only commits after all checks pass.
    with tempfile.TemporaryDirectory(dir=root) as temp:
        tmp=Path(temp)
        s.sort_values(['code','date']).to_csv(tmp/'stock_daily.csv.gz',index=False,compression={'method':'gzip','mtime':0},date_format='%Y-%m-%d')
        q.sort_values(['sector_id','date']).to_csv(tmp/'sector_daily.csv.gz',index=False,compression={'method':'gzip','mtime':0},date_format='%Y-%m-%d')
        b.sort_values('date').to_csv(tmp/'benchmark.csv',index=False,date_format='%Y-%m-%d')
        (tmp/'HK_DATA_SYNC_MANIFEST.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if cache is not None:
            (tmp/'app.py').write_bytes(cache)
        for name in manifest['fields']:
            os.replace(tmp/name,root/'data'/name)
        os.replace(tmp/'HK_DATA_SYNC_MANIFEST.json',root/'HK_DATA_SYNC_MANIFEST.json')
        if cache is not None:
            os.replace(tmp/'app.py',root/'app.py')
    shutil.rmtree(checkpoint,ignore_errors=True)
    print(f'Validated update through {target.date()}')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--dry-run',action='store_true');a=p.parse_args()
    try:
        update(ROOT,datetime.now(HK),a.dry_run)
    except EastmoneyUnavailable:
        # Save the partial data through the workflow failure handler.
        raise
    except Exception:
        # A validation error is not a transport interruption. Avoid reusing a
        # known-invalid checkpoint on future runs.
        shutil.rmtree(ROOT/'.hkerm_quote_cache',ignore_errors=True)
        raise
