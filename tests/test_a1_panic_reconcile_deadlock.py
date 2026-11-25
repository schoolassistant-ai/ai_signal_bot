"""A1 review finding: panic runs under trades.LOCK (a plain Lock) and its post-close reconcile reaches _finalize_close, which takes trades.LOCK again. Unstubbed reconcile."""
import threading

import pytest

import bot
import config
import execution
import telegram
import trades
from test_a1_safety import Ex, _open_sig, LIVE  # noqa: F401
from test_execution import _setup  # noqa: F401


@pytest.mark.parametrize('extended', [False, True])
def test_stop_all_does_not_deadlock_in_its_own_post_close_reconcile(monkeypatch, extended):
    monkeypatch.setattr(config, 'PANIC_EXTENDED', extended)
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setattr(execution, '_record_exit', lambda *a, **k: '')
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    monkeypatch.setattr(bot, '_set_mode', lambda m: None)
    monkeypatch.setattr(execution.live_be, 'enabled', lambda: True)
    ex = Ex(monkeypatch, execution.live_be)
    s = _open_sig(LIVE)
    ex.add('AAAUSDT', 2.0, orders=[f"{s['id']}-TP2"], algos=[f"{s['id']}-SL"])
    monkeypatch.setitem(bot.STATE, 'open', [s])
    monkeypatch.setitem(bot.STATE, 'closed', [])
    out = {}
    t = threading.Thread(target=lambda: out.setdefault('r', bot._run_panic(execution.live_panic, set_manual=True)), daemon=True)
    t.start()
    t.join(10)
    alive = t.is_alive()
    if alive and trades.LOCK.locked():
        trades.LOCK.release()          # free the test process
    assert not alive, 'DEADLOCK: panic holds trades.LOCK and its reconcile -> _finalize_close takes it again'
    assert s['live_status'] == 'closed'
