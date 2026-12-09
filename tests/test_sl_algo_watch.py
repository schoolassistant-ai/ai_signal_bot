"""QA Q1 (SL_ALGO_WATCH): an SL cancelled/expired outside the bot is caught in seconds - ALGO_UPDATE marks it, the sweep finds a vanished one, a debounced stream event is delayed not dropped."""
import json
import time

import config
import execution
import trades
from test_execution import _position, _signal, be


def _open_sig(**kw):
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['exec_sl_missing'] = False
    sig['entry_time'] = trades.utcnow().isoformat()
    sig.update(kw)
    return sig


def _algo_msg(sig, status, caid=None):
    return json.dumps({'e': 'ALGO_UPDATE', 'o': {'caid': caid or sig['exec_sl_client_algo_id'], 's': 'XUSDT', 'X': status}})


def test_flag_default_is_off():
    assert config.SL_ALGO_WATCH is False and 'SL_ALGO_WATCH' in config.FEATURE_FLAGS


def test_algo_update_cancel_marks_the_sl_missing_and_the_watchdog_restores_it(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_WATCH', True)
    placed = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: placed.append(1) or {})
    monkeypatch.setattr(execution, '_ALGO_SWEEP_LAST', {'exec': time.monotonic()})     # this test is about the stream path, not the sweep
    sig = _open_sig()
    st = {'open': [sig], 'closed': []}
    for status in ('CANCELED', 'EXPIRED'):
        sig['exec_sl_missing'] = False
        execution.handle_user_stream_event(st, _algo_msg(sig, status))
        assert sig['exec_sl_missing'] is True                          # marked at once, by the stream thread
    execution.sl_watchdog_tick(st)
    assert sig['exec_sl_missing'] is False and placed                 # the 10 s watchdog put the stop back


def test_algo_update_for_other_statuses_or_other_orders_is_ignored(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_WATCH', True)
    sig = _open_sig()
    st = {'open': [sig], 'closed': []}
    for msg in (_algo_msg(sig, 'NEW'), _algo_msg(sig, 'TRIGGERED'), _algo_msg(sig, 'CANCELED', caid='someone-elses-order'), '{"e":"ALGO_UPDATE"}', '{"e":"ALGO_UPDATE","o":null}'):
        execution.handle_user_stream_event(st, msg)
        assert sig['exec_sl_missing'] is False


def test_flag_off_ignores_algo_update(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_WATCH', False)
    sig = _open_sig()
    execution.handle_user_stream_event({'open': [sig], 'closed': []}, _algo_msg(sig, 'CANCELED'))
    assert sig['exec_sl_missing'] is False


def test_sweep_marks_a_position_whose_sl_vanished_and_leaves_a_healthy_one(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_WATCH', True)
    monkeypatch.setattr(execution, '_ALGO_SWEEP_LAST', {})
    healthy, gone = _open_sig(), _open_sig()
    gone['id'] = 'GONE-1'
    gone['exec_sl_client_algo_id'] = 'GONE-1-SL'
    gone['futures'] = 'GONEUSDT'
    healthy['id'] = 'OK-1'
    healthy['exec_sl_client_algo_id'] = 'OK-1-SL'
    healthy['futures'] = 'OKUSDT'
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': 'OK-1-SL'}] if symbol == 'OKUSDT' else [])
    monkeypatch.setattr(execution, '_reconcile_one', lambda *a, **k: None)
    execution.sl_watchdog_tick({'open': [healthy, gone], 'closed': []})
    assert gone['exec_sl_missing'] is True and healthy['exec_sl_missing'] is False


def test_sweep_read_failure_changes_nothing_and_is_rate_limited(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_WATCH', True)
    monkeypatch.setattr(execution, '_ALGO_SWEEP_LAST', {})
    calls = []

    def boom(symbol):
        calls.append(symbol)
        raise RuntimeError('x')
    monkeypatch.setattr(be, 'open_algo_orders', boom)
    sig = _open_sig()
    st = {'open': [sig], 'closed': []}
    execution.sl_watchdog_tick(st)
    execution.sl_watchdog_tick(st)                                     # inside SL_ALGO_SWEEP_SECONDS: no second read
    assert len(calls) == 1 and sig['exec_sl_missing'] is False


def test_sweep_is_off_with_the_flag_off(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_WATCH', False)
    monkeypatch.setattr(execution, '_ALGO_SWEEP_LAST', {})
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: (_ for _ in ()).throw(AssertionError('no read expected')))
    execution.sl_watchdog_tick({'open': [_open_sig()], 'closed': []})


def test_debounced_event_is_delayed_not_dropped(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_WATCH', True)
    monkeypatch.setattr(config, 'EXECUTION_RECONCILE_INTERVAL_SECONDS', 1)
    monkeypatch.setattr(execution, '_STREAM_PENDING', {})
    ran = []
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: ran.append(1))
    ctx = execution._TESTNET_CTX
    ctx.last_stream_reconcile['t'] = time.time()                       # a reconcile just ran: this event is inside the window
    execution.handle_user_stream_event({'open': [], 'closed': []}, '{"e":"ORDER_TRADE_UPDATE"}', ctx)
    assert ran == []
    execution.handle_user_stream_event({'open': [], 'closed': []}, '{"e":"ORDER_TRADE_UPDATE"}', ctx)   # a second one does not add a second timer
    assert len(execution._STREAM_PENDING) == 1
    deadline = time.time() + 5
    while not ran and time.time() < deadline:
        time.sleep(0.05)
    assert ran == [1]


def test_debounced_event_is_dropped_as_before_with_the_flag_off(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_WATCH', False)
    monkeypatch.setattr(config, 'EXECUTION_RECONCILE_INTERVAL_SECONDS', 60)
    ran = []
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: ran.append(1))
    ctx = execution._TESTNET_CTX
    ctx.last_stream_reconcile['t'] = time.time()
    execution.handle_user_stream_event({'open': [], 'closed': []}, '{"e":"ORDER_TRADE_UPDATE"}', ctx)
    time.sleep(0.2)
    assert ran == []
