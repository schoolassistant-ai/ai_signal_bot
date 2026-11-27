"""A10: the LIVE close message (🏁) is sent exactly once for every close path of the 48 h exit, and a message Telegram refused is re-sent (not lost for ever).
Incident 1000PEPEUSDT 2026-11-26 16:00 UTC: the bot's own 48 h market close filled, a second reduceOnly attempt got -2022 (already flat), and no close message was seen.
No network: the exchange is the stateful fake of test_a1_safety."""
from datetime import timedelta

import pytest

import binance_live_execution as live_be
import config
import execution
import telegram
import trades
from test_a1_safety import Ex, _open_sig, sent, sleeps  # noqa: F401  (fixtures)

LIVE = execution._LIVE_CTX
SYM = 'AAAUSDT'


@pytest.fixture(autouse=True)
def _live(monkeypatch):
    monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', 'live')
    monkeypatch.setattr(live_be, 'enabled', lambda: True)
    monkeypatch.setattr(execution, 'recover_orphaned_entries', lambda *a, **k: None)
    monkeypatch.setattr(execution, 'check_hidden_positions', lambda *a, **k: [])
    monkeypatch.setattr(execution, '_ensure_protective_orders_present', lambda *a, **k: None)
    monkeypatch.setattr(execution.journal, 'resolve_close', lambda *a, **k: True)


def _setup(monkeypatch, ex_cls=Ex):
    ex = ex_cls(monkeypatch, live_be)
    s = _open_sig(LIVE, SYM)
    s['entry_time'] = (trades.utcnow() - timedelta(hours=trades.MAX_HOLD + 1)).isoformat()      # the 48 h deadline has passed
    ex.add(SYM, 10.0, orders=[f"{s['id']}-TP2"], algos=[f"{s['id']}-SL"])
    s['live_sl_client_algo_id'] = f"{s['id']}-SL"
    return ex, s, {'open': [s], 'closed': []}


def _closes(sent):
    return [m for m in sent if '🏁' in m]


def test_success_one_close_message_only(monkeypatch, sent, sleeps):
    ex, s, st = _setup(monkeypatch)
    execution.on_bot_event(st, s, {'kind': 'time'}, LIVE)                    # the bot's own 48 h market close
    for _ in range(3):                                                       # the stream-triggered and the hourly reconcile passes
        execution.reconcile(st, LIVE)
    assert s['live_status'] == 'closed' and len(_closes(sent)) == 1
    assert len(ex.closes()) == 1


