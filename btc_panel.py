"""A50 (STATUS_EXPORT_BTC, default off; Ahmed 2026-12-08): the dashboard's BTC panel, computed from the BTC 1H candles the hourly cycle already has
(no new request). Returns over 1 h / 2 h / 6 h / 24 h / 7 d (closed candles: the last close vs the close n hours earlier) and the position vs the DAILY
EMA50 / EMA200 (daily close = the last 1H close of each complete UTC day; the running day is left out).

An EMA is shown only when its seed weighs <= 5 % (n >= ln 0.05 / ln(1 - 2/(span+1)) complete days: EMA50 75 days, EMA200 300 days).
Daily closes (Ahmed 2026-12-08): ONE spot /api/v3/klines BTCUSDT 1d request (limit 400, weight 2) per UTC day, made by the status-export thread only
between :15 and :50 (never the :00-:05 rush), through binance._get (an active ban blocks it; tries=1), 1 h pause after a failure. Without it (not fetched
yet / failed) the daily closes come from the cycle's 2500 hourly candles (~104 days: EMA200 then shows 'needs N days'). compute() never sends a request."""
import math

import numpy as np

RET_HOURS = (('ret_1h', 1), ('ret_2h', 2), ('ret_6h', 6), ('ret_24h', 24), ('ret_7d', 168))
SEED_WEIGHT = 0.05
KEYS = ('as_of', 'price', 'ret_1h', 'ret_2h', 'ret_6h', 'ret_24h', 'ret_7d', 'days', 'daily_source', 'ema50', 'ema50_dist_pct', 'ema50_needs_days',
        'ema200', 'ema200_dist_pct', 'ema200_needs_days')
LAST = {}                                 # the latest panel (written by the cycle thread, read by the export thread as one dict swap)
DAILY = {}                                # {'day': 'YYYY-MM-DD', 'closes': [complete daily closes, oldest first]} (one dict swap by the export thread)
_TRY = {'next': 0.0, 'day': None, 'n': 0}
MAX_TRIES_PER_DAY = 3
DAILY_LIMIT = 400
QUIET_MIN, QUIET_MAX = 15, 50
RETRY_S = 3600


def maybe_fetch_daily(now_s, get=None):
    """The once-a-day BTC 1d request (status-export thread only). Returns 'fetched' | 'skip:<why>' | 'error:<class>'. Never raises."""
    global DAILY
    try:
        from datetime import datetime, timezone
        dt = datetime.fromtimestamp(now_s, timezone.utc)
        today = dt.strftime('%Y-%m-%d')
        if DAILY.get('day') == today:
            return 'skip:done'
        if not QUIET_MIN <= dt.minute < QUIET_MAX:
            return 'skip:minute'
        if now_s < _TRY['next']:
            return 'skip:retry'
        if _TRY['day'] != today:
            _TRY.update(day=today, n=0)
        if _TRY['n'] >= MAX_TRIES_PER_DAY:
            return 'skip:max_tries'                               # review: at most 3 single-base requests a UTC day, even when every try fails
        _TRY['n'] += 1
        _TRY['next'] = now_s + RETRY_S
        if get is None:
            import binance
            import config
            get = lambda: binance._get('/api/v3/klines', {'symbol': 'BTCUSDT', 'interval': '1d', 'limit': DAILY_LIMIT},   # noqa: E731
                                       bases=list(config.SPOT_BASES)[:1], tries=1)          # ONE request: the first base only (review)
        rows = get()
        day0 = int(datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc).timestamp() * 1000)
        closes = [float(r[4]) for r in rows if int(r[0]) < day0]            # the running UTC day is not a daily close
        if len(closes) < 2 or not all(math.isfinite(x) and x > 0 for x in closes):
            return 'error:bad_rows'
        DAILY = {'day': today, 'closes': closes}
        return 'fetched'
    except Exception as e:  # noqa: BLE001
        return f'error:{e.__class__.__name__}'


def min_days(span, seed=SEED_WEIGHT):
    return int(math.ceil(math.log(seed) / math.log(1 - 2.0 / (span + 1))))


def _ema(x, span):
    a = 2.0 / (span + 1)
    e = float(x[0])
    for v in x[1:]:
        e = a * float(v) + (1 - a) * e
    return e


def compute(df):
    """df: closed 1H candles (time = open time, UTC naive, ascending; close). The panel dict (KEYS) or None."""
    try:
        if df is None or len(df) < 2:
            return None
        t = df['time'].reset_index(drop=True)
        c = df['close'].astype(float).to_numpy()
        if not np.isfinite(c[-1]) or c[-1] <= 0:
            return None
        out = dict.fromkeys(KEYS)
        out['as_of'] = (t.iloc[-1] + np.timedelta64(1, 'h')).isoformat()
        out['price'] = round(float(c[-1]), 8)
        by_t = dict(zip(t.to_numpy(), c))                    # by timestamp: a missing hour leaves that return empty, never a longer span (review)
        for k, n in RET_HOURS:
            ref = by_t.get((t.iloc[-1] - np.timedelta64(n, 'h')).to_datetime64())
            if ref is not None and np.isfinite(ref) and ref > 0:
                out[k] = round((c[-1] / ref - 1) * 100, 3)
        day = t.dt.floor('D')
        last_per_day = df.assign(_d=day.to_numpy()).groupby('_d', sort=True)['close'].last().astype(float)
        today = day.iloc[-1]
        complete = [d for d in last_per_day.index if d < today or t.iloc[-1].hour == 23]       # the running UTC day is not a daily close yet
        daily = last_per_day.loc[complete].to_numpy()
        out['daily_source'] = '1h'
        d1 = DAILY.get('closes')
        last_day = (t.iloc[-1] + np.timedelta64(1, 'h')).strftime('%Y-%m-%d')
        prev_day = (t.iloc[-1] + np.timedelta64(1, 'h') - np.timedelta64(1, 'D')).strftime('%Y-%m-%d')
        if d1 and DAILY.get('day') in (last_day, prev_day) and len(d1) >= len(daily):        # review: stale daily closes are never shown as current
            daily = np.asarray(d1, dtype=float)
            out['daily_source'] = '1d'
        out['days'] = len(daily)
        for span in (50, 200):
            need = min_days(span)
            if len(daily) >= need:
                e = _ema(daily, span)
                out[f'ema{span}'] = round(e, 8)
                out[f'ema{span}_dist_pct'] = round((c[-1] / e - 1) * 100, 3)
            else:
                out[f'ema{span}_needs_days'] = need
        return out
    except Exception:  # noqa: BLE001
        return None


def update(df):
    """Called by the hourly cycle with data['BTCUSDT'] (STATUS_EXPORT_BTC only). Never raises."""
    global LAST
    p = compute(df)
    if p is not None:
        LAST = p
