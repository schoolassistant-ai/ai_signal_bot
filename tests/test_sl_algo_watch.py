"""QA Q1 (SL_ALGO_SWEEP + SL_ALGO_STREAM): an SL cancelled/expired outside the bot is caught in seconds - ALGO_UPDATE marks it, the sweep finds a vanished one, a debounced stream event is delayed not dropped."""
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
    assert config.SL_ALGO_SWEEP is False and config.SL_ALGO_STREAM is False
    assert 'SL_ALGO_SWEEP' in config.FEATURE_FLAGS and 'SL_ALGO_STREAM' in config.FEATURE_FLAGS


def test_algo_update_cancel_marks_the_sl_missing_and_the_watchdog_restores_it(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_STREAM', True)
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
    monkeypatch.setattr(config, 'SL_ALGO_STREAM', True)
    sig = _open_sig()
    st = {'open': [sig], 'closed': []}
    for msg in (_algo_msg(sig, 'NEW'), _algo_msg(sig, 'TRIGGERED'), _algo_msg(sig, 'CANCELED', caid='someone-elses-order'), '{"e":"ALGO_UPDATE"}', '{"e":"ALGO_UPDATE","o":null}'):
        execution.handle_user_stream_event(st, msg)
        assert sig['exec_sl_missing'] is False


def test_flag_off_ignores_algo_update(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_STREAM', False)
    sig = _open_sig()
    execution.handle_user_stream_event({'open': [sig], 'closed': []}, _algo_msg(sig, 'CANCELED'))
    assert sig['exec_sl_missing'] is False


def test_sweep_marks_a_position_whose_sl_vanished_and_leaves_a_healthy_one(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_SWEEP', True)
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
    monkeypatch.setattr(config, 'SL_ALGO_SWEEP', True)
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
    monkeypatch.setattr(config, 'SL_ALGO_SWEEP', False)
    monkeypatch.setattr(execution, '_ALGO_SWEEP_LAST', {})
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: (_ for _ in ()).throw(AssertionError('no read expected')))
    execution.sl_watchdog_tick({'open': [_open_sig()], 'closed': []})


def test_debounced_event_is_delayed_not_dropped(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_STREAM', True)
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
    monkeypatch.setattr(config, 'SL_ALGO_STREAM', False)
    monkeypatch.setattr(config, 'EXECUTION_RECONCILE_INTERVAL_SECONDS', 60)
    ran = []
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: ran.append(1))
    ctx = execution._TESTNET_CTX
    ctx.last_stream_reconcile['t'] = time.time()
    execution.handle_user_stream_event({'open': [], 'closed': []}, '{"e":"ORDER_TRADE_UPDATE"}', ctx)
    time.sleep(0.2)
    assert ran == []


class _Ctx:
    field_prefix = 'live'


def test_stream_falls_back_after_two_failed_connects_with_one_alert(monkeypatch):
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(execution, '_ALGO_STREAM_OFF', {})
    monkeypatch.setattr(execution, '_ALGO_STREAM_FAILS', {})
    ctx = _Ctx()
    execution._algo_stream_outcome(ctx, False)
    assert not execution._ALGO_STREAM_OFF and sent == []
    execution._algo_stream_outcome(ctx, False)
    assert execution._ALGO_STREAM_OFF == {'live': True}
    deadline = time.time() + 5
    while not sent and time.time() < deadline:                             # the alert goes out on its own thread
        time.sleep(0.02)
    assert len(sent) == 1
    execution._algo_stream_outcome(ctx, False)
    time.sleep(0.2)
    assert len(sent) == 1


def test_a_good_connection_resets_the_failure_count(monkeypatch):
    monkeypatch.setattr(execution.telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setattr(execution, '_ALGO_STREAM_OFF', {})
    monkeypatch.setattr(execution, '_ALGO_STREAM_FAILS', {})
    ctx = _Ctx()
    execution._algo_stream_outcome(ctx, False)
    execution._algo_stream_outcome(ctx, True)
    execution._algo_stream_outcome(ctx, False)
    assert not execution._ALGO_STREAM_OFF


def test_stream_url_drops_the_algo_filter_after_the_fallback(monkeypatch):
    import sys
    import types
    urls = []

    class FakeApp:
        def __init__(self, url, **k):
            urls.append(url)

        def run_forever(self, **k):
            return None
    monkeypatch.setitem(sys.modules, 'websocket', types.SimpleNamespace(WebSocketApp=FakeApp))
    monkeypatch.setattr(config, 'SL_ALGO_STREAM', True)
    monkeypatch.setattr(execution, '_ALGO_STREAM_OFF', {})
    monkeypatch.setattr(execution, '_ALGO_STREAM_FAILS', {})
    monkeypatch.setattr(execution.telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setattr(execution, 'RECONNECT_DELAY_SECONDS', 0)

    class Be:
        def listen_key_start(self):
            if len(urls) >= 3:
                raise SystemExit
            return 'abc'

        def listen_key_keepalive(self):
            pass
    ctx = types.SimpleNamespace(field_prefix='exec', be=Be(), ws_base='wss://x', last_stream_reconcile={'t': 0})
    try:
        execution._user_stream_loop({'open': [], 'closed': []}, ctx)
    except SystemExit:
        pass
    assert urls[0].endswith('/ALGO_UPDATE') and urls[1].endswith('/ALGO_UPDATE') and not urls[2].endswith('/ALGO_UPDATE')
