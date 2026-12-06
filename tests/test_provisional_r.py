"""B9 (LIVE_DAILY_PROVISIONAL_R) + B10 (LIVE_RISK_RECONSTRUCT), both default OFF. No network."""
from datetime import datetime, timedelta

import pytest

import account_sync
import config
import execution
import health
import trades

NOW = datetime(2026, 12, 6, 12, 0, 0)


def closed(sym, R=None, legs=None, reason=None, at=NOW - timedelta(hours=1), **kw):
    s = dict(id=sym + '-1', symbol=sym, futures=sym, live_status='closed', live_realized_R=R, live_closed_at=at.isoformat())
    if legs is not None:
        s['live_exit_legs'] = legs
    if reason:
        s['live_exit_reason'] = reason
    s.update(kw)
    return s


def st_of(*sigs):
    return {'open': [], 'closed': list(sigs)}


@pytest.fixture(autouse=True)
def now(monkeypatch):
    monkeypatch.setattr(trades, 'utcnow', lambda: NOW)


def test_flag_off_pending_trades_are_not_counted_exactly_as_before():
    assert config.LIVE_DAILY_PROVISIONAL_R is False and 'LIVE_DAILY_PROVISIONAL_R' in config.FEATURE_FLAGS
    st = st_of(closed('AAAUSDT', R=-0.5), closed('BBBUSDT', R=None, legs=[['SL', 1.0, -1.1]], reason='SL'))
    assert execution.live_daily_realized_R(st) == -0.5 and execution.live_daily_trade_count(st) == 1


