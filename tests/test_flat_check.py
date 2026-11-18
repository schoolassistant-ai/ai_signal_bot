"""T0.7: the light 'position flat?' check (config.FLAT_CHECK = off | testnet | live | both, default off, ~60 s). One all-positions read; only a symbol missing from it gets an exact
per-symbol re-read UNDER the T0.5 reconcile claim; only then _finalize_close. No network: exchange calls are mocked."""
import pytest

import binance_execution as be
import config
import execution
import telegram
import time
from test_execution import _setup, _signal  # noqa: F401  (autouse exchange mocks)

TESTNET = execution._TESTNET_CTX
LIVE = execution._LIVE_CTX


def _pos(sym, amt=1.0):
    return {'symbol': sym, 'position_side': 'BOTH', 'position_amt': amt, 'entry_price': 100.0, 'mark_price': 100.0, 'liquidation_price': 0.0, 'leverage': 10,
            'margin_type': 'ISOLATED', 'unrealized_pnl': 0.0, 'update_time': 1}


def _open(sym, prefix='exec'):
    s = _signal(symbol=sym, base=sym[:-4])
    s[f'{prefix}_status'] = 'open'
    return s


@pytest.fixture
def env(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(execution, '_last_flat_check', {})
    monkeypatch.setattr(execution, '_cancel_all_bot_orders', lambda *a, **k: None)
    state = {'positions': {}}

    def all_or_one(symbol=None):
        if symbol:
            return [_pos(symbol, state['positions'][symbol])] if state['positions'].get(symbol) else []
        return [_pos(s, a) for s, a in state['positions'].items() if a]
    monkeypatch.setattr(be, 'position_risk', all_or_one)
    return sent, state


def _run(st, ctx=TESTNET, force=True):
    return execution.flat_check_tick(st, ctx, force=force)


def test_default_is_off_and_makes_no_call(env, monkeypatch):
    assert config.FLAT_CHECK == 'off'
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(symbol) or [])
    s = _open('AAAUSDT')
    assert _run({'open': [s], 'closed': []}) == 0 and calls == [] and s['exec_status'] == 'open'


@pytest.mark.parametrize('mode,testnet_on', [('off', False), ('testnet', True), ('live', False), ('both', True)])
def test_the_flag_names_the_engines(env, monkeypatch, mode, testnet_on):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', mode)
    s = _open('AAAUSDT')                                                           # flat on the exchange
    assert _run({'open': [s], 'closed': []}) == (1 if testnet_on else 0)
    assert (s['exec_status'] == 'closed') is testnet_on


