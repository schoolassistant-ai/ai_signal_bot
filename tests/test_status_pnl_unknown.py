"""/status PnL for open live/testnet positions (ENAUSDT incident, 2026-11-12): the account-wide
positionRisk response lacked a position that existed and NO failure was logged, so the row showed 'PnL ؟'.
These tests use the real binance_live_execution.position_risk parser on realistic /fapi/v2/positionRisk
payloads (all the fields Binance returns, one-way and hedge shapes)."""
from datetime import datetime

import binance_live_execution as live_be
import bot
import execution

NOW = datetime(2026, 11, 12, 14, 40)


def _sig(side='LONG'):
    return {'id': 'ENAUSDT-1', 'symbol': 'ENAUSDT', 'futures': 'ENAUSDT', 'side': side, 'entry': 0.1501, 'sl': 0.14314,
            'live_entry_price': 0.1501, 'live_qty': 410.0, 'live_opened_at': '2026-11-11T15:00:00',
            'entry_time': '2026-11-11T15:00:00', 'live_status': 'open', 'exit_plan': 'TP1'}


def _row(symbol='ENAUSDT', amt='410', side='BOTH', pnl='2.67061000', **over):
    """A /fapi/v2/positionRisk row with the full field set Binance returns."""
    r = {'symbol': symbol, 'positionAmt': amt, 'entryPrice': '0.1501', 'breakEvenPrice': '0.1502', 'markPrice': '0.15160000',
         'unRealizedProfit': pnl, 'liquidationPrice': '0.1380', 'leverage': '10', 'maxNotionalValue': '25000',
         'marginType': 'isolated', 'isolatedMargin': '6.1', 'isAutoAddMargin': 'false', 'positionSide': side,
         'notional': '62.1', 'isolatedWallet': '6.0', 'updateTime': 1762962000000}
    r.update(over)
    return r


class Exchange:
    """Fake _request: account-wide (no symbol) and per-symbol positionRisk, with call recording."""
    def __init__(self, account_rows, per_symbol=None, account_exc=None, symbol_exc=None):
        self.account_rows, self.per_symbol = account_rows, per_symbol
        self.account_exc, self.symbol_exc = account_exc, symbol_exc
        self.calls = []

    def __call__(self, method, path, params=None, **k):
        sym = (params or {}).get('symbol')
        self.calls.append(sym)
        assert path == '/fapi/v2/positionRisk' and method == 'GET'
        if sym is None:
            if self.account_exc:
                raise self.account_exc
            return self.account_rows
        if self.symbol_exc:
            raise self.symbol_exc
        rows = self.per_symbol if self.per_symbol is not None else self.account_rows
        return [r for r in rows if r['symbol'] == sym]


def _section(monkeypatch, ex, sig=None):
    monkeypatch.setattr(live_be, '_request', ex)
    return bot._open_positions_section('H', [sig or _sig()], 'live', execution._LIVE_CTX, NOW)


def test_normal_case_uses_only_the_account_wide_call(monkeypatch):
    ex = Exchange([_row(), _row('BTCUSDT', amt='0', pnl='0.0')])
    out = _section(monkeypatch, ex)
    assert 'PnL +2.67$' in out and ex.calls == [None]


def test_position_missing_from_the_account_wide_response_is_found_by_the_per_symbol_call(monkeypatch, caplog):
    """The incident: the account-wide response succeeded (other symbols present) but had no ENAUSDT row."""
    ex = Exchange([_row('BTCUSDT', amt='0.01', pnl='-1.5')], per_symbol=[_row()])
    with caplog.at_level('WARNING'):
        out = _section(monkeypatch, ex)
    assert 'PnL +2.67$' in out and ex.calls == [None, 'ENAUSDT']
    assert 'missing from the account-wide live positionRisk (1 rows)' in caplog.text      # diagnosable next time


def test_empty_account_wide_response_also_falls_back(monkeypatch):
    out = _section(monkeypatch, Exchange([], per_symbol=[_row()]))
    assert 'PnL +2.67$' in out


def test_exchange_confirms_no_position_is_not_shown_as_unknown(monkeypatch):
    out = _section(monkeypatch, Exchange([_row('BTCUSDT', amt='0.01')], per_symbol=[]))
    assert out.endswith('PnL ⚠️ مفيش مركز على البورصة')
    assert bot.PNL_NO_POSITION_TEXT == '⚠️ مفيش مركز على البورصة'


def test_question_mark_only_when_every_lookup_failed(monkeypatch):
    boom = RuntimeError('timeout')
    out = _section(monkeypatch, Exchange([], account_exc=boom, symbol_exc=boom))
    assert 'ENAUSDT LONG' in out and out.endswith('PnL ؟')


def test_failed_account_wide_call_recovers_through_the_per_symbol_call(monkeypatch):
    """One unparseable manual-position row blanks the account-wide parse; the per-symbol call for the bot's own
    symbol (the one reconcile uses) still works."""
    rows = [_row(), _row('BTCUSDT', amt='0.01', liquidationPrice='')]
    out = _section(monkeypatch, Exchange(rows))
    assert 'PnL +2.67$' in out


def test_hedge_mode_counts_only_the_signals_own_side(monkeypatch):
    rows = [_row(side='LONG', pnl='2.67'), _row(side='SHORT', amt='-100', pnl='-9.0'), _row(side='SHORT', amt='0', pnl='0')]
    assert 'PnL +2.67$' in _section(monkeypatch, Exchange(rows))
    # a LONG bot signal with only a manual SHORT on the symbol: that SHORT is not its PnL
    out = _section(monkeypatch, Exchange([_row(side='SHORT', amt='-100', pnl='-9.0')], per_symbol=[_row(side='SHORT', amt='-100', pnl='-9.0')]))
    assert out.endswith('PnL ⚠️ مفيش مركز على البورصة')


def test_short_signal_one_way_negative_pnl(monkeypatch):
    out = _section(monkeypatch, Exchange([_row(amt='-410', pnl='-3.1')]), sig=_sig('SHORT'))
    assert 'PnL -3.10$' in out


def test_reconcile_still_uses_the_per_symbol_call(monkeypatch):
    ex = Exchange([_row()])
    monkeypatch.setattr(live_be, '_request', ex)
    for fn in ('_enforce_position_matches_signal', '_ensure_protective_orders_present', '_maybe_retry_overdue_48h_exit'):
        monkeypatch.setattr(execution, fn, lambda *a, **k: None)
    execution._reconcile_one(_sig(), 'ENAUSDT', execution._LIVE_CTX)
    assert ex.calls == ['ENAUSDT']


def test_full_line_format_unchanged(monkeypatch):
    out = _section(monkeypatch, Exchange([_row()]))
    assert out == 'H' + chr(10) + '• ENAUSDT LONG | دخول 0.1501 | SL 0.14314 | 🎯 TP1 | qty 410 | 23.7 ساعة | PnL +2.67$'


def test_account_wide_failed_and_per_symbol_empty_stays_unknown_not_no_position(monkeypatch):
    out = _section(monkeypatch, Exchange([], account_exc=RuntimeError('429'), per_symbol=[]))
    assert out.endswith('PnL ؟')
