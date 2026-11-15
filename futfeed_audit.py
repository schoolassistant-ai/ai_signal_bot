"""T1.3: the daily WebSocket-vs-archive check of the futures feed. Once yesterday's data.binance.vision daily file exists for a coin, every
cached bar of that UTC day is compared with the archive (open/high/low/close/base volume/quote volume); the maximum relative difference is
logged, stored (futcache/audit_<day>.json) and shown as ONE line in the daily report. Anything beyond rounding raises ONE labelled alert
through the injected alert function. Pure comparison + formatting here; futfeed.FutFeed schedules it. Public archive only: no fapi weight,
no order path, no telegram import."""
import json
import os

import numpy as np

REL_TOL = 1e-6                    # "rounding": the WS candle and the archive row are the same exchange numbers, so anything above this is a real difference
MISSING_ALERT_FRAC = 0.02         # bars of the day the archive has but the cache never had (or vice versa) - alert above this share
COLS = ('open', 'high', 'low', 'close', 'base_volume', 'quote_volume')
LABEL = '🧪 ظل | '


def day_bounds_ms(day):
    """'YYYY-MM-DD' (UTC) -> [start_ms, end_ms)."""
    import calendar
    import time
    s = calendar.timegm(time.strptime(day, '%Y-%m-%d')) * 1000
    return s, s + 24 * 3_600_000


def compare_coin(cache_arr, archive_arr, day, ws_times=None):
    """Compares the bars of one UTC day. cache_arr / archive_arr: float64 [n,7] (t,o,h,l,c,base_vol,quote_vol).
    ws_times: set of bar open times (ms) known to have been delivered by the WebSocket; when given only those are compared for value
    differences (the others came from the archive seed or a REST backfill) and counted separately."""
    lo, hi = day_bounds_ms(day)
    c = cache_arr[(cache_arr[:, 0] >= lo) & (cache_arr[:, 0] < hi)] if len(cache_arr) else cache_arr
    a = archive_arr[(archive_arr[:, 0] >= lo) & (archive_arr[:, 0] < hi)] if len(archive_arr) else archive_arr
    ct, at = set(c[:, 0].astype(np.int64).tolist()), set(a[:, 0].astype(np.int64).tolist())
    both = sorted(ct & at)
    cidx = {int(t): i for i, t in enumerate(c[:, 0])}
    aidx = {int(t): i for i, t in enumerate(a[:, 0])}
    ws_set = {int(t) for t in ws_times} if ws_times is not None else None
    compared = [t for t in both if ws_set is None or t in ws_set]
    max_rel, bad = 0.0, 0
    for t in compared:
        x, y = c[cidx[t], 1:7], a[aidx[t], 1:7]
        denom = np.maximum(np.abs(y), 1e-12)
        rel = float(np.max(np.abs(x - y) / denom))
        max_rel = max(max_rel, rel)
        bad += rel > REL_TOL
    return dict(bars_cache=len(ct), bars_archive=len(at), compared=len(compared), bad=int(bad), max_rel=max_rel,
                missing_in_cache=len(at - ct), missing_in_archive=len(ct - at))


def summarize(day, per_coin, skipped):
    """per_coin: {symbol: compare_coin result}. skipped: coins whose archive file was not published / not in the cache."""
    tot = lambda k: int(sum(r[k] for r in per_coin.values()))  # noqa: E731
    worst = sorted(per_coin.items(), key=lambda kv: -kv[1]['max_rel'])[:3]
    arch = tot('bars_archive')
    missing = tot('missing_in_cache') + tot('missing_in_archive')
    out = dict(day=day, coins=len(per_coin), skipped=len(skipped), bars=tot('compared'), bad=tot('bad'),
               max_rel=max([r['max_rel'] for r in per_coin.values()] or [0.0]), missing=missing,
               missing_frac=(missing / arch) if arch else 0.0, worst=[[s, r['max_rel']] for s, r in worst])
    out['alert'] = bool(out['bad'] > 0 or out['missing_frac'] > MISSING_ALERT_FRAC)
    return out


def line(res):
    """ONE Arabic line (logical order) for the daily report; '' when there is nothing to say."""
    if not res:
        return ''
    if res.get('unavailable'):
        return f"{LABEL}فحص الشموع (WS مقابل الأرشيف) {res['day']}: الأرشيف لسه مش منشور - هنحاول تاني."
    if not res['bars']:
        return f"{LABEL}فحص الشموع (WS مقابل الأرشيف) {res['day']}: مفيش شموع WS للمقارنة (إعادة تشغيل؟) | ناقص {res['missing']}"
    head = f"{LABEL}فحص الشموع (WS مقابل الأرشيف) {res['day']}: {res['coins']} عملة، {res['bars']} شمعة، أقصى فرق {res['max_rel']:.1e}"
    if res['alert']:
        w = res['worst'][0] if res['worst'] else ['؟', 0.0]
        return f"{head} | ⚠️ شموع مختلفة {res['bad']} | ناقص {res['missing']} ({res['missing_frac'] * 100:.1f}%) | أسوأ {w[0]}"
    return f'{head} | ناقص {res["missing"]} ✅'


def alert_text(res):
    return (f"{LABEL}⚠️ فرق بين شموع الـ WebSocket وأرشيف Binance ليوم {res['day']}: شموع مختلفة {res['bad']}، ناقص {res['missing']} "
            f"({res['missing_frac'] * 100:.1f}%)، أقصى فرق {res['max_rel']:.1e}. الشموع دي بتغذي موديل الظل بس - مفيش تأثير على التداول.")


# ---------------------------------------------------------------------------------------------------- storage
def path(root, day):
    return os.path.join(root, f'audit_{day}.json')


def save(root, res):
    tmp = path(root, res['day']) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(res, f)
    os.replace(tmp, path(root, res['day']))


def load_latest(root):
    try:
        names = sorted(f for f in os.listdir(root) if f.startswith('audit_') and f.endswith('.json'))
        if not names:
            return None
        with open(os.path.join(root, names[-1]), encoding='utf-8') as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def prune(root, keep=7):
    names = sorted(f for f in os.listdir(root) if f.startswith('audit_') and f.endswith('.json'))
    for f in names[:-keep]:
        try:
            os.remove(os.path.join(root, f))
        except OSError:
            pass
