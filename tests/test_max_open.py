"""AUDIT v3 / Layer 3 follow-up: MAX_OPEN is message-only, never a hard block - the user trades
manually on Binance too (phase-1 sync auto-detects those positions), so rejecting a take would
not actually prevent anything real. Three pieces: (1) a warning line on a newly-sent signal when
real exposure is already at/over MAX_OPEN, (2) a one-time alert when a take (button or
auto-detected) pushes real exposure over MAX_OPEN - the take is always accepted and tracked
regardless, and (3) the send-time slot formula now bounds the BOT's own pending+taken total by
MAX_OPEN, not just the pending pile by MAX_PENDING."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import account_sync
import binance_execution as be
import bot
import config
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model, cq


# ---------------- exact Arabic warning strings (AUDIT v3 follow-up) ----------------
# Checked directly in the SOURCE file (not terminal output, which can visually reorder RTL text
# in ways that have nothing to do with what's actually stored): both strings below must be in
# LOGICAL code-point order, matching exactly what was specified, with no stray bidi control
# characters. Comparing code points (not just substrings) catches a reversed/garbled string that
# happens to still contain the right characters in the wrong order.

EXPECTED_NEW_SIGNAL_WARNING_SUFFIX = '⚠️ عندك {n} صفقات مفتوحة = الحد الأقصى. الدخول هنا يزوّد المخاطرة.'
EXPECTED_TAKE_ALERT = '⚠️ دلوقتي {n} صفقات مفتوحة، أكتر من الحد ({max_open}).'


def test_new_signal_warning_string_is_exact_and_in_logical_order(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN', 2)
    monkeypatch.setattr(config, 'MAX_PENDING', 5)
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    bot.STATE['manual_positions'] = [{'symbol': 'AAAUSDT'}, {'symbol': 'BBBUSDT'}]
    t0 = datetime(2026, 10, 29, 0, 0)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    sent_texts = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent_texts.append(text) or 99)

    bot.run_cycle()

    assert len(sent_texts) == 1
    suffix = EXPECTED_NEW_SIGNAL_WARNING_SUFFIX.format(n=2)
    assert sent_texts[0].endswith(suffix), f'message did not end with the exact expected warning:\n{sent_texts[0]!r}'
    # the exact code points the user specified, not just "contains the right words"
    assert [hex(ord(c)) for c in suffix] == [hex(ord(c)) for c in EXPECTED_NEW_SIGNAL_WARNING_SUFFIX.format(n=2)]
    assert suffix.startswith('⚠️ عندك')


def test_take_alert_string_is_exact_and_in_logical_order(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN', 1)
    make_sig('AAAUSDT', status='taken')  # already 1 == MAX_OPEN
    sig = make_sig('BBBUSDT', status='pending')
    monkeypatch.setattr(bot.binance, 'futures_price', lambda symbol: (_ for _ in ()).throw(RuntimeError('no futures symbol')))
    monkeypatch.setattr(bot.binance, 'price', lambda symbol: 100.0)
    monkeypatch.setattr(bot.telegram, 'edit_message', lambda mid, text, reply_markup=None: True)
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_callback(cq(sig['id'], 'take_CURRENT'))

    assert len(sent) == 1
    expected = EXPECTED_TAKE_ALERT.format(n=2, max_open=config.MAX_OPEN)
    assert sent[0] == expected, f'alert text does not exactly match:\nexpected: {expected!r}\nactual:   {sent[0]!r}'
    assert [hex(ord(c)) for c in sent[0]] == [hex(ord(c)) for c in expected]
    assert sent[0].startswith('⚠️ دلوقتي')


def make_sig(sym, side='LONG', entry=100.0, atr=1.0, status='taken'):
    t0 = trades.utcnow() - timedelta(hours=3)
    sig = trades.new_signal(sym, sym.replace('USDT', ''), 0.01, side, t0, entry, atr, 0.5, sym)
    sig['user_status'] = status
    sig['message_id'] = 1
    sig['message_text'] = 'entry message'
    bot.STATE['open'].append(sig)
    return sig


# ---------------- real_open_count ----------------

def test_real_open_count_sums_taken_signals_and_manual_positions():
    st = {'open': [{'user_status': 'taken'}, {'user_status': 'pending'}, {'user_status': 'taken'}],
          'manual_positions': [{'symbol': 'ETHUSDT'}]}
    assert account_sync.real_open_count(st) == 3  # 2 taken + 1 manual


def test_real_open_count_with_no_manual_positions_key_at_all():
    st = {'open': [{'user_status': 'taken'}]}
    assert account_sync.real_open_count(st) == 1


# ---------------- item 1: warning line on a newly-sent signal ----------------

def test_new_signal_gets_a_warning_line_when_real_open_is_at_max_open(monkeypatch):
    """real_open counts manual positions too, not just bot-taken signals - using manual positions
    here (rather than 2 taken bot signals) keeps the BOT's own pending+taken count at 0, so item
    3's slot formula still allows the send; the warning is about TOTAL real exposure, which item
    3 deliberately does not bound (manual trades are outside the bot's control entirely)."""
    monkeypatch.setattr(config, 'MAX_OPEN', 2)
    monkeypatch.setattr(config, 'MAX_PENDING', 5)
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    bot.STATE['manual_positions'] = [{'symbol': 'AAAUSDT'}, {'symbol': 'BBBUSDT'}]  # 2 manual == MAX_OPEN
    t0 = datetime(2026, 10, 29, 0, 0)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    sent_texts = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent_texts.append(text) or 99)

    bot.run_cycle()

    assert len(sent_texts) == 1
    assert 'عندك 2 صفقات مفتوحة' in sent_texts[0]
    assert 'الحد الأقصى' in sent_texts[0]


