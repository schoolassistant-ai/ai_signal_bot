"""trades.update(): SL checked before TP inside the same candle; TP sequence correct;
50% closed at TP2, rest at TP3; time exit exactly at the 48th candle's close;
R results correct for LONG and SHORT, including gaps through the SL."""
from datetime import datetime, timedelta
import pandas as pd
import trades

T0 = datetime(2026, 1, 1, 0, 0, 0)


def make_sig(side, entry=100.0, atr=1.0, t0=T0):
    return trades.new_signal('XUSDT', 'X', 0.01, side, t0, entry, atr, 0.5, 'XUSDT')
    # risk = 2*atr; sl/tp set inside new_signal


def candles(rows, start=None):
    """rows: list of (hours_after_start, open, high, low, close)."""
    start = start or (T0 + timedelta(hours=1))  # sig['last_checked'] starts at t0 (signal_time)
    recs = [{'time': start + timedelta(hours=h), 'open': o, 'high': h_, 'low': l, 'close': c}
            for h, o, h_, l, c in rows]
    return pd.DataFrame(recs)


# ---- SL before TP in the same candle ----

def test_sl_checked_before_tp_same_candle_long():
    sig = make_sig('LONG', entry=100.0, atr=1.0)  # sl=98, tp1=102
    df = candles([(1, 100, 103, 97, 101)])  # candle touches both SL (97<=98) and TP1 (103>=102)
    ev = trades.update(sig, df)
    assert len(ev) == 1
    assert ev[0]['kind'] == 'sl'
    assert sig['hits'] == 0  # TP1 must not have been counted
    assert sig['remaining'] == 0


def test_sl_checked_before_tp_same_candle_short():
    sig = make_sig('SHORT', entry=100.0, atr=1.0)  # sl=102, tp1=98
    df = candles([(1, 100, 103, 97, 99)])  # touches SL (103>=102) and TP1 (97<=98)
    ev = trades.update(sig, df)
    assert ev[0]['kind'] == 'sl'
    assert sig['hits'] == 0


# ---- TP sequence: TP1 informational, TP2 closes 50%, TP3 closes the rest ----

def test_tp1_does_not_close_anything():
    sig = make_sig('LONG', entry=100.0, atr=1.0)  # tp1=102
    df = candles([(1, 100, 102.5, 99.5, 102.2)])
    ev = trades.update(sig, df)
    assert [e['kind'] for e in ev] == ['tp1']
    assert sig['hits'] == 1
    assert sig['remaining'] == 1.0
    assert sig['realized_R'] == 0.0


def test_tp2_closes_half_at_plus2R():
    sig = make_sig('LONG', entry=100.0, atr=1.0)  # tp1=102, tp2=104
    df = candles([(1, 100, 104.5, 99.5, 104.2)])  # jumps straight through tp1 and tp2
    ev = trades.update(sig, df)
    assert [e['kind'] for e in ev] == ['tp1', 'tp2']
    assert sig['hits'] == 2
    assert sig['remaining'] == 0.5
    assert abs(sig['realized_R'] - 0.5 * 2) < 1e-9


def test_tp3_closes_the_rest_at_plus3R_total():
    sig = make_sig('LONG', entry=100.0, atr=1.0)  # tp3=106
    df = candles([(1, 100, 106.5, 99.5, 106.2)])  # jumps through tp1, tp2, tp3 in one candle
    ev = trades.update(sig, df)
    assert [e['kind'] for e in ev] == ['tp1', 'tp2', 'tp3']
    assert sig['hits'] == 3
    assert sig['remaining'] == 0
    # TP2 banks 0.5*2 = 1.0, TP3 banks 0.5*3 = 1.5 -> total 2.5R
    assert abs(sig['realized_R'] - 2.5) < 1e-9


def test_tp_sequence_across_multiple_candles():
    sig = make_sig('LONG', entry=100.0, atr=1.0)
    df = candles([
        (1, 100, 102.5, 99.5, 102.2),   # TP1
        (2, 102, 104.5, 101.5, 104.2),  # TP2 -> 50% closed, +1.0R banked
        (3, 104, 106.5, 103.5, 106.2),  # TP3 -> rest closed, +1.5R more
    ])
    ev = trades.update(sig, df)
    assert [e['kind'] for e in ev] == ['tp1', 'tp2', 'tp3']
    assert sig['remaining'] == 0
    assert abs(sig['realized_R'] - 2.5) < 1e-9


