"""Orphan recovery at startup for the LIVE engine (follow-up (a) of 2026-11-11): behind LIVE_STARTUP_ORPHAN_RECOVERY (default OFF) bot.main calls execution.live_startup_recovery before the live SL
watchdog starts. A live signal left 'entering' by a crash (position may exist, no SL) is adopted + protected (or settled) at startup instead of at the next hourly reconcile. The testnet startup
recovery that already existed is unchanged. No network: exchange calls are mocked."""
import pytest

import binance_live_execution as live_be
import config
import execution
import telegram
from test_execution import _setup, _signal  # noqa: F401  (autouse exchange mocks)

LIVE = execution._LIVE_CTX


def _entering(prefix='live', sym='PEPEUSDT'):
    s = _signal(symbol=sym, base=sym[:-4])
    s[f'{prefix}_status'] = 'entering'
    s[f'{prefix}_client_id'] = f"{s['id']}-E"
    return s


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(live_be, 'enabled', lambda: True)
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    calls = []
    monkeypatch.setattr(execution, '_recover_entering_one', lambda st, sig, ctx=None: calls.append((sig['id'], ctx.field_prefix)))
    return sent, calls


def test_default_is_off_and_nothing_is_called(live, monkeypatch):
    sent, calls = live
    assert config.LIVE_STARTUP_ORPHAN_RECOVERY is False
    st = {'open': [_entering()], 'closed': []}
    assert execution.live_startup_recovery(st) is None and calls == []


def test_flag_on_recovers_only_live_entering_signals(live, monkeypatch):
    sent, calls = live
    monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)
    a = _entering('live', 'AAAUSDT')
    b = _entering('exec', 'BBBUSDT')                                              # a testnet entering signal is not this function's business
    c = _signal(symbol='CCCUSDT', base='CCC')
    c['live_status'] = 'open'
    d = _entering('live', 'DDDUSDT')
    res = execution.live_startup_recovery({'open': [a, b, c], 'closed': [d]})
    assert [x[0] for x in calls] == [a['id'], d['id']] and all(x[1] == 'live' for x in calls)
    assert res == {'entering': 2}


def test_it_is_a_noop_when_the_live_engine_is_off(live, monkeypatch):
    sent, calls = live
    monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)
    monkeypatch.setattr(live_be, 'enabled', lambda: False)
    assert execution.live_startup_recovery({'open': [_entering()], 'closed': []}) is None and calls == []


def test_a_failure_on_one_signal_never_stops_the_others_or_raises(live, monkeypatch):
    sent, calls = live
    monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)

    def boom(st, sig, ctx=None):
        calls.append(sig['id'])
        if len(calls) == 1:
            raise RuntimeError('exchange down')
    monkeypatch.setattr(execution, '_recover_entering_one', boom)
    a, b = _entering('live', 'AAAUSDT'), _entering('live', 'BBBUSDT')
    assert execution.live_startup_recovery({'open': [a, b], 'closed': []}) == {'entering': 2} and len(calls) == 2


