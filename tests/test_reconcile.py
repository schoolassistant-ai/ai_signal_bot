"""Unit tests for tools/reconcile.py's independent re-simulation (simulate()) - not production
code, but this is the tool Section B's audit (and future weekly reconciliations) depend on, so it
needs its own correctness guarantee against synthetic candles (no network)."""
import os
import sys
from collections import namedtuple
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
import reconcile  # noqa: E402

Candle = namedtuple('Candle', 'time open high low close')


def _candles(specs, t0=None):
    t0 = t0 or datetime(2026, 1, 1)
    return [Candle(t0 + timedelta(hours=i + 1), o, h, l, c) for i, (o, h, l, c) in enumerate(specs)]


def test_sl_hit_long_is_minus_1r():
    rows = _candles([(100, 101, 97, 98)])  # low breaches sl=98
    r = reconcile.simulate(entry=100, sl=98, tp=[102, 104, 106], side='LONG', rows=rows)
    assert r['exit'] == 'SL'
    assert abs(r['realized_R'] - -1.0) < 1e-9
    assert r['bars'] == 1


def test_sl_hit_short_is_minus_1r():
    rows = _candles([(100, 103, 99, 101)])  # high breaches sl=102 for a short... use sl=103
    rows = _candles([(100, 104, 99, 101)])
    r = reconcile.simulate(entry=100, sl=103, tp=[98, 96, 94], side='SHORT', rows=rows)
    assert r['exit'] == 'SL'
    assert abs(r['realized_R'] - -1.0) < 1e-9


def test_tp1_alone_does_not_close_or_add_r():
    rows = _candles([(100, 102.5, 99.5, 102)])  # hits tp1=102 only
    r = reconcile.simulate(entry=100, sl=98, tp=[102, 104, 106], side='LONG', rows=rows)
    assert r is None  # not terminal - still open after this candle


def test_tp2_then_time_exit_realizes_1r_plus_time_leg():
    specs = [(100, 104.5, 99.5, 104)]  # bar1: TP1 + TP2 both hit -> remaining=0.5, realized=1.0
    specs += [(100, 100.5, 99.5, 101)] * 47  # 47 more bars, no TP3/SL -> time exit on bar 48
    rows = _candles(specs)
    r = reconcile.simulate(entry=100, sl=98, tp=[102, 104, 106], side='LONG', rows=rows)
    assert r['exit'] == 'TIME'
    assert r['bars'] == 48
    # realized = 1.0 (TP1+TP2 leg) + 0.5 * (101-100)/2 (remaining 50% marked to the 48th bar's close)
    assert abs(r['realized_R'] - (1.0 + 0.5 * (101 - 100) / 2)) < 1e-9


def test_tp3_full_close_is_plus_2pt5r():
    """TP1 locks nothing (full position held), TP2 locks 0.5*2=1.0 for the 50% closed there, TP3
    locks 0.5*3=1.5 for the remaining 50% - total +2.5R, not +3R (that would need 100% held to TP3)."""
    rows = _candles([(100, 107, 99.5, 106)])  # TP1, TP2, TP3 all in one candle
    r = reconcile.simulate(entry=100, sl=98, tp=[102, 104, 106], side='LONG', rows=rows)
    assert r['exit'] == 'TP3'
    assert abs(r['realized_R'] - 2.5) < 1e-9
    assert r['bars'] == 1


def test_sl_checked_before_tp_in_the_same_candle():
    """Both SL and TP1 inside the same candle's range - SL must win (conservative)."""
    rows = _candles([(100, 103, 97, 99)])  # low<=sl(98)? no here sl=99 and low=97<=99, high=103>=tp1=102
    r = reconcile.simulate(entry=100, sl=99, tp=[102, 104, 106], side='LONG', rows=rows)
    assert r['exit'] == 'SL'


