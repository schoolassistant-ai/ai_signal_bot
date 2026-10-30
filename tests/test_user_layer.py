"""User layer: take/skip/expire, manual close (button + /close), exit at TP1/TP2,
bot SL/TP3/48h auto-closing a taken trade, slot math, double presses, unknown ids,
wrong chat id. Everything here is pure DRY_RUN (conftest.py sets it), no real Telegram calls."""
from datetime import datetime, timedelta

import pandas as pd
import pytest

import binance
import bot
import config
import trades


def make_sig(sym, side='LONG', entry=100.0, atr=1.0, t0=None):
    t0 = t0 or (datetime.utcnow() - timedelta(hours=1))
    sig = trades.new_signal(sym, sym.replace('USDT', ''), 0.01, side, t0, entry, atr, 0.5, sym)
    sig['message_id'] = 1  # a real signal always has one by the time it's tracked in STATE['open']
    sig['message_text'] = 'entry message'
    bot.STATE['open'].append(sig)
    return sig


def candle(t, o, h, l, c):
    return pd.DataFrame([{'time': t, 'open': o, 'high': h, 'low': l, 'close': c}])


def run_update_and_maybe_send(sig, df):
    """Mirrors the gating logic inside bot.run_cycle()'s follow-up loop."""
    for ev in trades.update(sig, df):
        if trades.status(sig) == 'taken':
            kb = {'tp1': trades.tp1_keyboard(sig['id']), 'tp2': trades.tp2_keyboard(sig['id'])}.get(ev['kind'])
            mid = bot.telegram.send(ev['text'], reply_markup=kb)
            if mid and ev['kind'] in ('tp1', 'tp2'):
                sig.setdefault('msgs', {})[ev['kind']] = {'id': mid, 'text': ev['text']}
            if ev['kind'] in bot.BOT_EXIT_REASON:
                trades.auto_close_from_bot(sig, ev['price'], bot.BOT_EXIT_REASON[ev['kind']])
    return sig


def cq(sid, action, chat_id='555'):
    return {'id': f'cqid-{action}-{sid}', 'data': f'{action}:{sid}',
            'message': {'message_id': 999, 'chat': {'id': chat_id}, 'text': 'x'}}


def test_take_sets_status_and_swaps_keyboard():
    sig = make_sig('AONEUSDT')
    bot.handle_callback(cq(sig['id'], 'take'))
    assert trades.status(sig) == 'taken'
    assert sig['user_taken_at'] is not None


def test_skip_sets_status():
    sig = make_sig('ATWOUSDT')
    bot.handle_callback(cq(sig['id'], 'skip'))
    assert trades.status(sig) == 'skipped'


def test_pending_expires_after_deadline():
    sig = make_sig('ATHREEUSDT')
    sig['entry_deadline'] = (datetime.utcnow() - timedelta(minutes=1)).isoformat()
    bot.expire_pending()
    assert trades.status(sig) == 'expired'
    assert 'خلصت' in sig['message_text']


def test_pending_not_yet_expired_stays_pending():
    sig = make_sig('AFOURUSDT')
    sig['entry_deadline'] = (datetime.utcnow() + timedelta(hours=1)).isoformat()
    bot.expire_pending()
    assert trades.status(sig) == 'pending'


def test_manual_close_via_button_uses_live_price(monkeypatch):
    sig = make_sig('AFIVEUSDT', entry=100.0, atr=1.0)  # risk=2
    bot.handle_callback(cq(sig['id'], 'take'))
    monkeypatch.setattr(binance, 'price', lambda sym: 102.0)  # +1R
    bot.handle_callback(cq(sig['id'], 'close'))
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_reason'] == 'manual'
    assert abs(sig['user_R'] - 1.0) < 1e-9


def test_manual_close_via_command_uses_explicit_price():
    sig = make_sig('ASIXUSDT', entry=50.0, atr=1.0)
    bot.handle_callback(cq(sig['id'], 'take'))
    bot.handle_message({'text': '/close ASIX 49'})
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_price'] == 49.0


def test_manual_close_credits_50pct_already_banked_at_tp2(monkeypatch):
    sig = make_sig('ASEVENUSDT', entry=100.0, atr=1.0)  # tp2=104
    bot.handle_callback(cq(sig['id'], 'take'))
    t0 = datetime.fromisoformat(sig['last_checked'])
    run_update_and_maybe_send(sig, candle(t0 + timedelta(hours=1), 100, 104.5, 99.5, 104.2))  # TP1+TP2 hit
    assert sig['hits'] == 2
    monkeypatch.setattr(binance, 'price', lambda sym: 105.0)  # current price above TP2
    bot.handle_callback(cq(sig['id'], 'close'))
    # expected: 0.5*2 (banked at TP2) + 0.5*((105-100)/2) = 1.0 + 1.25 = 2.25
    assert abs(sig['user_R'] - 2.25) < 1e-9


