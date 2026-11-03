"""Reproduces + fixes the 7 bugs found during ~17h of live testing on Railway (reported
2026-10-30). Each test is written to FAIL against the pre-fix code first, per the user's
instruction, then the corresponding fix makes it pass. None of this touches features.py,
model.py's math, train.py, thresholds, signal ranking, or SL/TP/48h math - only bot.py/trades.py
bookkeeping around what the bot already decided to send."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import bot
import config
import trades


def _ohlc_series(n, start, close=100.0):
    """n hourly bars ending in a last row whose 'time' is `start` (the most recently closed
    candle). Flat price unless the caller overwrites rows afterwards."""
    times = [start - timedelta(hours=(n - 1 - i)) for i in range(n)]
    return pd.DataFrame({'time': times, 'open': close, 'high': close, 'low': close, 'close': close})


def _patch_universe_and_model(monkeypatch, symbols):
    """Fixes the universe to exactly `symbols` and forces every one of them to be a strong LONG
    candidate every cycle, isolating bot.py's own bookkeeping (dedup/slots/entry timing) from the
    real model/feature pipeline, which this audit must not touch or depend on being 'live'."""
    rows = [{'symbol': s, 'base': s.replace('USDT', ''), 'tick': 0.0001, 'qv': 1e9, 'futures': s}
            for s in symbols]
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


# ---------------- BUG 2: duplicate signals on the same symbol ----------------

def test_no_new_signal_while_symbol_already_has_an_open_layer_a_signal(monkeypatch):
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)

    def make_data(t):
        return {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t)}

    # cycle 1 (candle opened 00:00, closes 01:00): sends the first signal
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: make_data(t0))
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    bot.run_cycle()
    assert len(bot.STATE['open']) == 1
    first_id = bot.STATE['open'][0]['id']

    # cycle 2, one hour later (candle opened 01:00, closes 02:00): the first signal is still
    # pending (user never answered it) and price never moved (flat series), so layer A has NOT
    # closed it either.
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: make_data(t0 + timedelta(hours=1)))
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=2, minutes=1))
    bot.run_cycle()

    ids = [s['id'] for s in bot.STATE['open']]
    assert ids.count(first_id) == 1, 'the original signal must still be the only one'
    assert len(bot.STATE['open']) == 1, f'ERAUSDT got a duplicate signal while one was already open: {ids}'


@pytest.mark.parametrize('user_status', ['pending', 'taken', 'skipped', 'expired'])
def test_no_new_signal_regardless_of_user_decision_status(monkeypatch, user_status):
    """The dedup rule is purely a layer-A (price-tracking) rule: it must block a new signal for a
    symbol with ANY open layer-A signal, no matter what the user did with the earlier one -
    pending (never answered), taken, skipped, or expired - until layer A itself closes it via
    SL/TP3/48h. Only a genuinely CLOSED signal (remaining<=0) should free up the symbol."""
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)

    def make_data(t):
        return {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t)}

    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: make_data(t0))
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    bot.run_cycle()
    assert len(bot.STATE['open']) == 1
    sig = bot.STATE['open'][0]
    sig['user_status'] = user_status  # simulate whatever the user did (or didn't do)

    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: make_data(t0 + timedelta(hours=1)))
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=2, minutes=1))
    bot.run_cycle()

    assert len(bot.STATE['open']) == 1, \
        f'a second ERAUSDT signal was sent while one was still open with user_status={user_status!r}'
    assert bot.STATE['open'][0]['id'] == sig['id']


def test_new_signals_are_persisted_one_at_a_time_so_a_mid_cycle_crash_cant_lose_one(monkeypatch):
    """If sending the Nth candidate's signal fails (e.g. a transient Telegram error), signals for
    EARLIER candidates in the same cycle must already be safely on disk - otherwise a container
    restart right after loses track of them, and the next cycle's dedup check (which only knows
    about what's actually in STATE['open']) can send a second signal for the same symbol. This is
    the most likely real mechanism behind the ERA/INIT/LINK duplicates reported from production.
    The failed candidate itself must not crash the cycle and must be free to try again later."""
    _patch_universe_and_model(monkeypatch, ['AAAAUSDT', 'BBBBUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
        'AAAAUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
        'BBBBUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    calls = {'n': 0}
    real_send = bot.telegram.send

    def flaky_send(text, reply_markup=None):
        calls['n'] += 1
        if calls['n'] == 2:  # the second candidate's signal message fails outright
            raise RuntimeError('telegram unreachable')
        return real_send(text, reply_markup=reply_markup)
    monkeypatch.setattr(bot.telegram, 'send', flaky_send)

    bot.run_cycle()  # must not crash - a single candidate's send failure is contained

    symbols_open = {s['symbol'] for s in bot.STATE['open']}
    assert symbols_open == {'AAAAUSDT'}, 'only the successfully-sent candidate should be open'

    # the sent candidate's signal must already be on disk, not just sitting in memory.
    reloaded = trades.load()
    assert {s['symbol'] for s in reloaded['open']} == {'AAAAUSDT'}, \
        'the signal sent before the other candidate failed must survive a restart'


# ---------------- BUG 5: late startup cycle must not send stale signals ----------------

def test_run_cycle_does_not_send_new_signals_long_after_candle_close(monkeypatch):
    """A RUN_NOW startup cycle that happens to run >10 minutes after the candle it would be
    scoring already closed must still update tracking, but must not send NEW signals at a stale
    entry price."""
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    candle_open = datetime(2026, 10, 29, 15, 0)  # opens 15:00, closes 16:00
    # fetched now, 37 minutes after the candle closed (mirrors the reported 16:00 candle / 16:37 run)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, candle_open),
        'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, candle_open)})
    monkeypatch.setattr(bot, '_now', lambda: candle_open + timedelta(hours=1, minutes=37))

    bot.run_cycle()

    assert len(bot.STATE['open']) == 0, 'no new signal should be sent for a candle this stale'


def test_stale_cycle_still_updates_tracking_for_existing_open_signals(monkeypatch):
    """A late/stale cycle must not send NEW signals, but must still run layer-A price tracking
    (SL/TP/48h) for signals that are already open."""
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    sig = trades.new_signal('ERAUSDT', 'ERA', 0.01, 'LONG', datetime(2026, 10, 29, 13, 0),
                            100.0, 1.0, 0.5, 'ERAUSDT')
    bot.STATE['open'].append(sig)

    candle_open = datetime(2026, 10, 29, 15, 0)  # opens 15:00, closes 16:00
    df = _ohlc_series(config.MIN_BARS + 5, candle_open)
    df.loc[df.index[-1], ['open', 'high', 'low', 'close']] = [100.0, 100.5, 97.0, 97.5]  # SL hit
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, candle_open), 'ERAUSDT': df})
    monkeypatch.setattr(bot, '_now', lambda: candle_open + timedelta(hours=1, minutes=37))  # stale

    bot.run_cycle()

    assert sig['remaining'] == 0 and sig['exit'] == 'SL', 'tracking must still run on a stale cycle'


# ---------------- BUG 1: layer A must only count a signal once it REALLY closes ----------------

def test_skipped_signal_that_later_hits_tp3_is_counted_at_its_real_plus_2_5R(monkeypatch):
    sig = trades.new_signal('SKIPUSDT', 'SKIP', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=1),
                            100.0, 1.0, 0.5, 'SKIPUSDT')
    bot.STATE['open'].append(sig)
    bot.handle_callback({'id': 'cq1', 'data': f"skip:{sig['id']}",
                         'message': {'message_id': 1, 'chat': {'id': '555'}, 'text': 'x'}})
    assert trades.status(sig) == 'skipped'

    t0 = datetime.fromisoformat(sig['last_checked'])
    rows = [{'time': t0 + timedelta(hours=1), 'open': 100, 'high': 103, 'low': 99.5, 'close': 102},  # TP1
            {'time': t0 + timedelta(hours=2), 'open': 102, 'high': 105, 'low': 101, 'close': 104},   # TP2
            {'time': t0 + timedelta(hours=3), 'open': 104, 'high': 107, 'low': 103, 'close': 106}]   # TP3
    trades.update(sig, pd.DataFrame(rows))

    assert sig['remaining'] == 0
    assert sig['realized_R'] == pytest.approx(2.5)
    assert trades.status(sig) == 'skipped'  # the user's own decision is untouched

    bot.STATE['closed'].append(sig)
    bot.STATE['open'] = []
    txt = trades.stats_text(bot.STATE)
    assert 'صفقات: 1' in txt
    assert '+2.500R' in txt


# ---------------- BUG 3: stale buttons (failed edits never retried; auto-close doesn't edit) ----------------

def cq(sid, action, chat_id='555'):
    return {'id': f'cqid-{action}-{sid}', 'data': f'{action}:{sid}',
            'message': {'message_id': 999, 'chat': {'id': chat_id}, 'text': 'x'}}


def test_failed_edit_on_expiry_is_retried_next_cycle_not_dropped(monkeypatch):
    sig = trades.new_signal('FAILUSDT', 'FAIL', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=3),
                            100.0, 1.0, 0.5, 'FAILUSDT')
    sig['entry_deadline'] = (datetime.utcnow() - timedelta(minutes=1)).isoformat()
    sig['message_id'] = 42
    sig['message_text'] = 'original'
    bot.STATE['open'].append(sig)

    monkeypatch.setattr(bot.telegram, 'edit_message', lambda *a, **k: False)  # simulate a Telegram failure
    bot.expire_pending()

    assert trades.status(sig) == 'expired'
    assert sig['message_text'] == 'original', 'must not claim the edit succeeded when it did not'
    assert sig.get('_pending_edit'), 'a failed edit must be queued for retry, not dropped silently'

    calls = []
    monkeypatch.setattr(bot.telegram, 'edit_message',
                        lambda mid, text, reply_markup=None: calls.append((mid, text, reply_markup)) or True)
    bot._retry_pending_edits()

    assert sig['message_text'] != 'original'
    assert sig.get('_pending_edit') is None
    assert calls and calls[0][0] == 42


def test_taken_signal_hitting_sl_edits_original_message_and_clears_buttons(monkeypatch):
    sig = trades.new_signal('ORIGUSDT', 'ORIG', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=2),
                            100.0, 1.0, 0.5, 'ORIGUSDT')
    sig['user_status'] = 'taken'
    sig['message_id'] = 7
    sig['message_text'] = 'original entry message'
    bot.STATE['open'].append(sig)

    edits = []
    monkeypatch.setattr(bot.telegram, 'edit_message',
                        lambda mid, text, reply_markup=None: edits.append((mid, text, reply_markup)) or True)
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: 1)

    t0 = datetime.fromisoformat(sig['last_checked'])
    df = pd.DataFrame([{'time': t0 + timedelta(hours=1), 'open': 100, 'high': 100.5, 'low': 97.5, 'close': 98}])
    for ev in trades.update(sig, df):
        if trades.status(sig) == 'taken' and ev['kind'] in bot.BOT_EXIT_REASON:
            bot._report_bot_auto_close(sig, ev, bot.BOT_EXIT_REASON[ev['kind']])

    assert any(e[0] == 7 and e[2] is None for e in edits), \
        'the original message must be edited with buttons cleared (reply_markup=None)'
    assert any('SL' in e[1] or 'Stop Loss' in e[1] or 'ضرب' in e[1] for e in edits)


# ---------------- BUG 4: pressing "take" after TP1/SL already happened must say so ----------------

def test_take_after_tp1_already_hit_mentions_it_with_current_price(monkeypatch):
    sig = trades.new_signal('LATEUSDT', 'LATE', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=1),
                            100.0, 1.0, 0.5, 'LATEUSDT')
    sig['hits'] = 1  # TP1 already hit in layer A before the user pressed "take"
    sig['message_text'] = 'original'
    bot.STATE['open'].append(sig)

    monkeypatch.setattr(bot.binance, 'price', lambda symbol: 103.5)
    edits = []
    monkeypatch.setattr(bot.telegram, 'edit_message',
                        lambda mid, text, reply_markup=None: edits.append((mid, text, reply_markup)) or True)

    bot.handle_callback(cq(sig['id'], 'take_CURRENT'))

    assert trades.status(sig) == 'taken'
    text = edits[-1][1]
    assert 'TP1' in text
    assert '103.5' in text


def test_take_after_sl_already_hit_closes_instead_of_dangling_open(monkeypatch):
    sig = trades.new_signal('DEADUSDT', 'DEAD', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=2),
                            100.0, 1.0, 0.5, 'DEADUSDT')
    sig['message_text'] = 'original'
    t0 = datetime.fromisoformat(sig['last_checked'])
    df = pd.DataFrame([{'time': t0 + timedelta(hours=1), 'open': 100, 'high': 100.5, 'low': 97.5, 'close': 98}])
    trades.update(sig, df)  # SL already hit in layer A before the user ever responded
    assert sig['remaining'] == 0
    bot.STATE['open'].append(sig)

    monkeypatch.setattr(bot.binance, 'price', lambda symbol: 97.8)
    edits = []
    monkeypatch.setattr(bot.telegram, 'edit_message',
                        lambda mid, text, reply_markup=None: edits.append((mid, text, reply_markup)) or True)

    bot.handle_callback(cq(sig['id'], 'take_CURRENT'))

    assert trades.status(sig) == 'closed', 'must not be left as "taken" with a dangling close button'
    text = edits[-1][1]
    assert edits[-1][2] is None  # buttons cleared
    assert '97.8' in text
    assert 'SL' in text or 'ضرب' in text


# ---------------- BUG 6: Binance futures minimums (minNotional / stepSize) ----------------

def test_qty_rounds_to_step_size_and_warns_if_tp2_half_is_below_min_notional(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    # risk_usd=2.5, dist=0.1 -> qty=25, notional=25*0.2663=6.66, half=3.33 < min_notional=5
    sig = trades.new_signal('GTCUSDT', 'GTC', 0.001, 'LONG', t0, 0.2663, 0.05, 0.5, 'GTCUSDT',
                            min_notional=5.0, step_size=1.0)
    z = trades.sizing(sig)
    assert z['qty'] == 25.0  # rounded down to a whole step (step_size=1)
    assert z['tp2_too_small'] is True

    text = trades.signal_message(sig)
    assert 'صغيرة' in text and 'TP2' in text


def test_sizing_with_no_exchange_limits_is_unaffected():
    """Backward compatible: a signal with no min_notional/step_size (e.g. spot-only coin, or
    before this fix shipped) sizes exactly as before and never warns."""
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal('XUSDT', 'X', 0.01, 'LONG', t0, 100.0, 1.0, 0.5, 'XUSDT')
    z = trades.sizing(sig)
    assert z['tp2_too_small'] is False
    assert 'صغيرة' not in trades.signal_message(sig)


# ---------------- BUG 7: /stats section labels + no duplicate blocks ----------------

def test_stats_headers_are_labeled_all_time_vs_30_days():
    now = datetime.utcnow().isoformat()
    st = {'open': [], 'closed': [{'realized_R': 1.0, 'last_checked': now, 'user_status': 'taken'}]}
    assert '(من الأول)' in trades.stats_text(st)
    assert '(آخر 30 يوم)' in trades.stats_text(st, 30)


def test_stats_command_shows_one_block_when_30_day_is_identical_to_all_time(monkeypatch):
    bot.STATE['open'] = []
    # model_version matches the current model, so this stays in the current-version section only
    # (no second "old models" section) - isolating the day-window collapsing this test covers.
    bot.STATE['closed'] = [{'realized_R': 1.0, 'last_checked': datetime.utcnow().isoformat(),
                           'user_status': 'taken', 'model_version': bot.MODEL.model_version}]
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_message({'text': '/stats'})

    text = sent[0]
    assert text.count('كل إشارات البوت') == 1, 'identical all-time/30-day blocks must not repeat'


def test_stats_command_shows_both_blocks_when_they_differ(monkeypatch):
    bot.STATE['open'] = []
    old = (datetime.utcnow() - timedelta(days=60)).isoformat()
    recent = datetime.utcnow().isoformat()
    bot.STATE['closed'] = [{'realized_R': 1.0, 'last_checked': old, 'user_status': 'taken',
                           'model_version': bot.MODEL.model_version},
                          {'realized_R': 2.0, 'last_checked': recent, 'user_status': 'taken',
                           'model_version': bot.MODEL.model_version}]
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_message({'text': '/stats'})

    text = sent[0]
    assert text.count('كل إشارات البوت') == 2
    assert '(من الأول)' in text and '(آخر 30 يوم)' in text


# ---------------- /dump diagnostic (added to gather real production evidence) ----------------

def test_dump_includes_data_dir_and_signal_details(monkeypatch):
    bot.STATE['open'] = [trades.new_signal('OPENUSDT', 'OPEN', 0.01, 'LONG',
                                           datetime.utcnow() - timedelta(hours=1), 100.0, 1.0, 0.5, 'OPENUSDT')]
    bot.STATE['closed'] = [{'symbol': 'LINKUSDT', 'side': 'SHORT', 'signal_time': datetime.utcnow().isoformat(),
                            'entry': 11.624, 'sl': 11.875, 'exit': 'SL', 'realized_R': -1.0,
                            'last_checked': datetime.utcnow().isoformat(), 'user_status': 'taken'}]
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_message({'text': '/dump'})

    text = '\n'.join(sent)
    assert 'DATA_DIR=' in text
    assert 'OPENUSDT' in text
    assert 'LINKUSDT' in text and '-1.00' in text
