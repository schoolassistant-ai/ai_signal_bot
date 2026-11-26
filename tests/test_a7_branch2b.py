"""A7 / Branch 2b: (1) the daily-limit auto-resume after a restart, (2) ownership decides tracker / manual-close messages, (3) one daily report with real numbers, (4) /status shows a trade once
and no e-notation, (5) /account's unrealised PnL and side labels, (6) cheap restarts. No network: exchange calls and Telegram are fakes."""
import inspect
from datetime import datetime, timedelta

import pytest

import bot
import config
import execution
import telegram
import trades
from test_execution import _setup, _signal  # noqa: F401


@pytest.fixture(autouse=True)
def _clean():
    bot.STATE.pop('pending_daily_resume', None)
    yield
    bot.STATE.pop('pending_daily_resume', None)


@pytest.fixture
def out(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text) or [1])
    monkeypatch.setattr(bot, '_safe_save', lambda: True)
    return sent


# ====================================================================== item 1: daily limit + restart
def _gates(monkeypatch, ok=True, why=None, daily_only=False):
    monkeypatch.setattr(bot, '_resume_safety_gates', lambda: (ok, why, daily_only))


def _fresh():
    return (trades.utcnow() - timedelta(seconds=20)).isoformat()


def test_a_restart_refused_only_by_the_daily_limit_remembers_the_mode_and_promises_the_return(monkeypatch, out):
    _gates(monkeypatch, False, 'حد الخسارة اليومي متفعّل: -3.56R', True)
    resumed, why = bot._try_resume_mode('AUTO', 'deploy', _fresh())
    assert resumed is False and 'تلقائي بعد 00:00 UTC' in why and 'حد الخسارة اليومي متفعّل' in why
    p = bot.STATE['pending_daily_resume']
    assert p['mode'] == 'AUTO' and p['reset_date'] == (trades.utcnow().date() + timedelta(days=1)).isoformat() and p['attempts'] == 0


def test_any_other_refusal_remembers_nothing(monkeypatch, out):
    _gates(monkeypatch, False, 'حد أمان متفعّل: equity', False)
    assert bot._try_resume_mode('AUTO', 'deploy', _fresh())[0] is False
    assert 'pending_daily_resume' not in bot.STATE


def test_with_the_flag_off_the_old_behaviour_stays(monkeypatch, out):
    monkeypatch.setattr(config, 'DAILY_LIMIT_AUTO_RESUME', False)
    _gates(monkeypatch, False, 'حد الخسارة اليومي متفعّل: x', True)
    assert bot._try_resume_mode('AUTO', 'deploy', _fresh()) == (False, 'حد الخسارة اليومي متفعّل: x') and 'pending_daily_resume' not in bot.STATE


def _pend(mode='AUTO', days=0, attempts=0):
    bot.STATE['pending_daily_resume'] = {'mode': mode, 'reset_date': (trades.utcnow().date() + timedelta(days=days)).isoformat(), 'attempts': attempts, 'set_at': 'x'}
    bot.STATE['mode'] = 'MANUAL'


def test_before_the_reset_nothing_happens(monkeypatch, out):
    _gates(monkeypatch)
    _pend(days=1)
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and out == [] and 'pending_daily_resume' in bot.STATE


def test_after_the_reset_every_gate_passes_the_mode_returns_with_one_message(monkeypatch, out):
    _gates(monkeypatch)
    _pend(days=0)
    gen = bot._MODE_GEN['v']
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'AUTO' and 'pending_daily_resume' not in bot.STATE and bot._MODE_GEN['v'] == gen + 1
    assert len(out) == 1 and 'اتصفّر' in out[0] and 'تلقائي' in out[0]
    bot.maybe_resume_after_daily_limit()                                              # nothing pending any more: no second message, no change
    assert len(out) == 1 and bot.STATE['mode'] == 'AUTO'


def test_confirm_mode_comes_back_as_confirm(monkeypatch, out):
    _gates(monkeypatch)
    _pend(mode='CONFIRM')
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'CONFIRM'


