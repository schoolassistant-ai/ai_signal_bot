"""AUDIT v3: graceful SIGTERM handling. bot.SHUTDOWN is a module-level threading.Event set by
bot._handle_sigterm (registered as the real SIGTERM handler only in the `if __name__ ==
'__main__':` block, never by importing bot - so these tests drive it directly instead of sending
a real signal, which would affect the whole test process)."""
import threading
import time

import pytest

import bot
import research


class _StopLoop(Exception):
    pass


def test_handle_sigterm_sets_shutdown_and_flushes_liquidations(monkeypatch):
    calls = []
    monkeypatch.setattr(research, '_persist_liq_agg', lambda force=False: calls.append(force))

    bot._handle_sigterm(15, None)

    assert bot.SHUTDOWN.is_set()
    assert calls == [True]


def test_handle_sigterm_still_sets_shutdown_even_if_the_liquidation_flush_fails(monkeypatch):
    monkeypatch.setattr(research, '_persist_liq_agg', lambda force=False: (_ for _ in ()).throw(RuntimeError('disk full')))

    bot._handle_sigterm(15, None)  # must not raise

    assert bot.SHUTDOWN.is_set()


def test_handle_sigterm_marks_sigterm_received_for_the_next_startups_reason_marker(monkeypatch):
    """_shutdown_cleanup reads this flag to decide whether to tell the NEXT startup this was a
    normal deploy (SIGTERM-driven) rather than a crash."""
    monkeypatch.setattr(research, '_persist_liq_agg', lambda force=False: None)
    assert bot._SIGTERM_RECEIVED['v'] is False

    bot._handle_sigterm(15, None)

    assert bot._SIGTERM_RECEIVED['v'] is True


def test_shutdown_cleanup_tags_the_restart_reason_as_deploy_when_sigterm_was_received(monkeypatch):
    bot._SIGTERM_RECEIVED['v'] = True
    monkeypatch.setattr(bot.instance_lock, 'release', lambda h: None)

    bot._shutdown_cleanup('fake-lock-handle')

    assert bot.STATE['_last_shutdown_reason'] == 'deploy'


def test_shutdown_cleanup_tags_the_restart_reason_as_crash_when_sigterm_was_never_received(monkeypatch):
    bot._SIGTERM_RECEIVED['v'] = False
    monkeypatch.setattr(bot.instance_lock, 'release', lambda h: None)

    bot._shutdown_cleanup('fake-lock-handle')

    assert bot.STATE['_last_shutdown_reason'] == 'crash'


def test_shutdown_cleanup_always_releases_the_instance_lock_even_if_save_fails(monkeypatch):
    released = []
    monkeypatch.setattr(bot.instance_lock, 'release', lambda h: released.append(h))
    monkeypatch.setattr(bot.trades, 'save', lambda st: (_ for _ in ()).throw(OSError('disk full')))

    bot._shutdown_cleanup('fake-lock-handle')  # must not raise

    assert released == ['fake-lock-handle']


def test_interruptible_sleep_returns_promptly_once_shutdown_is_set_mid_sleep():
    """The real bug this guards against: time.sleep() auto-retries through an interrupting signal
    (PEP 475), so a single long sleep() call would NOT wake up early just because a signal
    handler set a flag - only polling in short increments actually notices it promptly."""
    from datetime import timedelta
    target = bot.trades.utcnow() + timedelta(seconds=30)  # would be a long wait if not interrupted

    def trigger_shutdown_shortly():
        time.sleep(0.3)
        bot.SHUTDOWN.set()

    t = threading.Thread(target=trigger_shutdown_shortly)
    t.start()
    t0 = time.time()
    bot._interruptible_sleep_until(target)
    elapsed = time.time() - t0
    t.join()

    assert elapsed < 2.0, 'must notice SHUTDOWN within ~1s, not wait out the full 30s target'


def test_interruptible_sleep_returns_once_the_target_time_is_reached_without_shutdown():
    from datetime import timedelta
    target = bot.trades.utcnow() + timedelta(seconds=0.2)
    t0 = time.time()
    bot._interruptible_sleep_until(target)
    elapsed = time.time() - t0
    assert 0 <= elapsed < 2.0
    assert not bot.SHUTDOWN.is_set()


def test_main_skips_the_scheduling_loop_entirely_when_shutdown_is_already_set(monkeypatch):
    """If SIGTERM arrives during main()'s startup section (before the while loop is even
    reached), the loop's own `while not SHUTDOWN.is_set()` condition must stop it from ever
    calling _run_hourly_cycle() - no need for the time.sleep()-raises-to-escape trick the older
    infinite-loop test uses, since the loop body never runs at all."""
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
    monkeypatch.setattr(bot.execution, 'startup_check', lambda: None)
    monkeypatch.setattr(bot.execution, 'recover_orphaned_entries', lambda st: None)
    monkeypatch.setattr(bot.execution, 'start_user_stream', lambda st: None)
    monkeypatch.delenv('RUN_NOW', raising=False)
    cycle_calls = []
    monkeypatch.setattr(bot, '_run_hourly_cycle', lambda: cycle_calls.append(1))
    # if the loop body were ever reached, time.sleep raising would prove it - it must not be hit
    monkeypatch.setattr(bot.time, 'sleep', lambda s: (_ for _ in ()).throw(_StopLoop()))

    bot.SHUTDOWN.set()

    bot.main()  # must return normally, not raise _StopLoop

    assert cycle_calls == []


