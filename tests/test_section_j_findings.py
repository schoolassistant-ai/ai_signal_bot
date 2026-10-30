"""Section J: findings from the independent fresh-subagent review (see VERIFY_REPORT.md Section J
for the full report and verification notes). Each test below reproduces one finding against the
REAL, unmodified code - none of these have been fixed yet; they are failing-test reproductions,
per the task's own rule, waiting on approval before any fix is applied.
"""
from datetime import datetime, timedelta

import pytest

import binance
import bot
import config
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model


# ---------------- Finding J-1: binance.price() always hits the SPOT endpoint ----------------

def test_binance_price_always_queries_the_spot_ticker_endpoint():
    """binance.price() is called by bot.py with sig['futures'] (bot.py:472,508,628) whenever a
    futures symbol exists, but the function itself only ever queries /api/v3/ticker/price - the
    SPOT ticker. Its own docstring says "Current spot price". For a 1000x-style contract (futures
    symbol != spot symbol, e.g. 1000PEPEUSDT vs PEPEUSDT), that is a nonexistent spot symbol."""
    captured = {}

    def fake_get(path, params=None, bases=None, tries=4):
        captured['path'] = path
        captured['symbol'] = (params or {}).get('symbol')
        if captured['symbol'] == '1000PEPEUSDT':
            raise RuntimeError('Binance request failed: Invalid symbol')
        return {'price': '0.018'}

    import binance as binance_module
    orig = binance_module._get
    binance_module._get = fake_get
    try:
        with pytest.raises(RuntimeError):
            binance.price('1000PEPEUSDT')
        assert captured['path'] == '/api/v3/ticker/price', \
            'binance.price() must hit the spot endpoint even when passed a futures-only symbol - ' \
            'confirms there is no futures-price-by-symbol function to call instead'
    finally:
        binance_module._get = orig


def test_close_button_fails_for_a_1000x_coin_because_of_the_wrong_price_endpoint(monkeypatch):
    """End-to-end reproduction of Finding J-1: the manual-close button becomes permanently
    unusable (without the user knowing to type /close SYM <price>) for any 1000x/1,000,000x-style
    contract, because binance.price(sig['futures']) queries spot with an invalid symbol."""
    def fake_get(path, params=None, bases=None, tries=4):
        if (params or {}).get('symbol') == '1000PEPEUSDT':
            raise RuntimeError('Invalid symbol')
        return {'price': '0.018'}
    monkeypatch.setattr(binance, '_get', fake_get)
    toasts = []
    monkeypatch.setattr(bot.telegram, 'answer_callback', lambda cq_id, text='': toasts.append(text) or True)

    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.0000001, 'LONG', datetime(2026, 1, 1),
                             0.000018, 0.0000005, 0.5, '1000PEPEUSDT', price_scale=1000)
    sig['user_status'] = 'taken'
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []

    bot.handle_callback({'id': 'cq', 'data': f"close:{sig['id']}",
                          'message': {'chat': {'id': config.TELEGRAM_CHAT_ID}, 'message_id': 1}})

    assert trades.status(sig) == 'closed', \
        "FINDING J-1 reproduced: the manual close must succeed, but binance.price() queries the " \
        "spot endpoint with the futures symbol '1000PEPEUSDT' (which doesn't exist on spot), so " \
        f"the price fetch fails and the position is stuck at status={trades.status(sig)!r} " \
        f"(toasts sent: {toasts})"


# ---------------- Finding J-2: a total bulk price-fetch failure silently defaults EVERY ----------
# ---------------- coin's scale to 1, instead of excluding unverifiable ones -----------------------

def test_total_bulk_price_fetch_failure_does_not_exclude_any_coin(monkeypatch):
    """_price_scale_and_mismatches (bot.py) returns ({}, {}, set()) on ANY exception from the bulk
    futures/spot price calls - an EMPTY exclusion set, not "exclude everything we can't verify."
    Every coin then falls back to price_scale=1 downstream (bot.py:343: price_scale.get(sym, 1)),
    even one whose real contract multiplier is 1000x/1,000,000x - displaying the spot per-token
    price as the futures per-contract price, off by that exact factor, with no warning."""
    def boom():
        raise RuntimeError('futures API down')
    monkeypatch.setattr(bot.binance, 'futures_prices', boom)
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'ZUSDT': 0.02})
    info = {'ZUSDT': {'futures': '1000ZUSDT'}}  # a coin that NEEDS a 1000x scale
    data = {'ZUSDT': object()}

    scale_map, fut_price_map, excluded = bot._price_scale_and_mismatches(info, data)

    assert 'ZUSDT' in excluded, \
        "FINDING J-2: when the bulk price fetch fails entirely, a coin whose contract scale " \
        "cannot be verified this cycle should be excluded (as if it had failed the mismatch " \
        "check), not silently handed a default scale of 1 downstream"


