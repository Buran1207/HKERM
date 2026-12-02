import re, math, requests, pandas as pd, numpy as np
from html import unescape
from datetime import datetime
from pathlib import Path
import update_hk_data as hk

# Candidate parser for the exchange's two-line quotations layout; must
# pass quantitative overlap checks before it can be considered for deployment.
NUM = r'(?:[\d,]+(?:\.\d+)?|N/A|-)'
FIRST = re.compile(r'^\s*\*?\s*(\d{1,5})\s+.+?\s+(HKD)\s+('+NUM+r')\s+('+NUM+r')\s+('+NUM+r')\s+('+NUM+r')\s*$', re.I)
SECOND = re.compile(r'^\s*('+NUM+r')\s+('+NUM+r')\s+('+NUM+r')\s+('+NUM+r')\s*$', re.I)
def number(x):
    try: return float(x.replace(',', ''))
    except ValueError: return np.nan

def parse(raw, wanted):
    lines = raw.splitlines()
    out = {}
    duplicates = set()
    for i,line in enumerate(lines[:-1]):
        a=FIRST.fullmatch(line)
        if not a: continue
        code=f'{int(a[1]):05d}'
        if code not in wanted: continue
        b=SECOND.fullmatch(lines[i+1])
        if not b: continue
        # HKEX header PRV.CLO./CLOSING: previous close on line one,
        # current close on line two; turnover is line two final field.
        close,amount=number(b[1]),number(b[4])
        if not (math.isfinite(close) and close>0 and math.isfinite(amount) and amount>=0): continue
        if code in out:
            duplicates.add(code)
        else: out[code]=(wanted[code],close,amount)
    if duplicates:
        raise ValueError(f'Ambiguous rows for {sorted(duplicates)[:30]}')
    return pd.DataFrame(out.values(),columns=['code','close','amount'])

# Real published HKEX example (2026-10-20): prev 65.90, close 65.45.
example = '     1 CKH HOLDINGS HKD 65.90 65.45 65.90 4,945,718\n       65.45 65.35 65.10 323,709,151'
ex = parse(example, {'00001':'0001.HK'}).iloc[0]
assert ex.close==65.45 and ex.amount==323709151
assert ex.close!=65.90


def fetch(day,wanted):
    url='https://www.hkex.com.hk/eng/stat/smstat/dayquot/d'+day.strftime('%y%m%d')+'e.htm'
    with requests.get(url,stream=True,timeout=(15,45),headers={'User-Agent':'HKERM research validation'}) as r:
        r.raise_for_status()
        buf=bytearray()
        for chunk in r.iter_content(65536):
            buf.extend(chunk)
            if len(buf)>100_000_000: raise RuntimeError('Report size exceeds safety bound')
    raw=unescape(re.sub(r'<[^>]+>','',buf.decode('utf-8','replace'))).replace('\xa0',' ')
    assert 'DAILY QUOTATIONS' in raw.upper(), 'Report heading missing'
    assert day.strftime('%d %b %Y').upper() in raw.upper(), 'Report date mismatch'
    lines=raw.splitlines()
    for i,line in enumerate(lines):
        if re.search(r'^\s*\*?\s*700\s+TENCENT\s+HKD\s+',line):
            print('Tencent report sample:',repr(line[:160]),repr(lines[i+1][:160] if i+1<len(lines) else ''))
            if FIRST.fullmatch(line) and i+1<len(lines) and SECOND.fullmatch(lines[i+1]): break
    return parse(raw,wanted)

s,q,b,m,t=hk.read_inputs(Path('.'))
now=datetime.now(hk.HK)
last=b.date.max(); sessions=hk.expected_sessions(last,now)
if not len(sessions): raise RuntimeError('No missing dates to validate')
target=sessions[-1]
requested_target=target
keys={hk.canonical(c):c for c in m.code}
assert len(keys)==len(m)
print(f'Full-universe preview: {len(keys)} securities; {len(sessions)} missing sessions; {last.date()} to {target.date()}')
anchor=s[s.date==last].set_index('code')
# Two actual prior sessions establish price and turnover semantics.
for day in b.date.sort_values().iloc[-2:]:
    got=fetch(day,keys)
    old=s.loc[s.date==day,['code','close','amount']]
    overlap=old.merge(got,on='code',suffixes=('_old','_new'))
    close_ok=np.isclose(overlap.close_old,overlap.close_new,rtol=.0005,atol=.001)
    amount_ok=np.isclose(overlap.amount_old,overlap.amount_new,rtol=.005,atol=1)
    print(f'Anchor {day.date()}: rows={len(overlap)}/{len(old)}, close match={close_ok.mean():.2%}, turnover match={amount_ok.mean():.2%}')
    if len(overlap)<.97*len(old) or close_ok.mean()<.99 or amount_ok.mean()<.97:
        print('Mismatch sample rows:',overlap.loc[~(close_ok&amount_ok)].head(20).to_string(index=False))
        print('Missing anchor codes:',sorted(set(old.code)-set(got.code)))
        raise RuntimeError('Candidate parser/units not validated; production untouched')