def test_a_refused_gate_keeps_manual_says_why_and_retries_then_gives_up(monkeypatch, out):
    _gates(monkeypatch, False, 'حد أمان متفعّل: equity', False)
    _pend()
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and bot.STATE['pending_daily_resume']['attempts'] == 1 and len(out) == 1 and 'equity' in out[0] and 'هنحاول تاني' in out[0]
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['pending_daily_resume']['attempts'] == 2 and len(out) == 1                  # a retry is silent
    bot.maybe_resume_after_daily_limit()
    assert 'pending_daily_resume' not in bot.STATE and bot.STATE['mode'] == 'MANUAL' and len(out) == 2 and '/mode' in out[1]


def test_the_daily_limit_still_active_at_the_reset_blocks_the_return(monkeypatch, out):
    """E.g. the UTC day has not really rolled over for the limit's own sums: the daily gate refuses again, the mode stays MANUAL."""
    _gates(monkeypatch, False, 'حد الخسارة اليومي متفعّل: y', True)
    _pend()
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and bot.STATE['pending_daily_resume']['attempts'] == 1


def test_an_operator_mode_change_cancels_the_pending_return(monkeypatch, out):
    _gates(monkeypatch)
    _pend()
    bot._set_mode('MANUAL')                                                           # /mode MANUAL, /stop_all, a risk stop: all go through _set_mode
    assert 'pending_daily_resume' not in bot.STATE
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and out == []


def test_a_mode_the_operator_already_set_is_never_overwritten(monkeypatch, out):
    _gates(monkeypatch)
    _pend()
    bot.STATE['mode'] = 'CONFIRM'                                                     # Ahmed already switched it by hand
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'CONFIRM' and 'pending_daily_resume' not in bot.STATE and out == []


def test_a_change_during_the_gate_checks_wins(monkeypatch, out):
    _pend()

    def slow_gates():
        bot._set_mode('MANUAL')                                                       # the operator acts while the (slow) checks run
        bot.STATE['pending_daily_resume'] = {'mode': 'AUTO', 'reset_date': '2000-01-01', 'attempts': 0}
        return True, None, False
    monkeypatch.setattr(bot, '_resume_safety_gates', slow_gates)
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and out == []


def test_with_the_flag_off_a_stale_pending_is_dropped_not_applied(monkeypatch, out):
    monkeypatch.setattr(config, 'DAILY_LIMIT_AUTO_RESUME', False)
    _gates(monkeypatch)
    _pend()
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and 'pending_daily_resume' not in bot.STATE


def test_the_hook_runs_before_the_cycle_so_the_midnight_candle_can_trade():
    src = inspect.getsource(bot._run_hourly_cycle)
    assert src.index('maybe_resume_after_daily_limit()') < src.index('degraded = run_cycle()')


def test_the_real_gates_are_the_same_ones_the_restart_uses(monkeypatch):
    """_resume_safety_gates is the single implementation behind the planned-restart resume AND the daily-reset resume."""
    assert 'daily_loss_blocked' in inspect.getsource(bot._resume_safety_gates) and '_resume_safety_gates()' in inspect.getsource(bot._try_resume_mode)
    assert '_resume_safety_gates()' in inspect.getsource(bot.maybe_resume_after_daily_limit)


def test_no_restart_path_today_the_mode_stays_and_entries_resume_after_utc_midnight():
    """How it works WITHOUT a restart (documented by a test): the daily limit never changes the mode; it only skips new live entries while the UTC-day sum of live_realized_R is
    <= -DAILY_LOSS_LIMIT_R, and the sum counts only trades closed on the CURRENT UTC date, so at 00:00 UTC it is 0 again."""
    now = datetime(2026, 11, 25, 11, 37)
    s = _signal(); s.update(live_status='closed', live_closed_at=(now - timedelta(hours=1)).isoformat(), live_realized_R=-3.56)
    st = {'open': [], 'closed': [s]}
    assert execution.live_daily_realized_R(st, as_of=now) == -3.56 and execution.live_daily_realized_R(st, as_of=datetime(2026, 11, 26, 0, 1)) == 0.0