def test_the_real_recovery_adopts_and_protects_a_filled_live_entry(monkeypatch):
    """End to end with the real _recover_entering_one: a crash left the live signal 'entering' with a filled position -> after the startup recovery it is 'open' with its SL."""
    monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)
    monkeypatch.setattr(live_be, 'enabled', lambda: True)
    placed = []
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'symbol': 'PEPEUSDT', 'position_side': 'BOTH', 'position_amt': 5.0, 'entry_price': 100.0,
                                                                         'mark_price': 100.0, 'liquidation_price': 0.0, 'leverage': 10, 'margin_type': 'ISOLATED',
                                                                         'unrealized_pnl': 0.0, 'update_time': 1}])
    monkeypatch.setattr(live_be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(live_be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(live_be, 'query_algo_order', lambda cid: None)
    monkeypatch.setattr(live_be, 'query_order', lambda symbol, cid: {'status': 'FILLED', 'executedQty': '5', 'avgPrice': '100.0', 'clientOrderId': cid})
    monkeypatch.setattr(live_be, 'new_algo_order', lambda *a, **k: placed.append(('algo', k)) or {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(live_be, 'new_order', lambda *a, **k: placed.append(('order', k)) or {'orderId': 1})
    monkeypatch.setattr(live_be, 'symbol_filters', lambda symbol: {'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None, 'min_qty': None,
                                                                    'max_qty': None, 'min_notional': None, 'multiplier_up': None, 'multiplier_down': None})
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 1)
    s = _entering('live')
    st = {'open': [s], 'closed': []}
    res = execution.live_startup_recovery(st)
    assert res == {'entering': 1}
    assert s['live_status'] == 'open' and any(k == 'algo' for k, _ in placed)               # adopted AND an SL was placed


def test_the_real_recovery_gives_up_nothing_it_cannot_prove_a_flat_unconfirmed_entry_stays_waiting(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)
    monkeypatch.setattr(live_be, 'enabled', lambda: True)
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(live_be, 'query_order', lambda symbol, cid: (_ for _ in ()).throw(RuntimeError('lookup down')))
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 1)
    s = _entering('live')
    s['live_entry_unconfirmed_at'] = '2026-01-01T00:00:00'
    execution.live_startup_recovery({'open': [s], 'closed': []})
    assert s['live_status'] == 'entering'


def test_bot_main_runs_it_before_the_live_watchdog_and_the_flag_is_listed():
    import bot
    src = open(bot.__file__, encoding='utf-8').read().replace(chr(13) + chr(10), chr(10))
    a = src.index('execution.live_startup_recovery(STATE)')
    assert a < src.index('execution.live_start_sl_watchdog(STATE)')
    assert 'LIVE_STARTUP_ORPHAN_RECOVERY' in config.FEATURE_FLAGS
    assert ('LIVE_STARTUP_ORPHAN_RECOVERY', 'false', 'default') in [f for f in config.effective_flags() if f[0] == 'LIVE_STARTUP_ORPHAN_RECOVERY']


# ---------------------------------------------------------------- safety-review follow-ups
def _fresh_live(monkeypatch, position_amt=0.0, order=None, order_exc=None):
    monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)
    monkeypatch.setattr(live_be, 'enabled', lambda: True)
    monkeypatch.setattr(live_be, 'position_mode', lambda: False)
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'symbol': 'PEPEUSDT', 'position_side': 'BOTH', 'position_amt': position_amt, 'entry_price': 100.0,
                                                                         'mark_price': 100.0, 'liquidation_price': 0.0, 'leverage': 10, 'margin_type': 'ISOLATED',
                                                                         'unrealized_pnl': 0.0, 'update_time': 1}] if position_amt else [])

    def qo(symbol, cid):
        if order_exc:
            raise order_exc
        return order
    monkeypatch.setattr(live_be, 'query_order', qo)
    monkeypatch.setattr(live_be, 'query_algo_order', lambda cid: None)
    monkeypatch.setattr(live_be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(live_be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(live_be, 'new_algo_order', lambda *a, **k: {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(live_be, 'new_order', lambda *a, **k: {'orderId': 1})
    monkeypatch.setattr(live_be, 'symbol_filters', lambda symbol: {'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None, 'min_qty': None,
                                                                    'max_qty': None, 'min_notional': None, 'multiplier_up': None, 'multiplier_down': None})
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 1)


def test_a_flat_entering_signal_without_a_marker_is_marked_and_waits_never_error_closed_at_startup(monkeypatch):
    _fresh_live(monkeypatch, position_amt=0.0, order=None)                                   # the exchange does not know the order (yet)
    s = _entering('live')
    execution.live_startup_recovery({'open': [s], 'closed': []})
    assert s['live_status'] == 'entering' and s['live_entry_unconfirmed_at']                 # inside the grace period: waiting, handed to the 10 s watchdog


def test_a_marked_signal_that_is_still_not_found_after_the_grace_period_is_closed_by_the_t013_rule(monkeypatch):
    _fresh_live(monkeypatch, position_amt=0.0, order=None)
    s = _entering('live')
    s['live_entry_unconfirmed_at'] = '2000-01-01T00:00:00'                                   # long past ENTRY_UNCONFIRMED_GRACE_SECONDS
    execution.live_startup_recovery({'open': [s], 'closed': []})
    assert s['live_status'] == 'error'


def test_a_filled_order_with_a_position_is_adopted_at_startup(monkeypatch):
    _fresh_live(monkeypatch, position_amt=5.0, order={'status': 'FILLED', 'executedQty': '5', 'avgPrice': '100.0'})
    s = _entering('live')
    execution.live_startup_recovery({'open': [s], 'closed': []})
    assert s['live_status'] == 'open'


def test_the_one_way_check_runs_before_the_recovery(monkeypatch):
    sent, calls = [], []
    monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)
    monkeypatch.setattr(live_be, 'enabled', lambda: True)
    monkeypatch.setattr(execution, 'startup_check', lambda ctx=None: calls.append(('check', ctx.field_prefix)))
    monkeypatch.setattr(execution, '_recover_entering_one', lambda st, sig, ctx=None: calls.append(('recover', sig['id'])))
    monkeypatch.setattr(execution, '_mark_entry_unconfirmed', lambda sig, fsym, ctx, save_fn=None: None)
    s = _entering('live')
    execution.live_startup_recovery({'open': [s], 'closed': []})
    assert calls == [('check', 'live'), ('recover', s['id'])]


def test_a_time_budget_hands_the_rest_to_the_watchdog(monkeypatch):
    recovered, marked = [], []
    monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)
    monkeypatch.setattr(config, 'LIVE_STARTUP_RECOVERY_BUDGET_S', 0.0)
    monkeypatch.setattr(live_be, 'enabled', lambda: True)
    monkeypatch.setattr(execution, 'startup_check', lambda ctx=None: None)
    monkeypatch.setattr(execution, '_recover_entering_one', lambda st, sig, ctx=None: recovered.append(sig['id']))
    monkeypatch.setattr(execution, '_mark_entry_unconfirmed', lambda sig, fsym, ctx, save_fn=None: marked.append(sig['id']))
    a, b = _entering('live', 'AAAUSDT'), _entering('live', 'BBBUSDT')
    monkeypatch.setattr(execution.time, 'monotonic', lambda: 100.0 + len(marked) * 5)         # time advances with every signal handled
    res = execution.live_startup_recovery({'open': [a, b], 'closed': []})
    assert res == {'entering': 2} and set(marked) == {a['id'], b['id']} and len(recovered) < 2        # every signal is marked for the watchdog; the budget cut the direct recovery
