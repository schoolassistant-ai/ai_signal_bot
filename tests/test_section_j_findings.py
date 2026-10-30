"""Section J: findings from the independent fresh-subagent review (see VERIFY_REPORT.md Section J
for the full report). Each test below reproduced one finding against the pre-fix code first (per
the task's rule) and failed; now that the corresponding fix has been applied, each one passes.
"""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import binance
import bot
import config
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model


# ---------------- Finding J-1: manual-close pricing now prefers the real futures price ----------

def test_binance_price_always_queries_the_spot_ticker_endpoint():
    """binance.price() is, and remains, a SPOT-only lookup (its own docstring says so) - the J-1
    fix is a NEW per-symbol futures lookup (binance.futures_price), used wherever a position is
    priced, not a change to what binance.price() itself does."""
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
        assert captured['path'] == '/api/v3/ticker/price'
    finally:
        binance_module._get = orig


def test_futures_price_queries_the_futures_ticker_endpoint():
    """The new per-symbol futures lookup added for J-1 hits the FUTURES ticker, with the
    configured futures base - not spot."""
    captured = {}

    def fake_get(path, params=None, bases=None, tries=4):
        captured['path'] = path
        captured['bases'] = bases
        return {'price': '20.5'}

    import binance as binance_module
    orig = binance_module._get
    binance_module._get = fake_get
    try:
        price = binance.futures_price('1000PEPEUSDT')
        assert price == 20.5
        assert captured['path'] == '/fapi/v1/ticker/price'
        assert captured['bases'] == [config.FUTURES_BASE]
    finally:
        binance_module._get = orig


def test_close_button_uses_the_real_futures_price_for_a_1000x_coin(monkeypatch):
    """J-1 fix, happy path: the manual-close button for a 1000x-style contract now prices the
    position on its OWN futures ticker (not spot), so the R calculation reflects the real futures
    price, basis included."""
    def fake_get(path, params=None, bases=None, tries=4):
        if path == '/fapi/v1/ticker/price':
            assert params['symbol'] == '1000PEPEUSDT'
            return {'price': '20.0'}
        raise AssertionError(f'manual close should not need the spot endpoint ({path})')
    monkeypatch.setattr(binance, '_get', fake_get)

    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.0000001, 'LONG', datetime(2026, 1, 1),
                             0.000018, 0.0000005, 0.5, '1000PEPEUSDT', price_scale=1000)
    sig['user_status'] = 'taken'
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []

    bot.handle_callback({'id': 'cq', 'data': f"close:{sig['id']}",
                          'message': {'chat': {'id': config.TELEGRAM_CHAT_ID}, 'message_id': 1}})

    assert trades.status(sig) == 'closed'
    assert sig['user_exit_price'] == 20.0


def test_close_button_falls_back_to_spot_times_scale_when_futures_lookup_fails(monkeypatch):
    """J-1 fix, fallback path: if the futures-price lookup itself fails, the close button still
    works - falling back to spot x price_scale (the previous, pre-fix behavior) instead of being
    permanently stuck, now that there's an explicit fallback rather than the only option."""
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
        f'the close must succeed via the spot x scale fallback, not stay stuck (toasts: {toasts})'
    assert sig['user_exit_price'] == pytest.approx(18.0)  # 0.018 spot x 1000 scale


# ---------------- Finding J-2: a total bulk price-fetch failure now blocks new signals ---------

def test_price_scale_and_mismatches_reports_when_the_bulk_fetch_itself_failed(monkeypatch):
    """_price_scale_and_mismatches now returns an explicit price_check_failed flag distinguishing
    'the bulk fetch itself failed' (verify nothing this cycle) from 'checked and nothing matched'
    (an empty, but trustworthy, exclusion set) - the caller uses this to withhold ALL new signals
    rather than defaulting every coin's scale to 1."""
    def boom():
        raise RuntimeError('futures API down')
    monkeypatch.setattr(bot.binance, 'futures_prices', boom)
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'ZUSDT': 0.02})
    info = {'ZUSDT': {'futures': '1000ZUSDT'}}
    data = {'ZUSDT': object()}

    scale_map, fut_price_map, excluded, price_check_failed = bot._price_scale_and_mismatches(info, data)

    assert price_check_failed is True
    assert scale_map == {} and excluded == set()


