"""A8: EQUITY_STOP_ISOLATED (off|log|on). The equity stop used wallet + crossUnPnl, which misses isolated positions (the bot trades isolated).
off = unchanged and no extra call | log = both figures logged, the stop unchanged | on = the stop uses wallet + the unrealised PnL summed over the position rows."""
import logging

import pytest

import binance_live_execution as live_be
import config
import execution


BAL = {'wallet_balance': 267.0, 'unrealized_pnl': 0.0}                     # crossUnPnl says 0 (the isolated positions are not in it)


@pytest.fixture
def risk(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', 267.0)                 # floor = 267 * 0.85 = 226.95
    monkeypatch.setattr(config, 'EQUITY_STOP_PCT', 15.0)
    calls = {'pos': 0}

    def position_risk(symbol=None):
        calls['pos'] += 1
        return [{'unrealized_pnl': -30.0}, {'unrealized_pnl': -10.0}]
    monkeypatch.setattr(live_be, 'balance', lambda: dict(BAL))
    monkeypatch.setattr(live_be, 'position_risk', position_risk)
    return calls


def _check():
    return execution.live_risk_check({'open': [], 'closed': []})


def test_default_is_off_and_makes_no_extra_call(risk):
    assert config.EQUITY_STOP_ISOLATED == 'off'
    out = _check()
    assert out['force_manual'] is False and risk['pos'] == 0                # exactly the old behaviour: crossUnPnl only, no position read


def test_off_ignores_isolated_losses_even_when_they_are_below_the_floor(risk, monkeypatch):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'off')
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': -80.0}])
    assert _check()['force_manual'] is False                                # the documented gap: 267 - 80 = 187 < 226.95 but not seen


def test_log_reads_the_rows_and_logs_both_figures_but_the_stop_is_unchanged(risk, monkeypatch, caplog):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'log')
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': -80.0}])
    with caplog.at_level(logging.INFO):
        out = _check()
    assert out['force_manual'] is False
    msg = [r.getMessage() for r in caplog.records if 'equity stop [log]' in r.getMessage()]
    assert msg and 'equity 267.00$' in msg[0] and 'equity 187.00$' in msg[0] and '-80.00$' in msg[0]


def test_on_trips_the_stop_on_an_isolated_loss_the_old_figure_misses(risk, monkeypatch):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'on')
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': -50.0}, {'unrealized_pnl': -30.0}])
    out = _check()
    assert out['force_manual'] is True and '187.00' in out['force_manual_reason']


def test_on_does_not_trip_above_the_floor(risk, monkeypatch):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'on')
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': -10.0}])
    assert _check()['force_manual'] is False                                # 257 > 226.95


def test_on_with_a_cross_only_account_gives_the_same_answer_as_before(risk, monkeypatch):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'on')
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 267.0, 'unrealized_pnl': -80.0})   # cross: crossUnPnl already has it
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': -80.0}])
    assert _check()['force_manual'] is True


@pytest.mark.parametrize('mode', ['log', 'on'])
def test_unreadable_position_rows_fall_back_to_the_old_figure_never_weaker(risk, monkeypatch, caplog, mode):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', mode)
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 200.0, 'unrealized_pnl': 0.0})    # below the floor by the OLD figure
    def boom(symbol=None):
        raise RuntimeError('boom')
    monkeypatch.setattr(live_be, 'position_risk', boom)
    with caplog.at_level(logging.WARNING):
        out = _check()
    assert out['force_manual'] is True                                       # the old trip still happens
    assert any('position rows unavailable' in r.getMessage() for r in caplog.records)


def test_a_balance_failure_still_skips_the_equity_stop(risk, monkeypatch):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'on')
    def boom():
        raise RuntimeError('no balance')
    monkeypatch.setattr(live_be, 'balance', boom)
    assert _check()['force_manual'] is False and risk['pos'] == 0


def test_the_flag_is_strict_and_listed():
    assert 'EQUITY_STOP_ISOLATED' in config.FEATURE_FLAGS
    assert config.EQUITY_STOP_ISOLATED in ('off', 'log', 'on')


def test_on_never_relaxes_the_stop_when_the_isolated_positions_are_winning(risk, monkeypatch):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'on')
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 200.0, 'unrealized_pnl': 0.0})    # old figure 200 < 226.95: trips today
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': +40.0}])        # 240 would NOT trip; min() keeps the old trip
    assert _check()['force_manual'] is True


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), float('-inf')])
def test_a_non_finite_row_falls_back_to_the_old_figure(risk, monkeypatch, caplog, bad):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'on')
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 200.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': bad}])
    with caplog.at_level(logging.WARNING):
        out = _check()
    assert out['force_manual'] is True and any('non-finite' in r.getMessage() for r in caplog.records)


# ---- the baseline is stored with the SAME measure the stop uses ----
def test_snapshot_off_is_wallet_plus_cross_with_no_position_read(risk, monkeypatch):
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 2.0})
    st = {}
    assert execution.live_snapshot_equity_baseline(st) == 302.0 and st['live_equity_baseline'] == 302.0 and risk['pos'] == 0


def test_snapshot_on_uses_the_same_measure_as_the_stop(risk, monkeypatch):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'on')
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': -5.0}])
    st = {}
    snap = execution.live_snapshot_equity_baseline(st)
    assert snap == 295.0                                                      # the lower of 300 (cross) and 295 (all rows): exactly what the stop would read right now
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', snap)
    assert execution.live_risk_check({'open': [], 'closed': []})['force_manual'] is False      # stop and baseline agree: no offset


def test_snapshot_log_mode_keeps_the_old_figure(risk, monkeypatch):
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', 'log')
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(live_be, 'position_risk', lambda symbol=None: [{'unrealized_pnl': -5.0}])
    assert execution.live_snapshot_equity_baseline({}) == 300.0


@pytest.mark.parametrize('mode', ['off', 'log', 'on'])
def test_an_already_stored_baseline_is_never_rewritten_by_the_flag(monkeypatch, mode):
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    monkeypatch.setattr(config, 'EQUITY_STOP_ISOLATED', mode)
    monkeypatch.setattr(execution, 'live_adjust_baseline_for_transfers', lambda st: 0.0)
    st = {'live_equity_baseline': 308.15}
    assert execution.live_equity_baseline(st) == 308.15 and st['live_equity_baseline'] == 308.15