def test_new_signal_has_no_warning_line_when_real_open_is_below_max_open(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN', 5)
    monkeypatch.setattr(config, 'MAX_PENDING', 5)
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    make_sig('AAAUSDT', status='taken')  # 1 taken, well under MAX_OPEN=5
    t0 = datetime(2026, 10, 29, 0, 0)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    sent_texts = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent_texts.append(text) or 99)

    bot.run_cycle()

    assert len(sent_texts) == 1
    assert 'الحد الأقصى' not in sent_texts[0]


# ---------------- item 2a: alert on a take via the button ----------------

def test_take_button_alerts_once_when_it_pushes_real_open_over_max_open(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN', 1)
    make_sig('AAAUSDT', status='taken')  # already 1 == MAX_OPEN
    sig = make_sig('BBBUSDT', status='pending')
    monkeypatch.setattr(bot.binance, 'futures_price', lambda symbol: (_ for _ in ()).throw(RuntimeError('no futures symbol')))
    monkeypatch.setattr(bot.binance, 'price', lambda symbol: 100.0)
    edits = []
    monkeypatch.setattr(bot.telegram, 'edit_message', lambda mid, text, reply_markup=None: edits.append(1) or True)
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_callback(cq(sig['id'], 'take_CURRENT'))

    assert trades.status(sig) == 'taken'  # the take is always accepted
    assert len(sent) == 1
    assert 'دلوقتي 2 صفقات مفتوحة' in sent[0]
    assert 'أكتر من الحد' in sent[0]


def test_take_button_does_not_alert_when_staying_within_max_open(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN', 5)
    sig = make_sig('BBBUSDT', status='pending')
    monkeypatch.setattr(bot.binance, 'futures_price', lambda symbol: (_ for _ in ()).throw(RuntimeError('no futures symbol')))
    monkeypatch.setattr(bot.binance, 'price', lambda symbol: 100.0)
    monkeypatch.setattr(bot.telegram, 'edit_message', lambda mid, text, reply_markup=None: True)
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_callback(cq(sig['id'], 'take_CURRENT'))

    assert trades.status(sig) == 'taken'
    assert sent == []


# ---------------- item 2b: alert on an auto-detected take ----------------

def _position(symbol='PEPEUSDT', amt=500.0):
    return {'symbol': symbol, 'position_side': 'LONG' if amt > 0 else 'SHORT', 'position_amt': amt,
            'entry_price': 0.02, 'mark_price': 0.021, 'liquidation_price': 0.015, 'leverage': 10,
            'margin_type': 'isolated', 'unrealized_pnl': 5.0, 'update_time': 1}


def test_auto_detected_take_alerts_once_when_it_pushes_real_open_over_max_open(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', 's')
    monkeypatch.setattr(config, 'MAX_OPEN', 1)
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.0000001, 'LONG', t0, 0.018, 0.0005, 0.5, 'PEPEUSDT', price_scale=1000)
    sig['user_status'] = 'pending'
    sig['message_text'] = 'ORIGINAL'
    sig['message_id'] = 42
    st = {'open': [sig], 'closed': []}
    import binance_account as ba
    # ETHUSDT has no matching signal at all, so sync() leaves it in manual_positions - position_
    # risk() is the single source of truth sync() recomputes manual_positions from every pass, so
    # it must be included in THIS call's response, not merely pre-set on st beforehand.
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position(), {
        'symbol': 'ETHUSDT', 'position_side': 'BOTH', 'position_amt': 1.0, 'entry_price': 100.0,
        'mark_price': 100.0, 'liquidation_price': 50.0, 'leverage': 10, 'margin_type': 'isolated',
        'unrealized_pnl': 0.0, 'update_time': 1}])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)
    sent = []
    monkeypatch.setattr(account_sync.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(account_sync.telegram, 'edit_message', lambda mid, text, reply_markup=None: True)

    account_sync.sync(st)

    assert trades.status(sig) == 'taken'  # the auto-take is always accepted
    assert len(sent) == 1
    assert 'أكتر من الحد' in sent[0]


def test_sync_does_not_alert_when_nothing_was_newly_taken_this_pass(monkeypatch):
    """A reconcile pass that finds no NEW auto-take (e.g. nothing changed on Binance this cycle)
    must not re-alert just because real exposure happens to still be over the cap."""
    monkeypatch.setattr(config, 'BINANCE_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', 's')
    monkeypatch.setattr(config, 'MAX_OPEN', 1)
    st = {'open': [], 'closed': [],
          'manual_positions': [{'symbol': 'ETHUSDT', 'position_side': 'BOTH', 'position_amt': 1.0,
                                'entry_price': 100.0, 'unrealized_pnl': 0.0},
                               {'symbol': 'BTCUSDT', 'position_side': 'BOTH', 'position_amt': 1.0,
                                'entry_price': 100.0, 'unrealized_pnl': 0.0}]}
    import binance_account as ba
    monkeypatch.setattr(ba, 'position_risk', lambda: [])  # nothing on Binance right now
    monkeypatch.setattr(ba, 'position_mode', lambda: False)
    sent = []
    monkeypatch.setattr(account_sync.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    account_sync.sync(st)

    assert sent == []


# ---------------- item 3: the slot formula bounds pending+taken by MAX_OPEN ----------------

def test_slot_formula_never_lets_pending_plus_taken_exceed_max_open_across_cycles(monkeypatch):
    """The multi-cycle sequence that exposed the original gap: cycle 1 sends up to MAX_PENDING
    (2 of the 3 available candidates - CCCUSDT is deliberately left over as a THIRD candidate
    still available in cycle 2, so the slot formula is actually exercised there, not just
    starved of anything to send regardless of its value); the user then takes ONE of those
    pendings (leaving another still outstanding); cycle 2 must not send CCCUSDT either, since
    pending+taken is already at MAX_OPEN - the old formula (bounding only the pending pile by
    MAX_PENDING) would have sent it."""
    monkeypatch.setattr(config, 'MAX_OPEN', 2)
    monkeypatch.setattr(config, 'MAX_PENDING', 2)
    _patch_universe_and_model(monkeypatch, ['AAAUSDT', 'BBBUSDT', 'CCCUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    # expire_pending() checks against the REAL wall clock (trades.utcnow()), not bot._now() - t0
    # is long in the past by the time this test runs, which would otherwise expire the still-
    # pending signal between cycle 1 and cycle 2 before the slot formula ever sees it as pending.
    monkeypatch.setattr(trades, 'utcnow', lambda: t0 + timedelta(hours=1, minutes=1))

    def make_data(t):
        return {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t),
                'AAAUSDT': _ohlc_series(config.MIN_BARS + 5, t),
                'BBBUSDT': _ohlc_series(config.MIN_BARS + 5, t),
                'CCCUSDT': _ohlc_series(config.MIN_BARS + 5, t)}

    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: make_data(t0))
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    bot.run_cycle()  # cycle 1: taken=0, pending=0 -> slots=min(2-0-0,2-0)=2 -> 2 of 3 sent

    pendings = [o for o in bot.STATE['open'] if trades.status(o) == 'pending']
    assert len(pendings) == 2
    pendings[0]['user_status'] = 'taken'  # the user takes one; the other is still outstanding

    # cycle 2, one hour later: taken=1, pending=1 -> new formula: min(2-1-1, 2-1) = min(0,1) = 0
    # (CCCUSDT is still a live candidate, unsent in cycle 1 - this is what the old formula, which
    # only bounded the pending pile by MAX_PENDING, would have sent here)
    monkeypatch.setattr(trades, 'utcnow', lambda: t0 + timedelta(hours=2, minutes=1))
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: make_data(t0 + timedelta(hours=1)))
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=2, minutes=1))
    bot.run_cycle()

    assert 'CCCUSDT' not in {o['symbol'] for o in bot.STATE['open']}
    taken_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'taken')
    pending_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'pending')
    assert taken_open + pending_open <= config.MAX_OPEN, \
        'pending+taken must never exceed MAX_OPEN - this is exactly the gap that was found'