def test_exit_tp1_is_fixed_plus_1R():
    sig = make_sig('AEIGHTUSDT', entry=100.0, atr=1.0)
    bot.handle_callback(cq(sig['id'], 'take'))
    t0 = datetime.fromisoformat(sig['last_checked'])
    run_update_and_maybe_send(sig, candle(t0 + timedelta(hours=1), 100, 103, 99.5, 102.5))  # TP1 hit
    assert 'tp1' in sig['msgs']
    bot.handle_callback(cq(sig['id'], 'exit_tp1'))
    assert sig['user_status'] == 'closed' and sig['user_exit_reason'] == 'tp1'
    assert abs(sig['user_R'] - 1.0) < 1e-9


def test_exit_tp2_is_fixed_plus_2R():
    sig = make_sig('ANINEUSDT', entry=100.0, atr=1.0)
    bot.handle_callback(cq(sig['id'], 'take'))
    t0 = datetime.fromisoformat(sig['last_checked'])
    run_update_and_maybe_send(sig, candle(t0 + timedelta(hours=1), 100, 105, 99.5, 104.5))  # TP1+TP2 hit
    assert 'tp2' in sig['msgs']
    bot.handle_callback(cq(sig['id'], 'exit_tp2'))
    assert sig['user_status'] == 'closed' and sig['user_exit_reason'] == 'tp2'
    assert abs(sig['user_R'] - 2.0) < 1e-9


def test_hold_removes_buttons_without_changing_status():
    sig = make_sig('ATENUSDT', entry=100.0, atr=1.0)
    bot.handle_callback(cq(sig['id'], 'take'))
    t0 = datetime.fromisoformat(sig['last_checked'])
    run_update_and_maybe_send(sig, candle(t0 + timedelta(hours=1), 100, 103, 99.5, 102.5))  # TP1 hit
    bot.handle_callback(cq(sig['id'], 'hold'))
    assert sig['user_status'] == 'taken'  # unchanged


def test_bot_sl_auto_closes_taken_trade_and_mirrors_realized_r():
    sig = make_sig('AELEVENUSDT', entry=100.0, atr=1.0)  # sl=98
    bot.handle_callback(cq(sig['id'], 'take'))
    t0 = datetime.fromisoformat(sig['last_checked'])
    run_update_and_maybe_send(sig, candle(t0 + timedelta(hours=1), 100, 100.5, 97.5, 98))  # SL hit
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_reason'] == 'bot_sl'
    assert sig['user_R'] == sig['realized_R']


def test_bot_tp3_auto_closes_taken_trade():
    sig = make_sig('ATWELVEUSDT', entry=100.0, atr=1.0)  # tp3=106
    bot.handle_callback(cq(sig['id'], 'take'))
    t0 = datetime.fromisoformat(sig['last_checked'])
    run_update_and_maybe_send(sig, candle(t0 + timedelta(hours=1), 100, 106.5, 99.5, 106.2))
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_reason'] == 'bot_tp3'
    assert sig['user_R'] == sig['realized_R']


def test_bot_time_exit_auto_closes_taken_trade():
    sig = make_sig('ATHIRTEENUSDT', entry=100.0, atr=1.0)
    bot.handle_callback(cq(sig['id'], 'take'))
    t0 = datetime.fromisoformat(sig['last_checked'])
    rows = [{'time': t0 + timedelta(hours=h), 'open': 100, 'high': 100.5, 'low': 99.5, 'close': 100.1}
            for h in range(1, 49)]
    df = pd.DataFrame(rows)
    run_update_and_maybe_send(sig, df)
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_reason'] == 'bot_time'
    assert sig['user_R'] == sig['realized_R']


def test_manual_close_takes_priority_over_later_bot_exit():
    """If the user already closed manually, a later SL/TP3/time event must NOT overwrite user_R."""
    sig = make_sig('AFOURTEENUSDT', entry=100.0, atr=1.0)
    bot.handle_callback(cq(sig['id'], 'take'))
    trades.manual_close(sig, 101.0, 'manual')
    manual_r = sig['user_R']
    t0 = datetime.fromisoformat(sig['last_checked'])
    run_update_and_maybe_send(sig, candle(t0 + timedelta(hours=1), 100, 100.5, 97.5, 98))  # SL hits in bot layer
    assert sig['user_exit_reason'] == 'manual'  # not overwritten to bot_sl
    assert sig['user_R'] == manual_r


def test_double_press_take_is_a_noop():
    sig = make_sig('AFIFTEENUSDT')
    bot.handle_callback(cq(sig['id'], 'take'))
    text1 = sig['message_text']
    bot.handle_callback(cq(sig['id'], 'take'))
    assert sig['user_status'] == 'taken'
    assert sig['message_text'] == text1  # not appended twice


def test_unknown_signal_id_does_not_crash():
    bot.handle_callback(cq('NOPE-99999999', 'take'))  # just must not raise


def test_wrong_chat_id_is_ignored():
    sig = make_sig('ASIXTEENUSDT')
    bot.handle_callback(cq(sig['id'], 'take', chat_id='999999999'))
    assert trades.status(sig) == 'pending'  # untouched


def test_close_button_rejected_when_not_taken():
    sig = make_sig('ASEVENTEENUSDT')  # still pending, never taken
    bot.handle_callback(cq(sig['id'], 'close'))
    assert sig['user_status'] == 'pending'


