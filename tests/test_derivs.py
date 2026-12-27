"""derivs.py: point-in-time derivatives features and the I-020 rules. Synthetic files only, no network."""
import hashlib
import io
import zipfile

import numpy as np
import pytest

import derivs as DV
import futarchive as FA

H = 3_600_000
DAY = 86_400_000
D0 = 1_796_083_200_000            # 2026-12-01 00:00 UTC
HEAD = 'create_time,symbol,sum_open_interest,sum_open_interest_value,count_toptrader_long_short_ratio,sum_toptrader_long_short_ratio,count_long_short_ratio,sum_taker_long_short_vol_ratio'


def stamp(ms):
    return np.datetime64(int(ms // 1000), 's').astype(str).replace('T', ' ')


def metrics_csv(rows):
    return (HEAD + '\n' + '\n'.join(f'{stamp(t)},X,{oi},0,1,1,1,{r}' for t, oi, r in rows) + '\n').encode()


def zipped(name, data):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr(name, data)
    return b.getvalue()


def put(cache, key, z):
    p = FA._local(cache, key)
    import os
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(z)
    with open(p + '.sha256', 'w') as f:
        f.write(hashlib.sha256(z).hexdigest())


def day_rows(day_ms, f_oi=lambda t: 100.0, f_r=lambda t: 1.0):
    return [(day_ms + k * 300_000, f_oi(day_ms + k * 300_000), f_r(day_ms + k * 300_000)) for k in range(288)]


def test_parse_metrics_sorts_dedups_and_skips_junk():
    rows = [(D0 + 3 * 300_000, 3, 1.0), (D0, 1, 1.0), (D0 + 300_000, 2, 1.0), (D0, 99, 1.0)]
    csv = metrics_csv(rows) + b'junk,line\n'
    t, oi, r = DV.parse_metrics(csv)
    assert list(t) == [D0, D0 + 300_000, D0 + 900_000] and list(oi) == [1, 2, 3]       # sorted, the duplicate stamp keeps the first row seen after sorting


def test_oi24_uses_only_rows_published_before_t_minus_5_minutes():
    T = D0 + 30 * H
    t = np.arange(D0, T + H, 300_000)
    oi = np.full(len(t), 100.0)
    oi[(t >= T - 24 * H - LAG()) & (t <= T - 24 * H)] = 100.0
    oi[t == T - 5 * 60_000] = 120.0                                  # the last allowed row
    oi[t > T - 5 * 60_000] = 5000.0                                  # published after the decision: must not be used
    m = dict(t=t, oi=oi, r=np.ones(len(t)))
    assert DV.oi24(m, np.array([T]))[0] == pytest.approx(0.20)


def LAG():
    return DV.LAG_MS


def test_oi24_is_nan_when_the_row_is_stale_or_missing():
    T = D0 + 30 * H
    t = np.arange(D0, T - 40 * 60_000, 300_000)                      # nothing in the last 40 minutes
    m = dict(t=t, oi=np.full(len(t), 100.0), r=np.ones(len(t)))
    assert np.isnan(DV.oi24(m, np.array([T]))[0])
    assert np.isnan(DV.oi24(dict(t=np.zeros(0, np.int64), oi=np.zeros(0), r=np.zeros(0)), np.array([T]))[0])


def test_tk24_window_bounds_and_min_rows():
    T = D0 + 30 * H
    t = np.arange(T - 25 * H, T + H, 300_000)
    r = np.full(len(t), 1.0)
    inside = (t > T - 24 * H - 300_000) & (t <= T - 300_000)
    assert inside.sum() == 288
    r[inside] = 3.0                                                  # (3-1)/(3+1) = 0.5
    r[t > T - 300_000] = 0.01                                        # after the cut: must not count
    r[t <= T - 24 * H - 300_000] = 0.01                              # before the window: must not count
    m = dict(t=t, oi=np.ones(len(t)), r=r)
    assert DV.tk24(m, np.array([T]))[0] == pytest.approx(0.5)
    keep = ~(inside & (t < T - 24 * H + 100 * 300_000))               # drop 100 rows -> 188 < 200 valid
    m2 = dict(t=t[keep], oi=np.ones(keep.sum()), r=r[keep])
    assert np.isnan(DV.tk24(m2, np.array([T]))[0])
    r3 = r.copy()
    r3[inside] = np.where(np.arange(288) < 100, -1.0, 3.0)           # non-positive ratios are dropped: 188 valid
    assert np.isnan(DV.tk24(dict(t=t, oi=np.ones(len(t)), r=r3), np.array([T]))[0])


def test_prem_takes_the_bar_that_opened_two_hours_before_the_entry_bar():
    T = D0 + 5 * H
    t = np.arange(D0, D0 + 8 * H, H)
    c = np.arange(len(t), dtype=float) / 1000
    p = dict(t=t, c=c)
    assert DV.prem(p, np.array([T]))[0] == pytest.approx(3 / 1000)   # bar opened at 03:00, closed at 04:00 = T - 1 h; the 04:00 bar (closes AT T) is NOT used
    assert DV.prem(p, np.array([T + 12 * 60_000]))[0] == pytest.approx(3 / 1000)       # an entry stamp inside the hour maps to the same decision bar
    hole = dict(t=np.delete(t, 3), c=np.delete(c, 3))
    assert np.isnan(DV.prem(hole, np.array([T]))[0])                 # never forward-filled


def test_tercile_cuts_floor_and_crowded_rules():
    assert DV.tercile_cuts(np.arange(299.0)) is None
    lo, hi = DV.tercile_cuts(np.arange(300.0))
    assert lo == pytest.approx(299 / 3) and hi == pytest.approx(598 / 3)
    x = np.array([250.0, 250.0, 10.0, 10.0, 150.0, np.nan])
    side = np.array([1, -1, 1, -1, 1, 1])
    assert list(DV.crowded('P1', x, side, (lo, hi))) == [True, True, False, False, False, False]      # OI: top tertile, either side
    assert list(DV.crowded('P2', x, side, (lo, hi))) == [True, False, False, True, False, False]      # long in the top tertile, short in the bottom
    assert list(DV.crowded('P3', x, side, (lo, hi))) == [True, False, False, True, False, False]


def test_remove_mask_fits_cuts_on_earlier_folds_only_and_never_removes_a_nan():
    rng = np.random.RandomState(1)
    n = 900
    fold = np.repeat([0, 1, 2], 300)
    side = np.where(np.arange(n) % 2 == 0, 1, -1)
    x = rng.randn(n)
    x[fold == 2] += 100.0                                            # fold 2 is shifted: its cuts must come from folds 0-1, so almost all of it is above the top cut
    x[305] = np.nan
    feat = dict(oi24=x, tk24=x, prem=x)
    rm = DV.remove_mask('P1', feat, side, fold)
    assert not rm[fold == 0].any()                                   # no earlier fold: unfiltered
    assert rm[fold == 1].any()                                       # fold 1 has exactly 300 earlier rows: filtered (about a third)
    assert rm[fold == 2].mean() == 1.0 and not rm[305]
    mir = DV.remove_mask('P1', feat, side, fold, mirror=True)
    assert not (rm & mir).any()                                      # mirror removes exactly the finite signals the rule keeps
    assert (mir | rm)[np.isfinite(x) & (fold > 0)].all()
    short = DV.remove_mask('P1', dict(oi24=x[:500], tk24=x[:500], prem=x[:500]), side[:500], np.repeat([0, 1], 250))
    assert not short.any()                                           # only 250 earlier rows: unfiltered


def test_remove_mask_p2_is_side_aware():
    n = 1200
    fold = np.repeat([0, 1], 600)
    side = np.tile([1, -1], 600)
    x = np.tile(np.linspace(-1, 1, 600), 2)
    rm = DV.remove_mask('P2', dict(oi24=x, tk24=x, prem=x), side, fold)
    f1 = fold == 1
    assert rm[f1 & (side > 0)].mean() > 0.25 and (x[f1 & (side > 0) & rm] > 0).all()                # longs removed at the top
    assert (x[f1 & (side < 0) & rm] < 0).all()                                                       # shorts removed at the bottom


def test_build_features_from_a_cache_two_contracts_and_corrupt_files(tmp_path):
    cache = str(tmp_path / 'fa')
    day1, day2 = D0, D0 + DAY
    T = D0 + DAY + 12 * H
    for d in (day1, day2):
        ymd = stamp(d)[:10]
        put(cache, FA.path('metrics', 'AAAUSDT', ymd), zipped('m.csv', metrics_csv(day_rows(d, f_oi=lambda t: 100.0 + (t - D0) / H, f_r=lambda t: 3.0))))
    put(cache, FA.path('premium', 'AAAUSDT', '2026-12'), zipped('p.csv', 'open_time,open,high,low,close,volume,close_time\n' + '\n'.join(f'{D0 + k * H},0,0,0,{0.0001 * (k % 5)},0,{D0 + (k + 1) * H - 1}' for k in range(72)) + '\n'))
    # a second contract (1000x) carries the coin where the first has nothing (bad file for day 2)
    put(cache, FA.path('metrics', 'BBBUSDT', stamp(day2)[:10]), b'not a zip')
    sig = dict(cid=np.array([0, 0, 1]), te=np.array([T, T + H, T]))
    feat, cov = DV.build_features(sig, ['AAA', 'BBB'], {'AAA': ['AAAUSDT'], 'BBB': ['BBBUSDT']}, cache, D0, D0 + 3 * DAY, log=lambda *_: None)
    # AAA: OI(T-5m)/OI(T-24h-5m) - 1 with OI = 100 + hours since D0 (row at T-5m is hour 35.916): ratio of rows
    t_now = ((T - 300_000 - D0) // 300_000) * 300_000
    t_old = ((T - DAY - 300_000 - D0) // 300_000) * 300_000
    assert feat['oi24'][0] == pytest.approx((100 + t_now / H) / (100 + t_old / H) - 1)
    assert feat['tk24'][0] == pytest.approx(0.5) and feat['prem'][0] == pytest.approx(0.0001 * ((T // H * H - 2 * H - D0) // H % 5))
    assert np.isnan(feat['oi24'][2]) and np.isnan(feat['tk24'][2]) and np.isnan(feat['prem'][2])        # the corrupt / absent files are missing, not guessed
    assert cov['coins'] == 2 and cov['coins_with_data'] == 1
    cv = DV.coverage_by_month(feat, sig['te'])
    assert cv['2026-12']['oi24'] == 0.667 and DV.first_covered_month(cv) is None
    assert DV.fmt_coverage(cv, cov)[0].startswith('DERIVS COVERAGE: 1 of 2 coins')


def test_second_contract_fills_a_missing_value(tmp_path):
    cache = str(tmp_path / 'fa')
    T = D0 + DAY + 12 * H
    for d in (D0, D0 + DAY):
        put(cache, FA.path('metrics', '1000BBBUSDT', stamp(d)[:10]), zipped('m.csv', metrics_csv(day_rows(d, f_r=lambda t: 3.0))))
    sig = dict(cid=np.array([0]), te=np.array([T]))
    feat, _ = DV.build_features(sig, ['BBB'], {'BBB': ['BBBUSDT', '1000BBBUSDT']}, cache, D0, D0 + 3 * DAY, log=lambda *_: None)
    assert feat['tk24'][0] == pytest.approx(0.5) and feat['oi24'][0] == pytest.approx(0.0) and np.isnan(feat['prem'][0])


def test_plain_only_sensitivity_and_the_share_from_the_second_contract(tmp_path):
    cache = str(tmp_path / 'fa')
    T = D0 + DAY + 12 * H
    for d in (D0, D0 + DAY):
        put(cache, FA.path('metrics', '1000BBBUSDT', stamp(d)[:10]), zipped('m.csv', metrics_csv(day_rows(d, f_r=lambda t: 3.0))))
    sig = dict(cid=np.array([0]), te=np.array([T]))
    mp = {'BBB': ['BBBUSDT', '1000BBBUSDT']}
    feat, cov = DV.build_features(sig, ['BBB'], mp, cache, D0, D0 + 3 * DAY, log=lambda *_: None)
    assert cov['alt_share'] == 1.0 and cov['src']['tk24'][0] == 1 and cov['src']['prem'][0] == -1
    assert 'from a later (1000x) contract' in DV.fmt_coverage(DV.coverage_by_month(feat, sig['te']), cov)[0]
    feat2, cov2 = DV.build_features(sig, ['BBB'], mp, cache, D0, D0 + 3 * DAY, log=lambda *_: None, plain_only=True)
    assert np.isnan(feat2['tk24'][0]) and cov2['alt_share'] == 0.0
