"""Real-money safety: one exchange position <-> exactly one signal, always. Found via the
exit-plans/journal Layer-9 long-run simulation (2026-11-04): a signal's bot-layer close (SL/TP3/
48h, in candle/layer-A terms) can land before an execution engine's REAL position on the exchange
actually settles - that is normal (see execution.py's own _tracked_open docstring: the two layers
close independently) - but a NEW signal must never be allowed to open a SECOND real position on
that same symbol while an OLDER signal's real position on it is still open. This reproduces the
exact LINKUSDT sequence the simulation hit, directly and deterministically - no reliance on
random fault-injection timing to surface it."""
from datetime import datetime, timedelta

import pytest

import binance_execution as be
import bot
import config
import execution
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model


@pytest.fixture(autouse=True)
def _reconcile_safe_defaults(monkeypatch):
    """Testnet execution enabled, with every reconcile-side-effect call safely mocked to a quiet
    no-op by default - tests that actually exercise reconcile (the collision-detector tests)
    override position_risk/open_orders/open_algo_orders themselves; everything else here just
    keeps an UNRELATED signal's own reconcile pass (e.g. `older` in the end-to-end tests below)
    from making real network calls against this file's fake testnet keys."""
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    execution._TESTNET_CTX.blocked['hedge'] = False
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    monkeypatch.setattr(be, 'query_algo_order', lambda client_algo_id: None)
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(be, 'cancel_order', lambda symbol, cid: None)
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': None,
        'multiplier_up': None, 'multiplier_down': None})


def _sig(exec_status=None, live_status=None, symbol='LINKUSDT', sig_id=None):
    sig = trades.new_signal(symbol, symbol.replace('USDT', ''), 0.01, 'LONG',
                            datetime(2026, 1, 1), 100.0, 1.0, 0.5, symbol)
    if sig_id:
        sig['id'] = sig_id
    if exec_status:
        sig['exec_status'] = exec_status
    if live_status:
        sig['live_status'] = live_status
    return sig


# ---------------- trades.symbol_claimed_by_engine ----------------

@pytest.mark.parametrize('status', ['entering', 'open'])
def test_symbol_claimed_true_while_exec_entering_or_open(status):
    sig = _sig(exec_status=status)
    st = {'open': [sig], 'closed': []}
    assert trades.symbol_claimed_by_engine(st, 'LINKUSDT') is True


def test_symbol_claimed_true_even_after_the_bot_layer_closed_it():
    """The exact LINKUSDT mechanism: the signal moved to STATE['closed'] in bot-layer terms while
    the real exec-tracked position is still open - must still count as claimed."""
    sig = _sig(exec_status='open')
    st = {'open': [], 'closed': [sig]}
    assert trades.symbol_claimed_by_engine(st, 'LINKUSDT') is True


def test_symbol_claimed_false_once_the_engine_itself_closed():
    sig = _sig(exec_status='closed')
    st = {'open': [], 'closed': [sig]}
    assert trades.symbol_claimed_by_engine(st, 'LINKUSDT') is False


def test_symbol_claimed_false_for_a_different_symbol():
    sig = _sig(exec_status='open', symbol='LINKUSDT')
    st = {'open': [sig], 'closed': []}
    assert trades.symbol_claimed_by_engine(st, 'ETHUSDT') is False


def test_symbol_claimed_checks_live_status_too():
    sig = _sig(live_status='open', symbol='LINKUSDT')
    st = {'open': [], 'closed': [sig]}
    assert trades.symbol_claimed_by_engine(st, 'LINKUSDT') is True


# ---------------- execution.symbol_occupied ----------------

def test_symbol_occupied_true_when_a_real_position_exists(monkeypatch):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [{'position_amt': 1.0}])
    assert execution.symbol_occupied('LINKUSDT', execution._TESTNET_CTX) is True


def test_symbol_occupied_true_when_a_resting_order_exists(monkeypatch):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': 'x'}])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    assert execution.symbol_occupied('LINKUSDT', execution._TESTNET_CTX) is True


def test_symbol_occupied_false_when_nothing_is_there(monkeypatch):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    assert execution.symbol_occupied('LINKUSDT', execution._TESTNET_CTX) is False


def test_symbol_occupied_fails_safe_treating_a_check_failure_as_occupied(monkeypatch):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('down')))
    assert execution.symbol_occupied('LINKUSDT', execution._TESTNET_CTX) is True


# ---------------- reconcile's collision detector ----------------

def test_reconcile_detaches_the_newer_of_two_signals_claiming_the_same_symbol(monkeypatch):
    older = _sig(exec_status='open', sig_id='LINKUSDT-OLD')
    older['exec_opened_at'] = datetime(2026, 1, 1).isoformat()
    newer = _sig(exec_status='open', sig_id='LINKUSDT-NEW')
    newer['exec_opened_at'] = datetime(2026, 1, 2).isoformat()
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [{'position_amt': 1.0}])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    cancel_calls = []
    monkeypatch.setattr(be, 'cancel_order', lambda symbol, cid: cancel_calls.append(cid))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: cancel_calls.append('ALL'))
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: cancel_calls.append('ALL_ALGO'))
    st = {'open': [older, newer], 'closed': []}

    execution.reconcile(st)

    assert older['exec_status'] == 'open'  # untouched - the older signal keeps ownership
    assert newer['exec_status'] == 'error'  # detached from tracking
    assert cancel_calls == []  # NO real order or position was ever touched
    assert any('صفقتين' in t for t in sent)  # alerted