def test_1000x_coin_gets_a_wrongly_scaled_signal_when_the_bulk_fetch_is_down(monkeypatch):
    """Same finding, end-to-end through run_cycle(): a coin that needs scale=1000 still gets a
    signal sent - displayed at spot scale (1x), not the real 1000x futures-contract scale."""
    rows = [{'symbol': 'ZUSDT', 'base': 'Z', 'tick': 0.0001, 'qv': 1e9, 'futures': '1000ZUSDT',
             'step_size': None, 'min_notional': None}]
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: rows)
    monkeypatch.setattr(bot.F, 'btc_frame', lambda df: object())

    import numpy as np
    import pandas as pd

    def fake_coin_features(df, btc, with_labels=False):
        n = len(df)
        data = {f: np.full(n, 0.5) for f in bot.MODEL.features}
        data['atr'] = np.full(n, 1.0)
        data['time'] = df.time.to_numpy()
        return pd.DataFrame(data)
    monkeypatch.setattr(bot.F, 'coin_features', fake_coin_features)
    monkeypatch.setattr(bot.MODEL, 'predict',
                         lambda X: (np.full(len(X), bot.MODEL.thrL + 10), np.full(len(X), -10.0)))

    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'ZUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=0.02)}
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    monkeypatch.setattr(bot.binance, 'futures_prices', lambda: (_ for _ in ()).throw(RuntimeError('down')))
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'ZUSDT': 0.02})
    bot.STATE['open'] = []
    bot.STATE['closed'] = []

    bot.run_cycle()

    assert len(bot.STATE['open']) == 0, \
        "FINDING J-2 reproduced: a coin whose contract scale can't be verified this cycle (bulk " \
        "price fetch down) should be excluded, like a genuine mismatch would be - instead it is " \
        f"sent with price_scale={bot.STATE['open'][0]['price_scale'] if bot.STATE['open'] else None!r} " \
        "(should be ~1000), so its displayed entry/SL/TP show the raw spot price (~0.02) instead " \
        "of the real futures contract price (~20), off by exactly 1000x"


# ---------------- Finding J-3: a stale TP1 button, pressed after TP2 already fired -------------

def test_stale_tp1_button_after_tp2_overwrites_the_trades_real_result():
    """exit_tp1's handler (bot.py:515) only checks trades.status(sig) != 'taken' - never whether
    TP2 (or more) already happened. If the user presses the old "exited at TP1" button after TP2
    has already banked +1.0R for 50% of the position, manual_close('tp1') unconditionally
    overwrites the result with a hardcoded +1.0R and marks the signal fully 'closed' - discarding
    TP2's real banked R and permanently blocking any further bot-layer alert on the other 50%."""
    sig = trades.new_signal('STLUSDT', 'STL', 0.01, 'LONG', datetime(2026, 1, 1),
                             100.0, 1.0, 0.5, 'STLUSDT')
    sig['user_status'] = 'taken'
    import pandas as pd
    # TP1 then TP2 both hit for real, via the real trades.update()
    rows = [{'time': datetime(2026, 1, 1, 1), 'open': 100, 'high': 105, 'low': 99.5, 'close': 104}]
    trades.update(sig, pd.DataFrame(rows))
    assert sig['hits'] == 2 and sig['remaining'] == 0.5 and sig['realized_R'] == pytest.approx(1.0)

    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []
    bot.handle_callback({'id': 'cq', 'data': f"exit_tp1:{sig['id']}",
                          'message': {'chat': {'id': config.TELEGRAM_CHAT_ID}, 'message_id': 1}})

    assert trades.status(sig) == 'taken', \
        "FINDING J-3 reproduced: pressing the stale TP1 button after TP2 already fired must be " \
        "rejected (the trade already progressed past TP1), but it is accepted - sig['user_status'] " \
        f"is now {sig.get('user_status')!r} with user_R={sig.get('user_R')!r}, discarding TP2's " \
        "real +1.0R-for-50% progress"


# ---------------- Finding J-4: a zero-ATR coin can raise ZeroDivisionError mid-cycle ------------

def test_zero_atr_signal_message_raises_and_is_not_caught_in_the_send_loop():
    """trades.sizing()'s qty = risk_usd / dist_disp divides by zero if atr is exactly 0.0 (a flat/
    pegged series - 0.0, not NaN, so the per-coin NaN-feature guard in bot.py's run_cycle doesn't
    catch it). bot.py's send loop (run_cycle step 3) only wraps the telegram.send() call in a
    try/except - trades.new_signal()/trades.signal_message() run OUTSIDE it, so this exception
    would propagate out of run_cycle entirely, aborting signal-sending for every other candidate
    that hour too, not just the offending coin."""
    sig = trades.new_signal('FLATUSDT', 'FLAT', 0.01, 'LONG', datetime(2026, 1, 1),
                             100.0, 0.0, 0.5, 'FLATUSDT')  # atr=0.0 -> sl == entry
    assert sig['sl'] == sig['entry']

    with pytest.raises(ZeroDivisionError):
        trades.signal_message(sig)