def test_gap_in_candles_counts_as_one_bar_not_calendar_hours():
    """Missing hours (a gap) must count as 1 bar per returned row, matching trades.update()'s own
    bars-not-hours semantics - not 48 calendar hours."""
    t0 = datetime(2026, 1, 1)
    # 48 rows, but spaced 3 real hours apart each (a big data gap) - still exactly 48 bars.
    rows = [Candle(t0 + timedelta(hours=3 * (i + 1)), 100, 100.5, 99.5, 100) for i in range(48)]
    r = reconcile.simulate(entry=100, sl=98, tp=[102, 104, 106], side='LONG', rows=rows)
    assert r['exit'] == 'TIME'
    assert r['bars'] == 48


def test_no_terminal_condition_returns_none():
    rows = _candles([(100, 100.5, 99.5, 100)] * 5)
    r = reconcile.simulate(entry=100, sl=98, tp=[102, 104, 106], side='LONG', rows=rows)
    assert r is None


# ---------------- _candles_after caching: real bug found against production data ----------------

def _fake_df(start, n, close=100.0):
    """A pandas DataFrame shaped like binance.klines_range()'s real return value."""
    import pandas as pd
    times = [start + timedelta(hours=i) for i in range(n)]
    return pd.DataFrame({'time': times, 'open': close, 'high': close, 'low': close, 'close': close})


def test_an_earlier_signal_processed_after_a_later_one_still_gets_correctly_early_data(monkeypatch):
    """Reproduces a real mismatch found against production state.json: main()'s signal order is
    state['open'] + state['closed'] - a currently-open (usually more recent) signal on a symbol
    is processed before an older closed signal on the SAME symbol. The cache used to be keyed by
    symbol alone with no record of how far back it reaches - once populated by the later signal's
    narrower start_ms, the earlier signal's lookup silently reused that too-late-starting cache
    and missed its own real candles entirely."""
    import binance
    fetch_calls = []

    def fake_klines_range(symbol, start_ms):
        fetch_calls.append(start_ms)
        start = datetime(2026, 1, 1) + timedelta(milliseconds=start_ms - int(datetime(2026, 1, 1).timestamp() * 1000))
        return _fake_df(start, 2000)
    monkeypatch.setattr(binance, 'klines_range', fake_klines_range)

    cache = {}
    later_signal_time = datetime(2026, 1, 10)   # processed FIRST (simulates an open signal)
    earlier_signal_time = datetime(2026, 1, 1)  # processed SECOND (simulates an older closed one)

    reconcile._candles_after('ZZZUSDT', later_signal_time, cache)
    kind, rows = reconcile._candles_after('ZZZUSDT', earlier_signal_time, cache)

    assert kind == 'OK'
    assert rows, 'the earlier signal must get its own real candles, not an empty/too-late window'
    assert rows[0].time <= earlier_signal_time + timedelta(hours=1), \
        f'earliest row {rows[0].time} is after the earlier signal time {earlier_signal_time} - cache was not re-fetched'
    assert len(fetch_calls) == 2, 'the earlier call must trigger its own re-fetch, not reuse the too-late cache'


def test_a_later_signal_after_an_earlier_one_reuses_the_cache_without_refetching(monkeypatch):
    """The common case (signals processed oldest-first, as main() now sorts them): no redundant
    network call for a later signal on the same symbol once an earlier one already cached data
    that extends far enough forward (klines_range always fetches up to "now")."""
    import binance
    fetch_calls = []

    def fake_klines_range(symbol, start_ms):
        fetch_calls.append(start_ms)
        return _fake_df(datetime(2026, 1, 1), 2000)
    monkeypatch.setattr(binance, 'klines_range', fake_klines_range)

    cache = {}
    reconcile._candles_after('ZZZUSDT', datetime(2026, 1, 1), cache)
    reconcile._candles_after('ZZZUSDT', datetime(2026, 1, 10), cache)

    assert len(fetch_calls) == 1, 'a later after_dt already covered by the cache must not re-fetch'