def test_reconcile_collision_detection_does_not_re_alert_once_resolved(monkeypatch):
    older = _sig(exec_status='open', sig_id='LINKUSDT-OLD')
    older['exec_opened_at'] = datetime(2026, 1, 1).isoformat()
    older['exec_sl_client_algo_id'] = 'LINKUSDT-OLD-SL'  # already fully protected - unrelated noise silenced
    older['exec_tp2_client_id'] = 'LINKUSDT-OLD-TP2'
    older['exec_tp3_client_id'] = 'LINKUSDT-OLD-TP3'
    newer = _sig(exec_status='error', sig_id='LINKUSDT-NEW')  # already detached by an earlier pass
    newer['exec_opened_at'] = datetime(2026, 1, 2).isoformat()
    newer['exec_collision_detached'] = True
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [{'position_amt': 1.0}])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': older['exec_sl_client_algo_id']}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'clientOrderId': older['exec_tp2_client_id']}, {'clientOrderId': older['exec_tp3_client_id']}])
    st = {'open': [older, newer], 'closed': []}

    execution.reconcile(st)

    assert sent == []  # not re-alerted - newer is no longer tracked-open, older is already healthy


# ---------------- end-to-end: bot.py's execution gate (the actual LINKUSDT sequence) ----------------
#
# IMPORTANT (corrected 2026-11-04 per explicit feedback): the ownership check gates EXECUTION
# ONLY, never the signal itself - the bot layer (model evaluation, Telegram message, bot-layer
# tracking) is sent and tracked completely independently of execution/ownership state, exactly
# like origin/master. Only the real testnet/live ENTRY ATTEMPT is skipped.

def test_run_cycle_still_sends_the_signal_but_skips_testnet_execution(monkeypatch):
    """The exact sequence the long-run simulation hit: an OLDER signal's bot-layer (layer A) has
    already closed (SL/TP3/48h, in candle terms - here simulated by putting it directly in
    STATE['closed']) while its REAL testnet position is still open (the engine hasn't settled
    yet). A later cycle's candidate generation must still send/track a brand-new signal for the
    SAME symbol (model evaluation is unaffected) - but that new signal's own testnet EXECUTION
    must be skipped, with a reason, while that is the case."""
    _patch_universe_and_model(monkeypatch, ['LINKUSDT'])
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    execution._TESTNET_CTX.blocked['hedge'] = False
    t0 = datetime(2026, 10, 29, 0, 0)

    older = trades.new_signal('LINKUSDT', 'LINK', 0.0001, 'LONG', t0 - timedelta(hours=5),
                              100.0, 1.0, 0.5, 'LINKUSDT')
    older['remaining'] = 0  # layer A already closed it
    older['exec_status'] = 'open'  # but the real engine position is still open
    older['exec_qty'] = 1.0
    older['exec_opened_at'] = (t0 - timedelta(hours=5)).isoformat()
    # already fully protected (SL + both TPs present) so the UNRELATED reconcile pass this
    # cycle also runs for `older` is a quiet no-op - this test is about the execution gate,
    # not about exercising reconcile's own restore machinery against fake API keys.
    older['exec_sl_client_algo_id'] = f"{older['id']}-SL"
    older['exec_tp2_client_id'] = f"{older['id']}-TP2"
    older['exec_tp3_client_id'] = f"{older['id']}-TP3"
    bot.STATE['closed'].append(older)

    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [
        {'symbol': 'LINKUSDT', 'position_side': 'BOTH', 'position_amt': 1.0, 'entry_price': 100.0,
         'mark_price': 100.0, 'liquidation_price': 90.0, 'leverage': 10, 'margin_type': 'ISOLATED',
         'unrealized_pnl': 0.0, 'update_time': 1}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'clientOrderId': older['exec_tp2_client_id']}, {'clientOrderId': older['exec_tp3_client_id']}])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': older['exec_sl_client_algo_id']}])
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'LINKUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    bot.run_cycle()

    assert len(bot.STATE['open']) == 1, \
        'the new LINKUSDT signal must still be sent/tracked - model evaluation is independent of execution state'
    new_sig = bot.STATE['open'][0]
    assert new_sig['id'] != older['id']
    assert new_sig['exec_status'] == 'skipped_symbol_occupied'
    assert any('اتساب' in t and 'LINKUSDT' in t for t in sent), 'the execution skip must be reported, not silent'


def test_run_cycle_sends_normally_once_the_engine_has_actually_closed(monkeypatch):
    """Sanity check for the test above: once the engine itself has closed (exec_status=='closed'),
    the symbol is free again and a new signal IS sent."""
    _patch_universe_and_model(monkeypatch, ['LINKUSDT'])
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    execution._TESTNET_CTX.blocked['hedge'] = False
    t0 = datetime(2026, 10, 29, 0, 0)

    older = trades.new_signal('LINKUSDT', 'LINK', 0.0001, 'LONG', t0 - timedelta(hours=5),
                              100.0, 1.0, 0.5, 'LINKUSDT')
    older['remaining'] = 0
    older['exec_status'] = 'closed'  # the engine has genuinely finished with it
    bot.STATE['closed'].append(older)

    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'LINKUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    bot.run_cycle()

    assert len(bot.STATE['open']) == 1
