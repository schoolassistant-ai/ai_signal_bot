"""AUDIT v3 / Layer 6: persistence. state.json corruption/missing-file recovery and the disk-
failure alert-dedup fix live in tests/test_failure_injection.py, alongside the pre-existing G-1/
G-2 tests they extend. This file covers the scheduler-thread-vs-Telegram-handler concurrent-write
race: account_sync.sync()/execution.reconcile() each acquire+release trades.LOCK internally for
their own mutations, but the _safe_save() call that used to run right after them, in run_cycle(),
was NOT itself inside a `with trades.LOCK:` block - meaning the Telegram command thread could be
mid-mutation (holding the lock for its own button handling) at the exact moment that save call
serialized STATE to JSON, with nothing excluding the two from interleaving."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import account_sync
import bot
import config
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model


def test_every_trades_save_during_a_cycle_holds_trades_lock(monkeypatch):
    """Drives a real run_cycle() (account_sync.sync/execution.reconcile no-op by default - no
    API keys configured) and records, at the moment trades.save() is actually invoked, whether
    trades.LOCK.locked() is True. Every single call must hold it - this is the general invariant
    that would have caught the account-sync/reconcile save calls running unguarded."""
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    lock_states = []
    real_save = trades.save

    def spying_save(st):
        lock_states.append(trades.LOCK.locked())
        return real_save(st)
    monkeypatch.setattr(trades, 'save', spying_save)

    bot.run_cycle()

    assert len(lock_states) > 0, 'the cycle must have saved at least once (the new signal sent)'
    assert all(lock_states), f'every trades.save() call during a cycle must hold trades.LOCK: {lock_states}'


def test_startup_save_after_recover_orphaned_entries_holds_trades_lock(monkeypatch):
    """Same invariant at startup, right after execution.recover_orphaned_entries() - the Telegram
    command thread is already running by that point in main()."""
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'off')  # startup_check/recover_orphaned no-op
    lock_states = []
    real_save = trades.save

    def spying_save(st):
        lock_states.append(trades.LOCK.locked())
        return real_save(st)
    monkeypatch.setattr(trades, 'save', spying_save)

    class _NoOpThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass
    monkeypatch.setattr(bot.threading, 'Thread', _NoOpThread)
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: [])
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setattr(bot.research, 'start_liquidation_stream', lambda: None)
    monkeypatch.setattr(bot.account_sync, 'warn_if_live_key_is_not_read_only', lambda: None)
    monkeypatch.setattr(bot.account_sync, 'start_user_stream', lambda st: None)
    monkeypatch.setattr(bot.execution, 'start_user_stream', lambda st: None)
    monkeypatch.delenv('RUN_NOW', raising=False)
    bot.SHUTDOWN.set()  # stop right after the startup section - the loop body isn't the point here

    bot.main()

    assert len(lock_states) > 0
    assert all(lock_states), f'the startup save must hold trades.LOCK too: {lock_states}'