def test_a_flat_position_is_finalized_and_announced_once(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    s = _open('AAAUSDT')
    st = {'open': [s], 'closed': []}
    assert _run(st) == 1
    assert s['exec_status'] == 'closed' and s['exec_closed_at'] and sum('🏁 AAAUSDT' in m for m in sent) == 1
    assert _run(st) == 0 and sum('🏁 AAAUSDT' in m for m in sent) == 1            # nothing tracked any more: no second announcement, no calls


def test_an_open_position_is_left_alone_and_all_symbols_cost_one_call(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    state['positions'].update({'AAAUSDT': 1.0, 'BBBUSDT': 2.0, 'CCCUSDT': 3.0})
    calls = []
    real = be.position_risk
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(symbol) or real(symbol))
    sigs = [_open(s) for s in ('AAAUSDT', 'BBBUSDT', 'CCCUSDT')]
    assert _run({'open': sigs, 'closed': []}) == 0
    assert calls == [None] and all(x['exec_status'] == 'open' for x in sigs) and sent == []


def test_only_the_flat_one_of_several_is_finalized_and_it_costs_one_extra_read(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    state['positions'].update({'AAAUSDT': 1.0, 'CCCUSDT': 3.0})
    calls = []
    real = be.position_risk
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(symbol) or real(symbol))
    a, b, c = _open('AAAUSDT'), _open('BBBUSDT'), _open('CCCUSDT')
    assert _run({'open': [a, b, c], 'closed': []}) == 1
    assert (a['exec_status'], b['exec_status'], c['exec_status']) == ('open', 'closed', 'open') and calls == [None, 'BBBUSDT']


def test_a_stale_all_positions_read_never_finalizes_a_position_that_exists(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    s = _open('AAAUSDT')
    cancels = []
    monkeypatch.setattr(execution, '_cancel_all_bot_orders', lambda *a, **k: cancels.append(a))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [] if symbol is None else [_pos('AAAUSDT')])     # the list says flat, the exact read says open
    assert _run({'open': [s], 'closed': []}) == 0 and s['exec_status'] == 'open' and sent == [] and cancels == []      # NOTHING cancelled: the SL of a live position is never touched


def test_a_held_reconcile_claim_makes_the_check_skip_that_signal(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    s = _open('AAAUSDT')
    cancels = []
    monkeypatch.setattr(execution, '_cancel_all_bot_orders', lambda *a, **k: cancels.append(a))
    token = execution._claim_reconcile(s, TESTNET)                                # a reconcile pass for this signal is in progress
    try:
        assert _run({'open': [s], 'closed': []}) == 0 and s['exec_status'] == 'open' and cancels == []
    finally:
        execution._release_reconcile(s, TESTNET, token)
    assert _run({'open': [s], 'closed': []}) == 1


def test_an_entry_still_in_flight_is_never_touched(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    s = _open('AAAUSDT')
    monkeypatch.setattr(execution, 'is_entry_in_flight', lambda sig, ctx=None: True)
    assert _run({'open': [s], 'closed': []}) == 0 and s['exec_status'] == 'open'


def test_the_interval_is_respected_and_a_read_failure_finalizes_nothing(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    s = _open('AAAUSDT')
    st = {'open': [s], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('429')))
    assert _run(st, force=False) == 0 and s['exec_status'] == 'open'                # failed read: nothing finalized, nothing raised
    assert _run(st, force=False) == 0                                              # within the interval: no second read at all
    t = {'now': time.monotonic()}
    monkeypatch.setattr(execution.time, 'monotonic', lambda: t['now'])
    execution._last_flat_check.clear()
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    assert _run(st, force=False) == 1                                              # first call after the clear runs and finalizes the flat position


def test_the_interval_gate_blocks_a_second_call_until_it_has_passed(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(symbol) or [_pos('AAAUSDT')])
    t = {'now': 1000.0}
    monkeypatch.setattr(execution.time, 'monotonic', lambda: t['now'])
    s = _open('AAAUSDT')
    st = {'open': [s], 'closed': []}
    _run(st, force=False)
    t['now'] += 30
    _run(st, force=False)
    assert len(calls) == 1
    t['now'] += 31
    _run(st, force=False)
    assert len(calls) == 2


def test_it_runs_on_its_own_thread_not_the_sl_watchdogs(env, monkeypatch):
    sent, state = env
    started = []

    class T:
        def __init__(self, target=None, args=(), daemon=None, name=None):
            started.append((target.__name__, name))

        def start(self):
            pass
    monkeypatch.setattr(execution.threading, 'Thread', T)
    monkeypatch.setattr(execution.be, 'enabled', lambda: True)
    execution.start_sl_watchdog({'open': [], 'closed': []}, TESTNET)
    assert started == [('_sl_watchdog_loop', None), ('_flat_check_loop', 'flat-check-exec')]
    seen = []
    monkeypatch.setattr(execution, 'sl_watchdog_tick', lambda st, ctx: seen.append('wd'))
    execution.sl_watchdog_tick({'open': [], 'closed': []}, LIVE)
    assert seen == ['wd']                                                          # the SL watchdog tick no longer calls the flat check


def test_a_missing_sl_has_priority_the_check_does_nothing_then(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    a, b = _open('AAAUSDT'), _open('BBBUSDT')
    a['exec_sl_missing'] = True
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(symbol) or [])
    assert _run({'open': [a, b], 'closed': []}) == 0 and calls == [] and b['exec_status'] == 'open'


def test_live_mode_checks_live_signals_not_testnet_ones(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'live')
    monkeypatch.setattr(execution.live_be, 'enabled', lambda: True)
    monkeypatch.setattr(execution.live_be, 'position_risk', lambda symbol=None: [])
    t, l = _open('AAAUSDT', 'exec'), _open('BBBUSDT', 'live')
    st = {'open': [t, l], 'closed': []}
    assert execution.flat_check_tick(st, LIVE, force=True) == 1 and l['live_status'] == 'closed' and t['exec_status'] == 'open'
    assert execution.flat_check_tick(st, TESTNET, force=True) == 0                  # testnet is not named


def test_defaults():
    assert config.FLAT_CHECK == 'off' and config.FLAT_CHECK_INTERVAL_SECONDS == 60


def test_a_failing_exact_read_finalizes_and_cancels_nothing(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    s = _open('AAAUSDT')
    cancels = []
    monkeypatch.setattr(execution, '_cancel_all_bot_orders', lambda *a, **k: cancels.append(a))

    def rd(symbol=None):
        if symbol is None:
            return []
        raise RuntimeError('timeout')
    monkeypatch.setattr(be, 'position_risk', rd)
    assert _run({'open': [s], 'closed': []}) == 0 and s['exec_status'] == 'open' and cancels == [] and sent == []
    assert execution._reconcile_claims == {} or not any(k[1] == s['id'] for k in execution._reconcile_claims)        # the claim was released


def test_a_hedge_leg_or_a_manual_position_on_the_symbol_counts_as_not_flat(env, monkeypatch):
    sent, state = env
    monkeypatch.setattr(config, 'FLAT_CHECK', 'testnet')
    s = _open('AAAUSDT')
    rows = [dict(_pos('AAAUSDT', 0.0)), dict(_pos('AAAUSDT', -2.0))]
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: rows if symbol is None else rows[1:])
    assert _run({'open': [s], 'closed': []}) == 0 and s['exec_status'] == 'open'