class RaceEx(Ex):
    """The close fills, but the verification read right after it still shows the old size (a lagging read): the second attempt then gets -2022 (reduceOnly on a flat position)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.stale_left, self.old = 0, 0.0

    def _new_order(self, symbol, side, order_type, quantity=None, reduce_only=None, **k):
        if self.pos.get(symbol, 0.0) == 0.0:
            raise live_be.BinanceAPIError(-2022, 'ReduceOnly Order is rejected.')
        self.old = self.pos[symbol]
        out = super()._new_order(symbol, side, order_type, quantity=quantity, reduce_only=reduce_only, **k)
        self.stale_left = 1
        return out

    def _position_risk(self, symbol=None):
        if self.stale_left and self.pos.get(symbol, 0.0) == 0.0:
            self.stale_left -= 1
            self.reads.append(symbol)
            return [{'symbol': symbol, 'position_amt': self.old, 'entry_price': 100.0, 'mark_price': 101.0, 'unrealized_pnl': 1.5}]
        return super()._position_risk(symbol)


def test_minus_2022_after_a_successful_close_still_gives_exactly_one_close_message(monkeypatch, sent, sleeps, caplog):
    ex, s, st = _setup(monkeypatch, RaceEx)
    execution.on_bot_event(st, s, {'kind': 'time'}, LIVE)
    assert any('-2022' in r.getMessage() for r in caplog.records)           # the retry really hit the "already flat" rejection
    for _ in range(3):
        execution.reconcile(st, LIVE)
    assert s['live_status'] == 'closed' and len(_closes(sent)) == 1


def test_a_failed_close_alerts_once_sends_no_close_message_and_the_retry_then_gives_exactly_one(monkeypatch, sent, sleeps):
    ex, s, st = _setup(monkeypatch)
    ex.close_works = False
    execution.on_bot_event(st, s, {'kind': 'time'}, LIVE)
    execution.reconcile(st, LIVE)                                            # the overdue-48h retry also fails
    assert s['live_status'] == 'open' and _closes(sent) == []
    assert sum('مقدرناش نقفل' in m for m in sent) == 1                       # one alert from the 48 h exit; the per-pass retry stays quiet
    assert ex.algos[SYM]                                                      # the SL was never touched
    ex.close_works = True
    for _ in range(3):
        execution.reconcile(st, LIVE)
    assert s['live_status'] == 'closed' and len(_closes(sent)) == 1


def test_a_refused_telegram_send_is_retried_by_the_next_reconcile_and_delivered_once(monkeypatch, sleeps):
    ex, s, st = _setup(monkeypatch)
    monkeypatch.setattr(execution, '_record_exit', lambda *a, **k: '')
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    delivered, attempts = [], []

    def send(text, *a, **k):
        attempts.append(text)
        if len(attempts) <= 2:                                               # Telegram refuses the first two tries
            return None
        delivered.append(text)
        return 7
    monkeypatch.setattr(telegram, 'send', send)
    ex.pos[SYM] = 0.0                                                         # already flat: the finalize path
    execution.reconcile(st, LIVE)
    assert s['live_status'] == 'closed' and delivered == [] and s['live_close_msg_pending']['tries'] == 1      # first send refused, the same pass's retry refused too
    execution.reconcile(st, LIVE)                                            # the next pass: delivered
    execution.reconcile(st, LIVE)
    execution.reconcile(st, LIVE)
    assert len([m for m in delivered if '🏁' in m]) == 1 and 'live_close_msg_pending' not in s


def test_a_message_that_never_gets_through_is_given_up_after_a_bounded_number_of_tries(monkeypatch, sleeps):
    ex, s, st = _setup(monkeypatch)
    monkeypatch.setattr(execution, '_record_exit', lambda *a, **k: '')
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    n = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: n.append(1) and None)
    ex.pos[SYM] = 0.0
    for _ in range(execution.CLOSE_MSG_MAX_TRIES + 5):
        execution.reconcile(st, LIVE)
    assert 'live_close_msg_pending' not in s and len(n) == 1 + execution.CLOSE_MSG_MAX_TRIES
    assert s['live_status'] == 'closed'                                       # the close itself stays recorded


def test_the_testnet_engine_is_unchanged_its_messages_stay_suppressed(monkeypatch, sent, sleeps):
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'off')
    s = _open_sig(execution._TESTNET_CTX, SYM)
    st = {'open': [s], 'closed': []}
    execution._finalize_close(s, SYM, execution._TESTNET_CTX)
    assert 'exec_close_msg_pending' not in s and _closes(sent) == []


# ---- /sendlog: the evidence for "was it sent?" ----
def test_sendlog_lists_rows_filters_by_text_and_shows_refused_sends(monkeypatch, tmp_path):
    import json
    import bot
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    rows = [{'t': '2026-11-26T16:00:05', 'ok': True, 'ref': 'PEPEUSDT-2026112415', 'line': '[LIVE] 🏁 1000PEPEUSDT: الصفقة اتقفلت'},
            {'t': '2026-11-26T16:00:06', 'ok': False, 'ref': 'ABCUSDT-1', 'line': '[LIVE] 🏁 ABCUSDT'},
            {'t': '2026-11-26T16:00:07', 'ok': False, 'ref': None, 'line': 'x', 'suppressed': True}]
    (tmp_path / telegram.SEND_LOG_FILE).write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\nnot json\n', encoding='utf-8')
    allr = bot._sendlog_text([])
    assert '2026-11-26T16:00:05 ✅' in allr and '❌ Telegram رفضها' in allr and 'مكتوم-بقرار' in allr
    only = bot._sendlog_text(['pepe'])
    assert '1000PEPEUSDT' in only and 'ABCUSDT' not in only
    assert 'فاضي' in bot._sendlog_text(['nothing-here'])


def test_sendlog_is_owner_only(monkeypatch):
    import bot
    seen = []
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '555')
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: seen.append(text) or [1])
    bot.handle_message({'text': '/sendlog', 'from': {'id': 999}, 'chat': {'id': 999}})
    assert seen == []