# ---- time exit exactly at the 48th candle ----

def test_time_exit_exactly_at_48th_candle():
    sig = make_sig('LONG', entry=100.0, atr=1.0)
    # 47 quiet candles, then the 48th closes above entry with no SL/TP touch
    rows = [(h, 100, 100.5, 99.5, 100.1) for h in range(1, 48)]
    rows.append((48, 100, 101.0, 99.6, 100.8))
    df = candles(rows)
    ev = trades.update(sig, df)
    assert sig['bars'] == 48
    assert [e['kind'] for e in ev][-1] == 'time'
    assert sig['remaining'] == 0
    r = (100.8 - 100.0) / 2.0  # risk = 2
    assert abs(sig['realized_R'] - r) < 1e-9


def test_no_time_exit_before_48th_candle():
    sig = make_sig('LONG', entry=100.0, atr=1.0)
    rows = [(h, 100, 100.5, 99.5, 100.1) for h in range(1, 48)]  # only 47 candles
    df = candles(rows)
    ev = trades.update(sig, df)
    assert sig['bars'] == 47
    assert ev == []
    assert sig['remaining'] == 1.0


def test_time_exit_after_partial_tp2_uses_remaining_fraction():
    sig = make_sig('LONG', entry=100.0, atr=1.0)  # tp1=102, tp2=104
    rows = [(1, 100, 104.5, 99.5, 104.2)]  # TP2 hits on candle 1 -> remaining=0.5, +1.0R banked
    rows += [(h, 104, 104.5, 103.5, 104.1) for h in range(2, 48)]
    rows.append((48, 104, 105.0, 103.6, 104.6))
    df = candles(rows)
    ev = trades.update(sig, df)
    kinds = [e['kind'] for e in ev]
    assert kinds == ['tp1', 'tp2', 'time']  # TP1 and TP2 both fire in the jump-through candle
    assert sig['remaining'] == 0
    r_time = (104.6 - 100.0) / 2.0
    expected = 0.5 * 2 + 0.5 * r_time  # TP2 half + remaining half at time-exit price
    assert abs(sig['realized_R'] - expected) < 1e-9


# ---- R correctness including gaps through the SL ----

def test_gap_through_sl_long_fills_at_worse_of_open_or_sl():
    sig = make_sig('LONG', entry=100.0, atr=1.0)  # sl=98
    df = candles([(1, 97.0, 97.5, 95.0, 96.0)])  # opened BELOW sl already (gap down)
    ev = trades.update(sig, df)
    assert ev[0]['kind'] == 'sl'
    assert ev[0]['price'] == 97.0  # min(open, sl) = min(97, 98) = 97 (worse than sl)
    r = (97.0 - 100.0) / 2.0
    assert abs(sig['realized_R'] - r) < 1e-9


def test_gap_through_sl_short_fills_at_worse_of_open_or_sl():
    sig = make_sig('SHORT', entry=100.0, atr=1.0)  # sl=102
    df = candles([(1, 103.0, 105.0, 102.5, 104.0)])  # gapped up through the SL
    ev = trades.update(sig, df)
    assert ev[0]['kind'] == 'sl'
    assert ev[0]['price'] == 103.0  # max(open, sl) = max(103, 102) = 103 (worse than sl)
    r = -1 * (103.0 - 100.0) / 2.0
    assert abs(sig['realized_R'] - r) < 1e-9


def test_sl_without_gap_fills_at_sl_price():
    sig = make_sig('LONG', entry=100.0, atr=1.0)  # sl=98
    df = candles([(1, 99.0, 99.5, 97.0, 97.5)])  # opened above sl, wicked through it
    ev = trades.update(sig, df)
    assert ev[0]['price'] == 98.0  # min(open=99, sl=98) = 98
    assert abs(sig['realized_R'] - -1.0) < 1e-9  # exactly -1R


def test_short_profit_r_is_positive_when_price_falls():
    sig = make_sig('SHORT', entry=100.0, atr=1.0)  # tp1=98, tp2=96, tp3=94
    df = candles([(1, 100, 100.5, 93.5, 94.0)])  # drops straight through all three TPs
    ev = trades.update(sig, df)
    assert [e['kind'] for e in ev] == ['tp1', 'tp2', 'tp3']
    assert abs(sig['realized_R'] - 2.5) < 1e-9  # same 2.5R total as the LONG case, mirrored
