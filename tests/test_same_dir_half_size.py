"""T2.2 (from the T2.1 research, rule c2): behind SAME_DIR_HALF_SIZE (default OFF) a new engine entry is sized at HALF the normal risk when 3 or more positions of the SAME
direction are already open/entering on that engine. Testnet and live count separately. Nothing else about sizing, SL, TP, caps or defaults changes. No network."""
import pytest

import binance_execution as be
import config
import execution
import telegram
import trades
from test_execution import _setup, _signal  # noqa: F401  (the autouse exchange mocks of the engine tests)

TESTNET = execution._TESTNET_CTX
LIVE = execution._LIVE_CTX
SYMS = ['AAAUSDT', 'BBBUSDT', 'CCCUSDT', 'DDDUSDT', 'EEEUSDT', 'FFFUSDT']


def _open_sig(side, sym, prefix='exec', status='open'):
    s = _signal(side=side, symbol=sym, base=sym[:-4])
    s[f'{prefix}_status'] = status
    return s


def _enter(st, sig, ctx=TESTNET):
    execution.on_signal_sent(st, sig, None, ctx) if ctx is TESTNET else execution.live_on_signal_sent(st, sig, None)


def _state(*sigs):
    return {'open': list(sigs), 'closed': []}


def test_defaults_are_untouched():
    assert config.SAME_DIR_HALF_SIZE == 'off' and config.SAME_DIR_HALF_SIZE_MIN_OPEN == 3


def test_sizing_risk_scale_is_pure_and_defaults_to_one():
    sig = _signal()
    full = trades.sizing(sig, balance=1000.0)
    assert trades.sizing(sig, balance=1000.0, risk_scale=1.0) == full
    half = trades.sizing(sig, balance=1000.0, risk_scale=0.5)
    assert half['risk_usd'] == pytest.approx(full['risk_usd'] / 2) and half['qty'] == pytest.approx(full['qty'] / 2)


def test_flag_off_the_fourth_same_direction_position_is_full_size(monkeypatch):
    others = [_open_sig('LONG', s) for s in SYMS[:3]]
    new = _signal(symbol=SYMS[3], base='DDD')
    execution.on_signal_sent(_state(*others, new), new)
    assert new['exec_status'] == 'open' and new['exec_risk_usd'] == pytest.approx(10.0) and 'exec_risk_scale' not in new


def test_flag_on_the_fourth_and_fifth_same_direction_position_get_half_risk(monkeypatch):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    longs = [_open_sig('LONG', s) for s in SYMS[:3]]
    fourth = _signal(symbol=SYMS[3], base='DDD')
    st = _state(*longs, fourth)
    execution.on_signal_sent(st, fourth)
    assert fourth['exec_status'] == 'open' and fourth['exec_risk_scale'] == 0.5
    assert fourth['exec_risk_usd'] == pytest.approx(5.0) and fourth['exec_qty'] == pytest.approx(2.5)        # 10$ risk / 2 = 5$ over a 2$ stop distance
    fifth = _signal(symbol=SYMS[4], base='EEE')
    st['open'].append(fifth)
    execution.on_signal_sent(st, fifth)
    assert fifth['exec_risk_scale'] == 0.5 and fifth['exec_risk_usd'] == pytest.approx(5.0)


def test_flag_on_below_three_or_in_the_other_direction_is_full_size(monkeypatch):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    two = [_open_sig('LONG', s) for s in SYMS[:2]]
    third = _signal(symbol=SYMS[2], base='CCC')
    execution.on_signal_sent(_state(*two, third), third)
    assert third['exec_risk_usd'] == pytest.approx(10.0) and 'exec_risk_scale' not in third                  # the THIRD long is still full size (2 open)
    three_long = [_open_sig('LONG', s) for s in SYMS[:3]]
    short = _signal(side='SHORT', symbol=SYMS[3], base='DDD')
    execution.on_signal_sent(_state(*three_long, short), short)
    assert short['exec_risk_usd'] == pytest.approx(10.0) and 'exec_risk_scale' not in short                  # three LONGS do not halve a SHORT