def test_an_sl_close_with_pending_income_counts_at_least_minus_one_r(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', True)
    st = st_of(closed('AAAUSDT', R=-0.5), closed('BBBUSDT', R=None, legs=[['SL', 1.0, -1.1]], reason='SL'),
               closed('CCCUSDT', R=None, legs=[['SL', 1.0, -0.98]], reason='SL'))
    assert execution.live_daily_realized_R(st) == pytest.approx(-0.5 - 1.1 - 1.0)
    assert execution.live_daily_trade_count(st) == 3


def test_a_non_sl_close_uses_the_share_weighted_fill_r_and_a_trade_without_fills_is_not_guessed(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', True)
    tp_then_sl = closed('AAAUSDT', legs=[['TP1', 0.5, 1.0], ['SL', 0.5, -1.0]], reason='TP1')
    assert execution._provisional_R(tp_then_sl) == pytest.approx(0.0)
    assert execution._daily_R_of(closed('WINUSDT', legs=[['TP2', 1.0, 2.0]], reason='TP2')) == 0.0     # a provisional win never loosens the limit
    no_fills = closed('BBBUSDT')
    assert execution._provisional_R(no_fills) is None
    incomplete = closed('CCCUSDT', legs=[['SL', 0.4, -1.0]], live_exit_incomplete=True)
    assert execution._provisional_R(incomplete) is None
    assert execution._provisional_R(closed('DDDUSDT', reason='SL')) == -1.0         # SL reason but no fills: the planned loss
    assert execution.live_daily_realized_R(st_of(no_fills, incomplete)) == 0.0


def test_the_final_figure_always_replaces_the_provisional_one_and_other_days_are_not_counted(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', True)
    c = closed('AAAUSDT', R=None, legs=[['SL', 1.0, -1.1]], reason='SL')
    old = closed('BBBUSDT', R=None, legs=[['SL', 1.0, -1.0]], reason='SL', at=NOW - timedelta(days=1))
    st = st_of(c, old)
    assert execution.live_daily_realized_R(st) == pytest.approx(-1.1)
    c['live_realized_R'] = -0.4
    assert execution.live_daily_realized_R(st) == pytest.approx(-0.4)


def test_the_provisional_figure_never_reaches_the_rolling_average_or_the_stats(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', True)
    st = st_of(*[closed(f'C{i}USDT', R=None, legs=[['SL', 1.0, -1.0]], reason='SL', at=NOW - timedelta(minutes=i + 1)) for i in range(30)])
    assert execution._live_closed_trades(st) == [] and execution.live_rolling_avg_R(st) is None


def test_the_daily_limit_blocks_on_provisional_losses(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', True)
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 3.0)
    st = st_of(*[closed(f'C{i}USDT', R=None, legs=[['SL', 1.0, -1.05]], reason='SL') for i in range(3)])
    assert execution.live_daily_loss_blocked(st)[0] is True
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', False)
    assert execution.live_daily_loss_blocked(st)[0] is False                         # flag off = the old gap


def test_the_audit_logs_a_difference_over_a_tenth_of_an_r_once(monkeypatch, caplog):
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', True)
    seen = []
    monkeypatch.setattr(health, 'record', lambda kind, **f: seen.append((kind, f)))
    big = closed('AAAUSDT', R=-1.4, legs=[['SL', 1.0, -1.0]], reason='SL')
    small = closed('BBBUSDT', R=-1.05, legs=[['SL', 1.0, -1.0]], reason='SL')
    pending = closed('CCCUSDT', R=None, legs=[['SL', 1.0, -1.0]], reason='SL')
    st = st_of(big, small, pending)
    assert execution.live_provisional_audit(st) == 1
    assert [k for k, _ in seen] == ['provisional_r_diff'] and seen[0][1]['symbol'] == 'AAAUSDT'
    assert execution.live_provisional_audit(st) == 0 and 'live_prov_checked' not in pending      # once per trade; a pending one is untouched
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', False)
    assert execution.live_provisional_audit(st_of(closed('DDDUSDT', R=-2.0, legs=[['SL', 1.0, -1.0]], reason='SL'))) == 0


def test_a_malformed_record_never_breaks_the_daily_sum(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_DAILY_PROVISIONAL_R', True)
    st = st_of(closed('AAAUSDT', R=None, legs='garbage'), closed('BBBUSDT', R=None, legs=[['SL', 'x', None]], reason='SL'), closed('CCCUSDT', R=-1.0))
    assert execution.live_daily_realized_R(st) == pytest.approx(-1.0 - 1.0)       # BBB: bad legs but reason SL -> the planned loss


# ---------------------------------------------------------------- B10
def test_risk_is_reconstructed_only_when_missing_flag_on_live_only(monkeypatch):
    sig = dict(symbol='AAAUSDT', side='LONG')
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (2000.0, 'binance'))
    execution._ensure_live_risk(sig, execution._LIVE_CTX)
    assert 'live_risk_usd' not in sig                                              # flag off
    monkeypatch.setattr(config, 'LIVE_RISK_RECONSTRUCT', True)
    execution._ensure_live_risk(sig, execution._TESTNET_CTX)
    assert 'live_risk_usd' not in sig                                              # testnet never
    execution._ensure_live_risk(sig, execution._LIVE_CTX)
    assert sig['live_risk_usd'] == pytest.approx(2000.0 * trades.risk_pct(sig) / 100)


def test_an_existing_value_is_never_overwritten_and_balance_at_entry_wins(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_RISK_RECONSTRUCT', True)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (9999.0, 'binance'))
    have = dict(symbol='AAAUSDT', side='LONG', live_risk_usd=3.14)
    execution._ensure_live_risk(have, execution._LIVE_CTX)
    assert have['live_risk_usd'] == 3.14
    at_entry = dict(symbol='BBBUSDT', side='LONG', balance_at_entry=1000.0)
    execution._ensure_live_risk(at_entry, execution._LIVE_CTX)
    assert at_entry['live_risk_usd'] == pytest.approx(1000.0 * trades.risk_pct(at_entry) / 100)


def test_an_unreadable_balance_leaves_it_missing_and_never_raises(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_RISK_RECONSTRUCT', True)
    sig = dict(symbol='AAAUSDT', side='LONG')
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (config.ACCOUNT_BALANCE, 'env'))
    execution._ensure_live_risk(sig, execution._LIVE_CTX)
    assert 'live_risk_usd' not in sig
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (_ for _ in ()).throw(RuntimeError('x')))
    execution._ensure_live_risk(sig, execution._LIVE_CTX)
    assert 'live_risk_usd' not in sig