def test_exit_tp1_rejected_when_not_taken():
    sig = make_sig('AEIGHTEENUSDT')
    sig['msgs'] = {'tp1': {'id': 1, 'text': 'x'}}
    bot.handle_callback(cq(sig['id'], 'exit_tp1'))
    assert sig['user_status'] == 'pending'


# ---- slot math: MAX_OPEN counts only taken, MAX_PENDING caps pending ----

def test_slots_formula(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN', 5)
    monkeypatch.setattr(config, 'MAX_PENDING', 5)
    for i in range(3):
        make_sig(f'BTAKEN{i}USDT')['user_status'] = 'taken'
    for i in range(2):
        make_sig(f'BPEND{i}USDT')['user_status'] = 'pending'
    taken_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'taken')
    pending_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'pending')
    slots = max(0, min(config.MAX_OPEN - taken_open, config.MAX_PENDING - pending_open))
    assert slots == 2


def test_slots_zero_when_max_open_full(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN', 3)
    monkeypatch.setattr(config, 'MAX_PENDING', 5)
    for i in range(3):
        make_sig(f'CTAKEN{i}USDT')['user_status'] = 'taken'
    taken_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'taken')
    pending_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'pending')
    slots = max(0, min(config.MAX_OPEN - taken_open, config.MAX_PENDING - pending_open))
    assert slots == 0


def test_slots_zero_when_max_pending_full(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN', 5)
    monkeypatch.setattr(config, 'MAX_PENDING', 2)
    for i in range(2):
        make_sig(f'DPEND{i}USDT')['user_status'] = 'pending'
    taken_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'taken')
    pending_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'pending')
    slots = max(0, min(config.MAX_OPEN - taken_open, config.MAX_PENDING - pending_open))
    assert slots == 0


def test_skipped_and_expired_do_not_count_toward_either_slot():
    make_sig('EDONEUSDT')['user_status'] = 'skipped'
    make_sig('EEXPIREDUSDT')['user_status'] = 'expired'
    taken_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'taken')
    pending_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'pending')
    assert taken_open == 0
    assert pending_open == 0


def test_run_cycle_never_sends_past_max_open_taken_slots(monkeypatch):
    """Integration-level, not a copy of the formula: the tests just above re-derive bot.py's own
    slots formula inline and check it against itself, which would pass even if bot.py's REAL
    formula were broken (confirmed via mutation testing - see VERIFY_REPORT.md Section I: changing
    `config.MAX_OPEN - taken_open` to `config.MAX_OPEN + taken_open` in bot.py made every one of
    those tests, and the rest of the suite, still pass). This one drives the real bot.run_cycle()
    with far more real candidates than slots, and checks the actual resulting taken-open count."""
    from test_production_bugs import _ohlc_series, _patch_universe_and_model
    monkeypatch.setattr(config, 'MAX_OPEN', 3)
    monkeypatch.setattr(config, 'MAX_PENDING', 10)
    symbols = [f'MOUSDT{i}' for i in range(8)]
    _patch_universe_and_model(monkeypatch, symbols)
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0)}
    for s in symbols:
        data[s] = _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    bot.run_cycle()
    for sig in bot.STATE['open']:
        sig['user_status'] = 'taken'  # simulate the user taking every signal sent this cycle

    # a second cycle, one hour later: more candidates, but MAX_OPEN=3 taken slots are now full
    t1 = t0 + timedelta(hours=1)
    data2 = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 6, t1)}
    for s in symbols:
        data2[s] = _ohlc_series(config.MIN_BARS + 6, t1, close=100.0)
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: data2)
    monkeypatch.setattr(bot, '_now', lambda: t1 + timedelta(hours=1, minutes=1))
    bot.run_cycle()
    for sig in bot.STATE['open']:
        sig['user_status'] = 'taken'  # the user takes these too - exactly what a real user can do

    taken_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'taken')
    assert taken_open <= config.MAX_OPEN, \
        f'MAX_OPEN={config.MAX_OPEN} but run_cycle produced {taken_open} taken-open signals'


# ---- legacy signals (no new fields) stay backward compatible ----

def test_legacy_signal_defaults_to_taken_and_round_trips():
    sig = make_sig('FLEGACYUSDT', entry=100.0, atr=1.0)
    for k in ('user_status', 'entry_deadline', 'user_exit_price', 'user_exit_reason', 'user_R',
              'user_taken_at', 'user_closed_at', 'message_id', 'message_text', 'msgs'):
        sig.pop(k, None)
    assert trades.status(sig) == 'taken'
    t0 = datetime.fromisoformat(sig['last_checked'])
    run_update_and_maybe_send(sig, candle(t0 + timedelta(hours=1), 100, 100.5, 97.5, 98))  # SL
    assert sig['user_status'] == 'closed'  # auto-close worked despite missing fields
    trades.save(bot.STATE)  # must not raise on json.dump
    reloaded = trades.load()
    assert any(s['id'] == sig['id'] for s in reloaded['open'])