def test_entering_positions_count_as_open_and_closed_or_error_ones_do_not(monkeypatch):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    mixed = [_open_sig('LONG', SYMS[0], status='entering'), _open_sig('LONG', SYMS[1]), _open_sig('LONG', SYMS[2], status='entering')]
    dead = [_open_sig('LONG', 'XXXUSDT', status='closed'), _open_sig('LONG', 'YYYUSDT', status='error')]
    new = _signal(symbol=SYMS[3], base='DDD')
    execution.on_signal_sent(_state(*mixed, *dead, new), new)
    assert new['exec_risk_scale'] == 0.5
    new2 = _signal(symbol=SYMS[4], base='EEE')
    execution.on_signal_sent(_state(*mixed[:2], *dead, new2), new2)                                       # only 2 live ones
    assert 'exec_risk_scale' not in new2


def test_testnet_and_live_are_counted_separately(monkeypatch):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'both')
    testnet_longs = [_open_sig('LONG', s) for s in SYMS[:3]]                                              # three TESTNET longs
    new = _signal(symbol=SYMS[3], base='DDD')
    assert execution._same_dir_risk_scale(_state(*testnet_longs, new), new, LIVE) == (1.0, 0)             # ... say nothing about the live engine
    assert execution._same_dir_risk_scale(_state(*testnet_longs, new), new, TESTNET) == (0.5, 3)
    live_longs = [_open_sig('LONG', s, prefix='live') for s in SYMS[:3]]
    assert execution._same_dir_risk_scale(_state(*live_longs, new), new, LIVE) == (0.5, 3)


def test_the_signal_itself_is_never_counted(monkeypatch):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    three = [_open_sig('LONG', s) for s in SYMS[:3]]
    three[0]['exec_status'] = 'entering'
    assert execution._same_dir_risk_scale(_state(*three), three[0], TESTNET) == (1.0, 2)                  # 2 OTHERS only


def test_half_size_still_obeys_every_cap_and_the_min_notional_skip(monkeypatch):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    longs = [_open_sig('LONG', s) for s in SYMS[:3]]
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None, 'min_qty': None,
                                                                'max_qty': None, 'min_notional': 400.0, 'multiplier_up': None, 'multiplier_down': None})
    full_ok = _signal(symbol=SYMS[3], base='DDD')
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'off')
    execution.on_signal_sent(_state(*longs, full_ok), full_ok)
    assert full_ok['exec_status'] == 'open'                                                                # 500$ notional >= 400$ at full size
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    half = _signal(symbol=SYMS[4], base='EEE')
    execution.on_signal_sent(_state(*longs, half), half)
    assert half['exec_status'] == 'skipped_min_notional'                                                   # 250$ at half size: the existing skip, not an error
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None, 'min_qty': None,
                                                                'max_qty': None, 'min_notional': None, 'multiplier_up': None, 'multiplier_down': None})
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 300.0)
    capped = _signal(symbol=SYMS[5], base='FFF')
    execution.on_signal_sent(_state(*longs, capped), capped)
    assert capped['exec_status'] == 'open' and capped['exec_risk_usd'] == pytest.approx(5.0)                 # 250$ half notional fits under the 300$ cap


def test_the_fill_message_says_so_only_when_half_size_was_used(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    longs = [_open_sig('LONG', s) for s in SYMS[:3]]
    a = _signal(symbol=SYMS[3], base='DDD')
    execution.on_signal_sent(_state(*longs, a), a)
    assert not any('نص المخاطرة' in m for m in sent)
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    sent.clear()
    b = _signal(symbol=SYMS[4], base='EEE')
    execution.on_signal_sent(_state(*longs, b), b)
    msgs = [m for m in sent if 'نص المخاطرة' in m]
    assert msgs == [f"{TESTNET.telegram_prefix} ⚖️ EEEUSDT: نص المخاطرة (فيه 3 صفقات مفتوحة في نفس الاتجاه)"]


def test_exit_sl_and_tp_logic_is_untouched_the_protective_orders_use_the_half_quantity(monkeypatch):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: calls.append(('order', a, k)) or {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(k.get('quantity', 1.0))})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: calls.append(('algo', a, k)) or {'algoId': 1, 'algoStatus': 'NEW'})
    longs = [_open_sig('LONG', s) for s in SYMS[:3]]
    new = _signal(symbol=SYMS[3], base='DDD', atr=2.0)
    execution.on_signal_sent(_state(*longs, new), new)
    assert new['exec_status'] == 'open' and new['exec_qty'] == pytest.approx(1.25)
    assert sum(1 for c in calls if c[0] == 'algo') == 1                                                    # still exactly one SL
    assert new['exec_sl_client_algo_id'] == f"{new['id']}-SL" and new['exec_tp2_client_id'] and new['exec_tp3_client_id']
    assert new['exec_risk_usd'] == pytest.approx(5.0)


