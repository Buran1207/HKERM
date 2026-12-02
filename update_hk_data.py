"""HKERM data-only update: HKEX daily quotations; HSCI via existing index endpoint.
Market cap = official close * last known shares (estimated from original cap/close).
Original classification, fixed horizons, and RRG unchanged.
"""
from __future__ import annotations
import argparse
import re
from html import unescape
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
HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://quote.eastmoney.com/'}
MIN_COVERAGE = 0.97
def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else np.nan
    except (ValueError, TypeError):
        return np.nan


# Pace the HSCI index request. No individual-stock requests. Do not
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


# HKEX two-line quotation layout, validated against iFinD in Actions V4/V5.
NUM = r'(?:[\d,]+(?:\.\d+)?|N/A|-)'
FIRST = re.compile(r'^\s*\*?\s*(\d{1,5})[#*]?\s*\S.*?\s+(HKD)\s+('+NUM+r')\s+('+NUM+r')\s+('+NUM+r')\s+('+NUM+r')\s*$', re.I)
SECOND = re.compile(r'^\s*('+NUM+r')\s+('+NUM+r')\s+('+NUM+r')\s+('+NUM+r')\s*$', re.I)
STATUS = re.compile(r'^\s*\*?\s*(\d{1,5})[#*]?\s*\S.*?\s+HKD\s+TRADING\s+(SUSPENDED|HALTED)\s*$', re.I)
REPORT_URL = 'https://www.hkex.com.hk/eng/stat/smstat/dayquot/d%se.htm'
CACHE_VERSION = 'hkex-report-v1'


def parse_report(raw, wanted):
    lines=raw.splitlines(); out={}; status={}
    for i,line in enumerate(lines):
        flag=STATUS.fullmatch(line)
        if flag:
            k=f'{int(flag[1]):05d}'
            if k in wanted: status[wanted[k]]=flag[2].lower()
            continue
        a=FIRST.fullmatch(line)
        if not a: continue
        k=f'{int(a[1]):05d}'
        if k not in wanted or i+1==len(lines): continue
        b=SECOND.fullmatch(lines[i+1])
        if not b: continue
        c=wanted[k]; close=num(b[1].replace(',','')); amount=num(b[4].replace(',',''))
        # HKEX prints '-' in both share-volume and turnover for no trades.
        # Only this explicitly paired marker is converted to zero. Never invent a close.
        if a[6]=='-' and b[4]=='-':
            amount=0.0
        if not (np.isfinite(close) and close>0 and np.isfinite(amount) and amount>=0):
            status[c]='no_valid_published_close_or_turnover';continue
        if c in out:
            raise RuntimeError(f'Duplicate HKEX quotation for {c}')
        out[c]=(c,close,amount)
    return pd.DataFrame(list(out.values()),columns=['code','close','amount']),status


class ReportPending(RuntimeError): pass


def fetch_report(day,wanted):
    url=REPORT_URL % day.strftime('%y%m%d')
    with requests.get(url,stream=True,timeout=(15,60),headers={'User-Agent':'HKERM personal research'}) as r:
        if r.status_code==404: raise ReportPending(f'No HKEX report: {day.date()} (HTTP 404)')
        r.raise_for_status(); buf=bytearray()
        for chunk in r.iter_content(65536):
            buf.extend(chunk)
            if len(buf)>100_000_000: raise RuntimeError('HKEX report exceeded size limit')
    raw=unescape(re.sub(r'<[^>]+>','',buf.decode('utf-8','replace'))).replace('\xa0',' ')
    if 'DAILY QUOTATIONS' not in raw.upper() or day.strftime('%d %b %Y').upper() not in raw.upper():
        raise RuntimeError(f'Invalid HKEX report date/heading: {day.date()}')
    return parse_report(raw,wanted)


def init_report_cache(root):
    # Existing workflow already restores/saves this directory on failure.
    cache=root/'.hkerm_quote_cache'; cache.mkdir(exist_ok=True)
    state=cache/'state.json'
    try: old=json.loads(state.read_text())
    except (OSError,ValueError): old={}
    if old.get('version')!=CACHE_VERSION:
        shutil.rmtree(cache);cache.mkdir()
    state.write_text(json.dumps({'version':CACHE_VERSION}),encoding='utf-8')
    return cache