def test_main_starts_both_sl_watchdogs_alongside_the_user_streams(monkeypatch):
    """The dedicated SL-retry watchdog (testnet AND live) must be started during the same
    startup section as the user-data streams - it's what keeps a missing SL being retried every
    SL_WATCHDOG_INTERVAL_SECONDS even if that stream never delivers a single event."""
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
    monkeypatch.setattr(bot.execution, 'startup_check', lambda: None)
    monkeypatch.setattr(bot.execution, 'recover_orphaned_entries', lambda st: None)
    monkeypatch.setattr(bot.execution, 'start_user_stream', lambda st: None)
    monkeypatch.delenv('RUN_NOW', raising=False)
    watchdog_calls = []
    monkeypatch.setattr(bot.execution, 'start_sl_watchdog', lambda st: watchdog_calls.append('testnet'))
    monkeypatch.setattr(bot.execution, 'live_start_sl_watchdog', lambda st: watchdog_calls.append('live'))

    bot.SHUTDOWN.set()
    bot.main()

    assert set(watchdog_calls) == {'testnet', 'live'}


def _mock_main_startup_except_telegram(monkeypatch):
    class _NoOpThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    monkeypatch.setattr(bot.threading, 'Thread', _NoOpThread)
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: [])
    monkeypatch.setattr(bot.research, 'start_liquidation_stream', lambda: None)
    monkeypatch.setattr(bot.account_sync, 'warn_if_live_key_is_not_read_only', lambda: None)
    monkeypatch.setattr(bot.account_sync, 'start_user_stream', lambda st: None)
    monkeypatch.setattr(bot.execution, 'startup_check', lambda: None)
    monkeypatch.setattr(bot.execution, 'recover_orphaned_entries', lambda st: None)
    monkeypatch.setattr(bot.execution, 'start_user_stream', lambda st: None)
    monkeypatch.setattr(bot.execution, 'start_sl_watchdog', lambda st: None)
    monkeypatch.setattr(bot.execution, 'live_start_sl_watchdog', lambda st: None)
    monkeypatch.delenv('RUN_NOW', raising=False)
    monkeypatch.setattr(bot.config, 'MAX_OPEN', 5)
    monkeypatch.setattr(bot.config, 'MAX_OPEN_LIVE', 3)
    monkeypatch.setattr(bot.config, 'MAX_OPEN_TESTNET', 5)
    monkeypatch.setattr(bot.config, 'ACCOUNT_BALANCE', 260.0)


def test_main_startup_message_shows_the_real_balance_not_the_env_placeholder(monkeypatch):
    """Real gap: the startup message showed the env ACCOUNT_BALANCE placeholder (260$) even
    while account_sync had a real Binance balance available (267.50$) - must show the REAL
    balance with a label naming its source, plus all three MAX_OPEN variants clearly (manual/
    live/testnet are three separate caps, easily confused)."""
    _mock_main_startup_except_telegram(monkeypatch)
    monkeypatch.setattr(bot.account_sync, 'get_balance_for_sizing', lambda: (267.5, 'binance'))
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.SHUTDOWN.set()
    bot.main()

    startup = next(t for t in sent if 'بوت الإشارات اشتغل' in t)
    assert '267.50' in startup and '260' not in startup
    assert 'Binance' in startup
    assert 'يدوي' in startup and 'تلقائي حقيقي' in startup and 'testnet' not in startup
    assert '5' in startup and '3' in startup


def test_main_startup_message_labels_the_env_fallback_when_real_balance_is_unavailable(monkeypatch):
    _mock_main_startup_except_telegram(monkeypatch)
    monkeypatch.setattr(bot.account_sync, 'get_balance_for_sizing', lambda: (260.0, 'env'))
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.SHUTDOWN.set()
    bot.main()

    startup = next(t for t in sent if 'بوت الإشارات اشتغل' in t)
    assert '260.00' in startup
    assert 'ACCOUNT_BALANCE' in startup


def test_sigterm_mid_cycle_lets_the_current_cycle_finish_then_stops_the_loop_without_a_second_one(monkeypatch):
    """SIGTERM arriving WHILE a cycle is running must never abort it partway - the current step
    finishes naturally, and only THEN does the loop notice SHUTDOWN and stop (no second cycle)."""
    class _NoOpThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    monkeypatch.setattr(bot.threading, 'Thread', _NoOpThread)
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: [])
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setattr(bot.research, 'start_liquidation_stream', lambda: None)
    monkeypatch.setattr(bot.research, '_persist_liq_agg', lambda force=False: None)
    monkeypatch.setattr(bot.account_sync, 'warn_if_live_key_is_not_read_only', lambda: None)
    monkeypatch.setattr(bot.account_sync, 'start_user_stream', lambda st: None)
    monkeypatch.setattr(bot.execution, 'startup_check', lambda: None)
    monkeypatch.setattr(bot.execution, 'recover_orphaned_entries', lambda st: None)
    monkeypatch.setattr(bot.execution, 'start_user_stream', lambda st: None)
    monkeypatch.delenv('RUN_NOW', raising=False)
    monkeypatch.setattr(bot, 'maybe_retrain', lambda: None)
    monkeypatch.setattr(bot, 'maybe_send_daily_report', lambda: None)
    monkeypatch.setattr(bot, '_interruptible_sleep_until', lambda target: None)  # no real wait needed

    cycle_calls = []

    def fake_cycle():
        cycle_calls.append(1)
        bot._handle_sigterm(15, None)  # simulate SIGTERM landing mid-cycle, not before or after
        cycle_calls.append('finished')  # proves the cycle ran to completion, not aborted
    monkeypatch.setattr(bot, '_run_hourly_cycle', fake_cycle)

    bot.main()  # must return normally after exactly one full cycle

    assert cycle_calls == [1, 'finished']