# ---------------------------------------------------------------- per-engine switch: off | testnet | live | both
@pytest.mark.parametrize('mode,testnet_halves,live_halves', [('off', False, False), ('testnet', True, False), ('live', False, True), ('both', True, True)])
def test_each_flag_value_switches_exactly_the_engines_it_names(monkeypatch, mode, testnet_halves, live_halves):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', mode)
    longs_t = [_open_sig('LONG', s) for s in SYMS[:3]]
    longs_l = [_open_sig('LONG', s, prefix='live') for s in SYMS[:3]]
    new = _signal(symbol=SYMS[3], base='DDD')
    assert execution._same_dir_risk_scale(_state(*longs_t, *longs_l, new), new, TESTNET)[0] == (0.5 if testnet_halves else 1.0)
    assert execution._same_dir_risk_scale(_state(*longs_t, *longs_l, new), new, LIVE)[0] == (0.5 if live_halves else 1.0)


@pytest.mark.parametrize('mode,expect', [('off', False), ('testnet', True), ('live', False), ('both', True)])
def test_the_testnet_entry_really_halves_only_when_testnet_is_named(monkeypatch, mode, expect):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', mode)
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    longs = [_open_sig('LONG', s) for s in SYMS[:3]]
    new = _signal(symbol=SYMS[3], base='DDD')
    execution.on_signal_sent(_state(*longs, new), new)
    assert (new.get('exec_risk_scale') == 0.5) is expect and new['exec_risk_usd'] == pytest.approx(5.0 if expect else 10.0)
    assert any(m == f"{TESTNET.telegram_prefix} ⚖️ DDDUSDT: نص المخاطرة (فيه 3 صفقات مفتوحة في نفس الاتجاه)" for m in sent) is expect


@pytest.mark.parametrize('mode,expect', [('off', False), ('testnet', False), ('live', True), ('both', True)])
def test_the_live_entry_really_halves_only_when_live_is_named(monkeypatch, mode, expect):
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', mode)
    monkeypatch.setattr(execution, 'live_enabled', lambda: True)
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    longs = [_open_sig('LONG', s, prefix='live') for s in SYMS[:3]]
    new = _signal(symbol=SYMS[3], base='DDD')
    res = _live_scale(_state(*longs, new), new)
    assert (res == 0.5) is expect
    if expect:
        assert execution._same_dir_risk_scale(_state(*longs, new), new, LIVE) == (0.5, 3)


def _live_scale(st, sig):
    return execution._same_dir_risk_scale(st, sig, LIVE)[0]


@pytest.mark.parametrize('raw,expect', [('off', 'off'), ('testnet', 'testnet'), ('LIVE', 'live'), (' both ', 'both'), ('true', 'off'), ('1', 'off'), ('', 'off'), ('bothh', 'off')])
def test_the_env_value_is_parsed_strictly_and_an_unknown_one_is_off(monkeypatch, raw, expect):
    monkeypatch.setenv('SAME_DIR_HALF_SIZE', raw)
    assert config._mode('SAME_DIR_HALF_SIZE', ('off', 'testnet', 'live', 'both'), 'off') == expect


def test_max_open_live_is_read_from_the_environment(monkeypatch):
    import importlib
    monkeypatch.setenv('MAX_OPEN_LIVE', '5')
    try:
        importlib.reload(config)
        assert config.MAX_OPEN_LIVE == 5                                                          # Railway's value: the rule CAN fire on live (4th and 5th position)
    finally:
        monkeypatch.delenv('MAX_OPEN_LIVE', raising=False)
        importlib.reload(config)
    assert config.MAX_OPEN_LIVE == 3                                                              # the code default, unchanged