def cached_report(cache,day,wanted):
    p=cache/f'hkex-{day.date()}.json'
    if p.exists():
        try:
            j=json.loads(p.read_text());d=pd.DataFrame(j['rows'],columns=['code','close','amount'])
            if (j['version']==CACHE_VERSION and j['date']==str(day.date()) and len(d)>0 and
                not d.code.duplicated().any() and set(d.code)<=set(wanted.values()) and
                np.isfinite(d[['close','amount']].to_numpy()).all() and (d.close>0).all() and (d.amount>=0).all()):
                return d,j['status']
        except (ValueError,KeyError,TypeError,OSError): pass
        p.unlink(missing_ok=True)
    d,status=fetch_report(day,wanted)
    # Save only plausible actual reports. Coverage/overlap are rechecked on every run.
    if len(d)>=.95*len(wanted):
        tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps({'version':CACHE_VERSION,'date':str(day.date()),'rows':d.values.tolist(),'status':status}),encoding='utf-8');os.replace(tmp,p)
    return d,status


def check_overlap(old,got,day):
    joined=old.merge(got,on='code',suffixes=('_old','_new'))
    p=np.isclose(joined.close_old,joined.close_new,rtol=.0005,atol=.001)
    a=np.isclose(joined.amount_old,joined.amount_new,rtol=.005,atol=1)
    print(f'Overlap {day.date()}: {len(joined)}/{len(old)}, close {p.mean():.2%}, amount {a.mean():.2%}',flush=True)
    if len(joined)<.97*len(old) or p.mean()<.99 or a.mean()<.97:
        print(joined.loc[~(p&a)].head(20).to_string(index=False))
        raise RuntimeError('HKEX price/turnover overlap quality check failed')
    return {'date':str(day.date()),'matched':len(joined),'close_match':float(p.mean()),'amount_match':float(a.mean())}


def apply_caps(got,shares,anchor,status,day):
    got=got.copy();got['cap']=got.close*got.code.map(shares)
    no_cap=sorted(got.loc[~(np.isfinite(got.cap)&(got.cap>0)),'code'])
    got=got[np.isfinite(got.cap)&(got.cap>0)].copy()
    covered=anchor.index.intersection(got.code)
    coverage=len(covered)/len(anchor); cap_coverage=float(anchor.loc[covered,'cap'].sum()/anchor.cap.sum())
    missing=sorted(set(anchor.index)-set(got.code))
    audit={'date':str(day.date()),'stock_count':len(got),'active_coverage':coverage,'anchor_cap_coverage':cap_coverage,
           'missing_codes':{c:('no_known_share_count' if c in no_cap else status.get(c,'not_parsed_or_not_published')) for c in missing},
           'no_known_share_count':no_cap,'zero_turnover_codes':sorted(got.loc[got.amount==0,'code']),
           'cap_method':'close_times_last_known_shares'}
    print(f'{day.date()}: {len(got)} stocks; coverage={coverage:.2%}; cap coverage={cap_coverage:.2%}; missing={missing}',flush=True)
    if coverage<MIN_COVERAGE or cap_coverage<MIN_COVERAGE:
        raise RuntimeError(f'HKEX insufficient coverage: {audit}')
    return got,audit


def fetch_index(last,target):
    # One index request; retry only a transient transport failure once, after
    # cooldown. Do not retry explicit 403/429 or schema/identity failures.
    try:return history('124.HSCI',last,target)
    except EastmoneyUnavailable as exc:
        cause=exc.__cause__
        if not isinstance(cause,(requests.ConnectionError,requests.Timeout)):
            raise
        print('HSCI transient transport error; one retry after 30s cooldown',flush=True)
        time.sleep(30)
        return history('124.HSCI',last,target)


