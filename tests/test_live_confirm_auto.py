"""Phase 3: CONFIRM mode's "✅ نفّذ" button (valid only inside ENTRY_WINDOW and only while the
ENTRY_PRICE_MOVE_SKIP_R check passes) and AUTO mode's automatic execution of every sent signal."""
from datetime import timedelta

import pytest

import account_sync
import binance_live_execution as live_be
import bot
import config
import execution
import trades
from test_production_bugs import cq


@pytest.fixture(autouse=True)
def _live_setup(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_KEY', 'live-key')
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_SECRET', 'live-secret')
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    monkeypatch.setattr(config, 'LEVERAGE', 10.0)
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 5)
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 1_000_000.0)
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', 1_000_000.0)
    monkeypatch.setattr(config, 'ENTRY_PRICE_MOVE_SKIP_R', 0.3)
    monkeypatch.setattr(live_be, 'check_live_key_restrictions', lambda: (True, []))
    execution._LIVE_CTX.blocked['hedge'] = False
    monkeypatch.setattr(live_be, 'ticker_price', lambda symbol: 100.0)
    monkeypatch.setattr(live_be, 'symbol_tradable', lambda symbol: True)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    monkeypatch.setattr(live_be, 'set_margin_type', lambda symbol, margin_type='ISOLATED': None)
    monkeypatch.setattr(live_be, 'set_leverage', lambda symbol, leverage: {'leverage': leverage})
    monkeypatch.setattr(live_be, 'max_leverage_for_notional', lambda symbol, notional: 50)
    monkeypatch.setattr(live_be, 'query_order', lambda symbol, client_id: None)
    monkeypatch.setattr(live_be, 'query_algo_order', lambda client_algo_id: None)
    monkeypatch.setattr(live_be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(live_be, 'new_order', lambda *a, **k: {'orderId': 1, 'avgPrice': '100.0',
                                                                'executedQty': str(k.get('quantity', 1))})
    monkeypatch.setattr(live_be, 'new_algo_order', lambda *a, **k: {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(live_be, 'position_mode', lambda: False)
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(live_be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(live_be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': None,
        'multiplier_up': None, 'multiplier_down': None})


def _capture_telegram(monkeypatch):
    sent, edited, answered = [], [], []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append((text, reply_markup)) or 1)
    monkeypatch.setattr(bot.telegram, 'edit_message',
                        lambda mid, text, reply_markup=None: edited.append((text, reply_markup)))
    monkeypatch.setattr(bot.telegram, 'answer_callback',
                        lambda cid, text=None, show_alert=False: answered.append((text, show_alert)))
    return sent, edited, answered


def _signal(entry_offset_hours=0.5, entry=100.0):
    """A signal whose entry_deadline is entry_offset_hours + ENTRY_WINDOW_HOURS from now (positive
    offset -> still within the window; a large negative offset -> already expired)."""
    t0 = trades.utcnow() - timedelta(hours=1) + timedelta(hours=entry_offset_hours)
    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.01, 'LONG', t0, entry, 2.0, 0.5, 'PEPEUSDT')
    sig['message_text'] = 'ORIGINAL'
    sig['message_id'] = 7
    return sig


# ---------------- the keyboard itself ----------------

def test_confirm_mode_keyboard_has_one_live_execute_button_per_plan():
    bot.STATE['mode'] = 'CONFIRM'
    sig = _signal()
    kb = bot._entry_keyboard_for_mode(sig)
    datas = [b['callback_data'] for row in kb['inline_keyboard'] for b in row]
    for plan in ('TP1', 'TP2', 'TP3', 'CURRENT'):
        assert f"live_execute_{plan}:{sig['id']}" in datas


@pytest.mark.parametrize('mode', ['MANUAL', 'AUTO'])
def test_non_confirm_modes_have_no_live_execute_button(mode):
    bot.STATE['mode'] = mode
    sig = _signal()
    kb = bot._entry_keyboard_for_mode(sig)
    datas = [b['callback_data'] for row in kb['inline_keyboard'] for b in row]
    assert not any(d.startswith('live_execute') for d in datas)


# ---------------- AUTO mode: executes automatically, no button needed ----------------

def test_auto_mode_executes_on_signal_sent_automatically():
    bot.STATE['mode'] = 'AUTO'
    sig = _signal()
    st = {'open': [sig], 'closed': []}
    execution.live_on_signal_sent(st, sig, save_fn=lambda: None)
    assert sig['live_status'] == 'open'
    assert sig['live_qty'] > 0


# ---------------- CONFIRM mode: the "✅ نفّذ" button ----------------

def test_live_execute_button_executes_when_within_window_and_price_ok(monkeypatch):
    bot.STATE['mode'] = 'CONFIRM'
    sig = _signal(entry_offset_hours=0.5, entry=100.0)  # ticker_price mocked to 100.0 - no price move
    bot.STATE['open'] = [sig]
    _, edited, answered = _capture_telegram(monkeypatch)

    bot.handle_callback(cq(sig['id'], 'live_execute_CURRENT'))

    assert sig['live_status'] == 'open'
    assert any('نُفذت' in t for t, _ in edited)
    assert any('تم التنفيذ' in (t or '') for t, _ in answered)


def test_live_execute_button_refuses_after_entry_window_expires(monkeypatch):
    bot.STATE['mode'] = 'CONFIRM'
    sig = _signal(entry_offset_hours=-10.0)  # deadline long past
    bot.STATE['open'] = [sig]
    calls = []
    monkeypatch.setattr(execution, 'live_on_signal_sent', lambda *a, **k: calls.append(1))
    _, edited, answered = _capture_telegram(monkeypatch)

    bot.handle_callback(cq(sig['id'], 'live_execute_CURRENT'))

    assert calls == []  # never even attempted
    assert sig.get('live_status') is None
    assert any('ENTRY_WINDOW' in (t or '') for t, _ in answered)


def test_live_execute_button_surfaces_the_price_move_skip_reason(monkeypatch):
    bot.STATE['mode'] = 'CONFIRM'
    # entry far from the mocked ticker price (100.0) against a LONG -> price moved against entry
    sig = _signal(entry_offset_hours=0.5, entry=200.0)
    bot.STATE['open'] = [sig]
    _, edited, answered = _capture_telegram(monkeypatch)

    bot.handle_callback(cq(sig['id'], 'live_execute_CURRENT'))

    assert sig.get('live_status') == 'skipped_price_move'
    assert any('مش هيتنفذ' in (t or '') for t, _ in answered)


def test_live_execute_button_refuses_outside_confirm_mode(monkeypatch):
    bot.STATE['mode'] = 'AUTO'
    sig = _signal()
    bot.STATE['open'] = [sig]
    calls = []
    monkeypatch.setattr(execution, 'live_on_signal_sent', lambda *a, **k: calls.append(1))
    _capture_telegram(monkeypatch)

    bot.handle_callback(cq(sig['id'], 'live_execute_CURRENT'))

    assert calls == []
    assert sig.get('live_status') is None


def test_live_execute_button_refuses_a_second_click(monkeypatch):
    bot.STATE['mode'] = 'CONFIRM'
    sig = _signal()
    sig['live_status'] = 'open'  # already executed once
    bot.STATE['open'] = [sig]
    calls = []
    monkeypatch.setattr(execution, 'live_on_signal_sent', lambda *a, **k: calls.append(1))
    _, _, answered = _capture_telegram(monkeypatch)

    bot.handle_callback(cq(sig['id'], 'live_execute_CURRENT'))

    assert calls == []
    assert any('بالفعل' in (t or '') for t, _ in answered)


def test_live_execute_button_refuses_when_the_hard_gate_fails(monkeypatch):
    bot.STATE['mode'] = 'CONFIRM'
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)
    sig = _signal()
    bot.STATE['open'] = [sig]
    calls = []
    monkeypatch.setattr(execution, 'live_on_signal_sent', lambda *a, **k: calls.append(1))
    _, _, answered = _capture_telegram(monkeypatch)

    bot.handle_callback(cq(sig['id'], 'live_execute_CURRENT'))

    assert calls == []
    assert any('متقفل' in (t or '') for t, _ in answered)


def test_live_execute_from_a_different_chat_is_ignored(monkeypatch):
    bot.STATE['mode'] = 'CONFIRM'
    sig = _signal()
    bot.STATE['open'] = [sig]
    calls = []
    monkeypatch.setattr(execution, 'live_on_signal_sent', lambda *a, **k: calls.append(1))
    sent, edited, answered = _capture_telegram(monkeypatch)

    bot.handle_callback(cq(sig['id'], 'live_execute_CURRENT', chat_id='999'))

    assert calls == []
    assert sent == [] and edited == [] and answered == []