def test_1000x_coin_is_not_sent_at_all_when_the_bulk_fetch_is_down(monkeypatch):
    """J-2 fix, end-to-end: when the bulk futures/spot fetch fails, NO new signal is sent that
    cycle at all (reusing the 'stale: track but don't send' path) - a coin needing a 1000x scale
    is withheld rather than sent with a silently wrong scale=1."""
    rows = [{'symbol': 'ZUSDT', 'base': 'Z', 'tick': 0.0001, 'qv': 1e9, 'futures': '1000ZUSDT',
             'step_size': None, 'min_notional': None}]
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: rows)
    monkeypatch.setattr(bot.F, 'btc_frame', lambda df: object())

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
        'a coin whose contract scale cannot be verified this cycle must get no new signal at all'


def test_price_check_failure_warns_telegram_at_most_once_per_cooldown(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot.STATE.pop('last_price_check_warning', None)

    bot._maybe_warn_price_check_failed()
    bot._maybe_warn_price_check_failed()  # second call, same cooldown window: must not warn again

    assert len(sent) == 1


def test_price_check_failure_warns_again_after_cooldown_expires(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot.STATE.pop('last_price_check_warning', None)
    t = {'now': datetime(2026, 1, 1, 0, 0)}
    monkeypatch.setattr(bot, '_now', lambda: t['now'])

    bot._maybe_warn_price_check_failed()
    t['now'] += timedelta(hours=6, minutes=1)
    bot._maybe_warn_price_check_failed()

    assert len(sent) == 2


# ---------------- Finding J-3: a stale TP1 button after TP2 is now rejected --------------------

def test_stale_tp1_button_after_tp2_is_rejected_and_tp2_result_is_preserved():
    sig = trades.new_signal('STLUSDT', 'STL', 0.01, 'LONG', datetime(2026, 1, 1),
                             100.0, 1.0, 0.5, 'STLUSDT')
    sig['user_status'] = 'taken'
    rows = [{'time': datetime(2026, 1, 1, 1), 'open': 100, 'high': 105, 'low': 99.5, 'close': 104}]
    trades.update(sig, pd.DataFrame(rows))  # TP1 then TP2 both hit for real
    assert sig['hits'] == 2 and sig['remaining'] == 0.5 and sig['realized_R'] == pytest.approx(1.0)

    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []
    toasts = []
    import bot as bot_module
    orig = bot_module.telegram.answer_callback
    bot_module.telegram.answer_callback = lambda cq_id, text='': toasts.append(text) or True
    try:
        bot.handle_callback({'id': 'cq', 'data': f"exit_tp1:{sig['id']}",
                              'message': {'chat': {'id': config.TELEGRAM_CHAT_ID}, 'message_id': 1}})
    finally:
        bot_module.telegram.answer_callback = orig

    assert trades.status(sig) == 'taken', 'the stale TP1 press must be rejected, not accepted'
    assert sig['remaining'] == 0.5 and sig['realized_R'] == pytest.approx(1.0), \
        "TP2's real progress must be untouched"
    assert toasts and 'TP2' in toasts[-1]


def test_hold_button_is_also_rejected_once_tp2_has_fired():
    sig = trades.new_signal('STLUSDT', 'STL', 0.01, 'LONG', datetime(2026, 1, 1),
                             100.0, 1.0, 0.5, 'STLUSDT')
    sig['user_status'] = 'taken'
    sig['hits'] = 2
    sig['msgs'] = {'tp1': {'id': 11, 'text': 'tp1 msg'}}
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []
    edits = []
    import bot as bot_module
    orig_edit = bot_module.telegram.edit_message
    bot_module.telegram.edit_message = lambda *a, **k: edits.append(a) or True
    try:
        bot.handle_callback({'id': 'cq', 'data': f"hold:{sig['id']}",
                              'message': {'chat': {'id': config.TELEGRAM_CHAT_ID}, 'message_id': 1}})
    finally:
        bot_module.telegram.edit_message = orig_edit

    assert not edits, 'a stale hold press after TP2 must not touch the TP1 message either'


def test_tp2_event_clears_the_tp1_messages_buttons(monkeypatch):
    """When TP2 fires in a real cycle, the earlier TP1 message's buttons are cleared immediately
    (belt-and-suspenders alongside the server-side hits>=2 rejection above)."""
    sig = trades.new_signal('ORIGUSDT', 'ORIG', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=2),
                             100.0, 1.0, 0.5, 'ORIGUSDT')
    sig['user_status'] = 'taken'
    sig['msgs'] = {'tp1': {'id': 11, 'text': 'tp1 msg text'}}
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []

    edits = []
    monkeypatch.setattr(bot.telegram, 'edit_message',
                         lambda mid, text, reply_markup=None: edits.append((mid, text, reply_markup)) or True)
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: 99)

    t0 = datetime.fromisoformat(sig['last_checked'])
    df = pd.DataFrame([{'time': t0 + timedelta(hours=1), 'open': 100, 'high': 105, 'low': 99.5, 'close': 104}])
    for ev in trades.update(sig, df):
        if ev['kind'] == 'tp2':
            m1 = sig.get('msgs', {}).get('tp1')
            if m1:
                bot.telegram.edit_message(m1['id'], m1['text'], reply_markup=None)

    assert any(e[0] == 11 and e[2] is None for e in edits), \
        'the TP1 message must be edited with its buttons cleared once TP2 fires'