def validate_index(idx,b,last,sessions):
    old=idx.loc[idx.date==last,'close']
    if len(old)!=1 or not np.isclose(old.iloc[0],b.loc[b.date==last,'close'].iloc[0],rtol=0,atol=.05):
        raise RuntimeError('HSCI overlap mismatch; no index substitution')
    if idx.date.duplicated().any() or not np.isfinite(idx.close).all() or not (idx.close>0).all():
        raise RuntimeError('HSCI invalid or duplicate data')
    observed=set(idx.date)-{last};prefix=sessions[:len(observed)]
    if observed!=set(prefix):raise RuntimeError('HSCI contains a gap or an unexpected session')
    return idx.set_index('date').close,prefix


def summary(msg):
    print(msg,flush=True)
    path=os.environ.get('GITHUB_STEP_SUMMARY')
    if path:
        with open(path,'a',encoding='utf-8') as f:f.write(msg+'\n\n')


def update(root,now,dry_run=False):
    s,q,b,m,t=read_inputs(root);last=b.date.max();sessions=expected_sessions(last,now)
    if not len(sessions):
        summary(f'NO_UPDATE_NEEDED: already current through {last.date()}');return
    requested=sessions[-1];keys={canonical(c):c for c in m.code}
    if len(keys)!=len(m):raise RuntimeError('Ambiguous original stock codes')
    # Shares are estimated from the most recent original observed cap/close.
    # On subsequent runs the same share estimate is carried; never use a future quote.
    recent=s.sort_values('date').drop_duplicates('code',keep='last').set_index('code')
    shares=(recent.cap/recent.close).where((recent.cap>0)&(recent.close>0))
    anchor=recent.loc[shares.notna()&np.isfinite(shares)&(shares>0)].copy()
    if anchor.empty:raise RuntimeError('No valid historical share anchors')
    cache=init_report_cache(root)
    overlaps=[]
    for day in b.date.sort_values().iloc[-2:]:
        got,_=cached_report(cache,day,keys)
        overlaps.append(check_overlap(s.loc[s.date==day,['code','close','amount']],got,day))
    prepared={};audit=[]
    for day in sessions:
        try:got,status=cached_report(cache,day,keys)
        except ReportPending:
            if day!=requested:raise
            print(f'PENDING_REPORT: {day.date()} not available; preserve contiguous earlier dates',flush=True);break
        got,a=apply_caps(got,shares,anchor,status,day)
        prepared[day]=got;audit.append(a)
    if not prepared:
        summary(f'PENDING_REPORT: no new published session; database remains {last.date()}; requested {requested.date()}');return
    sessions=pd.DatetimeIndex(list(prepared));report_target=sessions[-1];target=report_target
    # No second individual-stock supplier. HSCI remains the original separately
    # retrieved 124.HSCI index; one request per run, never substitute HSI.
    idx,index_sessions=validate_index(fetch_index(last,target),b,last,sessions)
    if not len(index_sessions):
        summary(f'PENDING_HSCI: no new published benchmark session; database remains {last.date()}; report through {report_target.date()}');return
    sessions=index_sessions;target=sessions[-1];audit=audit[:len(sessions)]
    if target!=report_target: print(f'PENDING_HSCI: benchmark through {target.date()}; report through {report_target.date()}',flush=True)
    old_s,old_q,old_b=s,q,b
    for day,a in zip(sessions,audit):
        s,q,b=calculate_day(s,q,b,m,t,day,prepared[day],float(idx.loc[day]))
        d=q[q.date==day];prev=q[q.date==b.date.sort_values().iloc[-2]]
        zeros=set(d.loc[d.n_1==0,'sector_id']);new=sorted(zeros&set(prev.loc[prev.n_1>0,'sector_id']))
        # Existing algorithm already defines empty sectors as n=0/NaN.
        # Do not invent a 0% return or change RRG segmentation; log every missing sector.
        a['empty_sectors']=sorted(zeros);a['new_empty_sectors']=new
        a['empty_sector_members']={sid:sorted(m.loc[m.sector_id==sid,'code']) for sid in sorted(zeros)}
        if new:print(f'SECTOR_UNAVAILABLE {day.date()}: {new}; members={a["empty_sector_members"]}',flush=True)
        if len(d)!=len(t) or set(d.sector_id)!=set(t.sector_id):raise RuntimeError('Sector taxonomy changed')
        for h in HORIZONS:
            if not d.loc[d[f'n_{h}']==0,f'ret_{h}'].isna().all():raise RuntimeError('Empty sector has fabricated return')
            if not np.isfinite(d.loc[d[f'n_{h}']>0,f'ret_{h}']).all():raise RuntimeError('Invalid nonempty sector return')
    assert not s.duplicated(['date','code']).any() and not q.duplicated(['date','sector_id']).any() and not b.date.duplicated().any()
    assert set(s.date)==set(q.date)==set(b.date)
    for prior,after in [(old_s,s),(old_q,q),(old_b,b)]:
        pd.testing.assert_frame_equal(prior.reset_index(drop=True),after[after.date<=last].reset_index(drop=True),check_dtype=False)
    # Run original RRG implementation on the actual complete result before publication.
    from hkerm_rotation import rrg_coordinates
    rrg=rrg_coordinates(q,b);latest=rrg[rrg.date==target]
    rrg_count=int((np.isfinite(latest.x)&np.isfinite(latest.y)).sum())
    if len(latest)!=len(t) or rrg_count==0:raise RuntimeError('RRG output invalid')
    cache_patch=patch_cache(root)
    manifest_path=root/'HK_DATA_SYNC_MANIFEST.json'
    old_manifest=json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else {}
    manifest={'release_id':f'HK_HKEX_{now.strftime("%Y%m%dT%H%M%S")}', 'asof':str(target.date()),'requested_asof':str(requested.date()),'pending_report':report_target!=requested,'pending_index':target!=report_target,'report_asof':str(report_target.date()),
              'created':now.isoformat(),'prior_asof':str(last.date()),'source':'HKEX Daily Quotations','benchmark':'Eastmoney 124.HSCI','price_adjustment':'none',
              'fields':['stock_daily.csv.gz','sector_daily.csv.gz','benchmark.csv'],'cap_method':'official close * last known shares inferred from historical cap/close; not daily verified issued shares',
              'overlap_checks':overlaps,'daily_audit':old_manifest.get('daily_audit',[])+audit,'latest_rrg_valid_sectors':rrg_count,'latest_rrg_total_sectors':len(t)}
    if dry_run:
        summary(f'DRY_RUN_VALIDATED: {last.date()} -> {target.date()}, {rrg_count}/{len(t)} RRG coordinates; no files written');return
    with tempfile.TemporaryDirectory(dir=root) as temp:
        tmp=Path(temp)
        for df,name,order in [(s,'stock_daily.csv.gz',['code','date']),(q,'sector_daily.csv.gz',['sector_id','date']),(b,'benchmark.csv',['date'])]:
            kwargs={'compression':{'method':'gzip','mtime':0}} if name.endswith('.gz') else {}
            df.sort_values(order).to_csv(tmp/name,index=False,date_format='%Y-%m-%d',**kwargs)
        (tmp/'HK_DATA_SYNC_MANIFEST.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if cache_patch is not None:(tmp/'app.py').write_bytes(cache_patch)
        for name in manifest['fields']:
            test=pd.read_csv(tmp/name,parse_dates=['date']);assert test.date.max()==target and len(test)>0
        # All data are staged and validated first; existing Action commits the
        # three files, manifest and cache adapter together only on success.
        for name in manifest['fields']:os.replace(tmp/name,root/'data'/name)
        os.replace(tmp/'HK_DATA_SYNC_MANIFEST.json',manifest_path)
        if cache_patch is not None:os.replace(tmp/'app.py',root/'app.py')
    shutil.rmtree(cache,ignore_errors=True)
    summary(f'HKERM_DATA_VALIDATED: {last.date()} -> {target.date()}; {len(sessions)} sessions; RRG {rrg_count}/{len(t)}; requested {requested.date()}; ready for GitHub commit')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--dry-run',action='store_true');a=p.parse_args()
    update(ROOT,datetime.now(HK),a.dry_run)