# Deliberately label all cap inputs as historical share proxies. They are
# NOT a newly verified daily total-share source and cannot pass production signoff.
last_rows=s.sort_values('date').drop_duplicates('code',keep='last').set_index('code')
shares=last_rows.cap/last_rows.close
quotes_by_day = {}
for day in sessions:
    try:
        got=fetch(day,keys)
    except requests.HTTPError as exc:
        # A same-day report can be published after the market closes.
        # Never skip a historical gap or suppress any other HTTP error.
        if (exc.response is not None and exc.response.status_code == 404
                and day == requested_target and day.date() == now.date()):
            print(f'PENDING REPORT: {day.date()} returned HTTP 404; validating the contiguous available history instead.', flush=True)
            break
        raise
    got['cap']=got.close*got.code.map(shares)
    got=got[got.cap.notna()&(got.cap>0)].copy()
    covered=anchor.index.intersection(got.code)
    coverage=len(covered)/len(anchor); cap_coverage=anchor.loc[covered,'cap'].sum()/anchor.cap.sum()
    print(f'{day.date()}: count={len(got)}; coverage={coverage:.2%}; anchor cap coverage={cap_coverage:.2%}; cap inputs are PROXIES only',flush=True)
    if coverage<.97 or cap_coverage<.97: raise RuntimeError('Insufficient coverage; production untouched')
    quotes_by_day[day]=got
if not quotes_by_day:
    raise RuntimeError('Latest report pending; no new published session to validate. No production changes.')
sessions=pd.DatetimeIndex(list(quotes_by_day))
target=sessions[-1]
assert list(sessions)==list(hk.expected_sessions(last,now)[:len(sessions)]), 'Non-contiguous historical sessions'
print(f'HKEX STOCK CHECK PASS: {len(sessions)} contiguous sessions through {target.date()}; requested {requested_target.date()}; cap proxy only.',flush=True)
if target != requested_target:
    print(f'PENDING: {requested_target.date()} not validated; do not report it as updated.',flush=True)
# Use Eastmoney for HSCI alone in the isolated preview, not as a fallback
# for any individual stock. No stock-level Eastmoney requests.
print('Starting HSCI benchmark validation; stock report validation is already complete.',flush=True)
idx=hk.history('124.HSCI',last,target)
assert set(idx.date)==set([last,*sessions]), 'HSCI history incomplete'
assert np.isclose(idx.loc[idx.date==last,'close'].iloc[0],b.loc[b.date==last,'close'].iloc[0],rtol=0,atol=.05), 'HSCI anchor mismatch'
if target==pd.Timestamp('2026-11-30'):
    assert np.isclose(idx.loc[idx.date==target,'close'].iloc[0],3284.06,rtol=0,atol=.05), 'HSCI official endpoint mismatch'
for day in sessions:
    got=quotes_by_day[day]
    s,q,b=hk.calculate_day(s,q,b,m,t,day,got,float(idx.loc[idx.date==day,'close'].iloc[0]))
    assert not q.loc[(q.date==day)&(q.n_1==0),'sector_id'].isin(q.loc[(q.date==b.date.sort_values().iloc[-2])&(q.n_1>0),'sector_id']).any(), 'New missing sector'
assert set(s.date)==set(q.date)==set(b.date)
print(f'Validated {len(sessions)} missing sessions through {target.date()}; cap proxy only; no production tables written.')
with open(__import__('os').environ['GITHUB_STEP_SUMMARY'],'a') as f:
    f.write(f'## HKEX preview\n\nRequested session: {requested_target.date()}; actual validated session: {target.date()}. Price/turnover overlap and daily coverage checks passed through {target.date()}. Any later session is pending and not validated. HSCI obtained separately. **All added cap values use historical share proxies, not verified daily shares. Production not approved or modified.**\n')
print("HKERM_PREVIEW_COMPLETE_V4", flush=True)