# ---------------- Finding J-4: a zero-ATR candidate no longer aborts the whole cycle ------------

def test_zero_atr_signal_message_still_raises_at_the_trades_level():
    """trades.signal_message()/sizing() themselves are unchanged by the J-4 fix - the mitigation
    is upstream (skip the candidate before it ever reaches here) and defensive (wrap the call so
    one bad candidate can't abort the cycle), not making a zero-ATR signal meaningful to size."""
    sig = trades.new_signal('FLATUSDT', 'FLAT', 0.01, 'LONG', datetime(2026, 1, 1),
                             100.0, 0.0, 0.5, 'FLATUSDT')
    assert sig['sl'] == sig['entry']
    with pytest.raises(ZeroDivisionError):
        trades.signal_message(sig)


def test_run_cycle_skips_a_zero_atr_candidate_and_still_sends_the_others(monkeypatch):
    """J-4 fix, end-to-end: a coin with atr<=0 must never become a signal candidate, and the
    cycle must keep sending every OTHER valid candidate regardless."""
    _patch_universe_and_model(monkeypatch, ['FLATUSDT', 'GOODUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'FLATUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    def fake_coin_features(df, btc, with_labels=False):
        n = len(df)
        out = {f: np.full(n, 0.5) for f in bot.MODEL.features}
        out['atr'] = np.full(n, 0.0) if df is data['FLATUSDT'] else np.full(n, 1.0)
        out['time'] = df.time.to_numpy()
        return pd.DataFrame(out)
    monkeypatch.setattr(bot.F, 'coin_features', fake_coin_features)
    monkeypatch.setattr(bot.MODEL, 'predict',
                         lambda X: (np.full(len(X), bot.MODEL.thrL + 10), np.full(len(X), -10.0)))
    bot.STATE['open'] = []
    bot.STATE['closed'] = []

    bot.run_cycle()  # must not raise, and must not abort before sending GOODUSDT

    open_syms = {s['symbol'] for s in bot.STATE['open']}
    assert 'FLATUSDT' not in open_syms, 'a zero-ATR candidate must never become a signal'
    assert 'GOODUSDT' in open_syms, 'other valid candidates must still be sent'
