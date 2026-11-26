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
    bot.STATE['pending_daily_resume'] = {'mode': mode, 'reset_date': (trades.utcnow().date() + timedelta(days=days)).isoformat(), 'attempts': attempts,
                                         'set_at': (trades.utcnow() - timedelta(hours=1)).isoformat()}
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


# ====================================================================== item 2: ownership decides the tracker / manual-close messages
OWNED = ['entering', 'open', 'closed']
NOT_OWNED = [None, 'skipped_limit', 'skipped_daily_loss_limit', 'error']


def _tp2_event():
    return {'kind': 'tp2', 'price': 1.0, 'text': '✅✅ <b>LINKUSDT</b> وصل TP2 +2R\n<b>اقفل 50% دلوقتي</b>، وسيب الباقي لـ TP3.'}


@pytest.mark.parametrize('mode', ['MANUAL', 'CONFIRM', 'AUTO'])
@pytest.mark.parametrize('live_status', OWNED)
def test_a_bot_owned_signal_never_gets_a_tracker_instruction_in_any_mode(monkeypatch, out, mode, live_status):
    bot.STATE['mode'] = mode
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', True)             # even with the AUTO tracker flag ON
    sig = _signal(); sig['live_status'] = live_status
    queue = []
    assert bot._queue_event_once(sig, _tp2_event(), queue) is True         # the announce-once marker is still kept
    assert queue == [] and 'ev:tp2' in sig['announced']


@pytest.mark.parametrize('live_status', NOT_OWNED)
def test_manual_and_confirm_still_show_the_tracker_for_a_signal_the_bot_does_not_own(monkeypatch, out, live_status):
    for mode in ('MANUAL', 'CONFIRM'):
        bot.STATE['mode'] = mode
        sig = _signal(); sig['live_status'] = live_status
        queue = []
        bot._queue_event_once(sig, _tp2_event(), queue)
        assert len(queue) == 1 and 'اقفل 50% دلوقتي' in queue[0]


def test_auto_without_the_tracker_flag_is_unchanged_for_a_not_owned_signal(monkeypatch, out):
    bot.STATE['mode'] = 'AUTO'
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', False)
    sig = _signal(); sig['live_status'] = 'skipped_limit'
    q = []
    bot._queue_event_once(sig, _tp2_event(), q)
    assert q == []
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', True)
    sig2 = _signal(); sig2['live_status'] = 'skipped_limit'
    bot._queue_event_once(sig2, _tp2_event(), q)
    assert len(q) == 1


def _reminder_sig(live_status):
    s = _signal()
    s['user_status'] = 'taken'
    s['live_status'] = live_status
    s['last_known_close'] = 1.0
    return s


@pytest.mark.parametrize('mode', ['MANUAL', 'CONFIRM', 'AUTO'])
def test_the_48h_reminder_never_tells_you_to_close_a_bot_position_by_hand(monkeypatch, out, mode):
    bot.STATE['mode'] = mode
    for live_status, expect in (('open', 'هقفلها تلقائي'), ('entering', None), ('closed', None)):
        out.clear()
        s = _reminder_sig(live_status)
        bot._check_48h_reminder(s)
        assert not any('اقفلها يدوي' in m for m in out)
        assert (len(out) == 1 and expect in out[0]) if expect else out == []


def test_the_48h_reminder_for_a_signal_without_a_bot_position_is_unchanged_in_manual(monkeypatch, out):
    bot.STATE['mode'] = 'MANUAL'
    s = _reminder_sig(None)
    bot._check_48h_reminder(s)
    assert len(out) == 1 and 'اقفلها يدوي' in out[0]
    out.clear()
    s2 = _reminder_sig('skipped_limit')
    bot._check_48h_reminder(s2)
    assert len(out) == 1 and 'اقفلها يدوي' in out[0]


@pytest.mark.parametrize('mode', ['MANUAL', 'CONFIRM', 'AUTO'])
def test_the_outcome_edits_of_the_signal_card_are_off_for_a_bot_owned_signal(monkeypatch, out, mode):
    bot.STATE['mode'] = mode
    edits = []
    monkeypatch.setattr(bot, '_edit_or_retry_later', lambda *a, **k: edits.append(a))
    monkeypatch.setattr(bot, '_resolve_journal_pnl', lambda sig: None)
    sig = _signal(); sig['live_status'] = 'closed'; sig['user_status'] = 'taken'
    sig['user_exit_price'] = 1.0; sig['user_R'] = 0.5
    bot._report_plan_auto_close(sig, 2)
    assert edits == []
    sig2 = _signal(); sig2['live_status'] = None; sig2['user_status'] = 'taken'
    sig2['user_exit_price'] = 1.0; sig2['user_R'] = 0.5
    if mode != 'AUTO':
        bot._report_plan_auto_close(sig2, 2)
        assert len(edits) == 1


# ====================================================================== item 3: one daily report, real numbers, the limit's figure explained
def _live_closed(sym, closed_at, r, usd, user_r=None):
    s = _signal(symbol=sym, base=sym[:-4])
    s.update(live_status='closed', live_closed_at=closed_at, live_realized_R=r, live_realized_pnl_usdt=usd, live_pnl_source='binance', user_status='taken', remaining=0.0,
             exit='SL', last_checked=closed_at, user_closed_at=closed_at, user_R=user_r if user_r is not None else r + 0.05, exit_plan='CURRENT')
    return s


REAL_DAY = [('ARBUSDT', '2026-11-25T00:03:00', -0.77, -0.84), ('UNIUSDT', '2026-11-25T09:22:00', -0.95, -1.03), ('ADAUSDT', '2026-11-25T10:05:00', -0.76, -0.82),
            ('ONDOUSDT', '2026-11-25T11:30:00', -1.08, -1.17), ('LINKUSDT', '2026-11-25T13:31:00', -1.07, -1.15), ('NIGHTUSDT', '2026-11-25T15:01:00', 1.58, 1.72)]


def _st(mode):
    closed = [_live_closed(*r) for r in REAL_DAY]
    return {'open': [], 'closed': closed, 'mode': mode}


@pytest.mark.parametrize('mode', ['MANUAL', 'CONFIRM', 'AUTO'])
def test_a_live_bot_trade_is_in_the_report_once_with_the_real_numbers(monkeypatch, mode):
    monkeypatch.setattr(config, 'TIMEZONE', 'Asia/Dubai')
    st = _st(mode)
    txt = trades.daily_report_text(st, datetime(2026, 11, 25).date(), 'v1')
    assert txt.count('ARBUSDT') == 1 and txt.count('NIGHTUSDT') == 1                       # each trade appears ONCE
    assert '-3.05R' in txt and '-3.29$' in txt                                               # the real live total
    assert '-2.95R' not in txt and '-2.69$' not in txt                                       # the signal-layer estimate is gone for bot trades
    assert 'صفقات قفلتها النهاردة</b>' not in txt                                           # no second 'my closed trades' section for bot trades


def test_the_limit_line_uses_the_utc_day_and_the_same_arithmetic_as_the_limit(monkeypatch):
    st = _st('MANUAL')
    as_of = datetime(2026, 11, 25, 19, 0)
    line = trades._utc_limit_lines(st['closed'], as_of)[0]
    assert '-3.05R' in line and '6 صفقة' in line and f"{config.DAILY_LOSS_LIMIT_R:g}R" in line and '2026-11-25' in line
    assert round(execution.live_daily_realized_R(st, as_of=as_of), 2) == -3.05                # identical to what the limit sums
    assert trades._utc_limit_lines([], as_of) == []


def test_the_limit_message_says_what_it_summed_and_matches_the_running_total():
    """11-25 15:37 Dubai: 4 trades had closed (-3.56R) - the number in the message was right AT THAT MOMENT; it now says so, with the count."""
    four = [_live_closed(*r) for r in REAL_DAY[:4]]
    now_before = datetime(2026, 11, 25, 11, 37)
    st = {'open': [], 'closed': four}
    assert round(execution.live_daily_realized_R(st, as_of=now_before), 2) == -3.56 and execution.live_daily_trade_count(st, as_of=now_before) == 4
    import unittest.mock as um
    with um.patch.object(trades, 'utcnow', lambda: now_before):
        blocked, reason = execution.live_daily_loss_blocked(st)
    assert blocked and '-3.56R' in reason and '4 صفقة' in reason and 'يوم UTC' in reason


def test_an_open_bot_trade_is_listed_once_with_its_real_unrealised_pnl(monkeypatch):
    monkeypatch.setattr(config, 'TIMEZONE', 'Asia/Dubai')
    s = _signal(symbol='PEPEUSDT', base='PEPE'); s.update(live_status='open', live_entry_price=0.0000334, user_status='taken')
    st = {'open': [s], 'closed': [], 'mode': 'MANUAL'}
    txt = trades.daily_report_text(st, datetime(2026, 11, 25).date(), 'v1', live_extra={'upnl': {'PEPEUSDT': 1.22}})
    assert txt.count('PEPEUSDT') == 1 and '+1.22$' in txt


# ====================================================================== item 4: /status shows a trade once, never in e-notation
def _row(sym, pnl, amt=2.0, side='BOTH'):
    return {'symbol': sym, 'position_side': side, 'position_amt': amt, 'entry_price': 3.34e-06, 'mark_price': 3.4e-06, 'liquidation_price': 0.0, 'leverage': 5,
            'margin_type': 'ISOLATED', 'unrealized_pnl': pnl, 'update_time': 1}


def _msg(txt):
    bot.handle_message({'text': txt, 'from': {'id': 555}, 'chat': {'id': 555}})


@pytest.mark.parametrize('mode', ['MANUAL', 'CONFIRM', 'AUTO'])
def test_a_journal_signal_that_is_a_live_bot_position_is_listed_once_without_e_notation(monkeypatch, out, mode):
    bot.STATE['mode'] = mode
    s = _signal(symbol='1000PEPEUSDT', base='1000PEPE', futures='1000PEPEUSDT')
    s.update(user_status='taken', live_status='open', live_entry_price=3.34e-06, live_qty=7500000.0, entry=3.34e-06, sl=3.1e-06, entry_time=trades.utcnow().isoformat())
    bot.STATE['open'], bot.STATE['closed'] = [s], []
    monkeypatch.setattr(bot, '_liq_status_line', lambda: 'liq')
    monkeypatch.setattr(execution.live_be, 'position_risk', lambda symbol=None: [_row('1000PEPEUSDT', 1.22)])
    _msg('/status')
    txt = out[-1]
    assert txt.count('1000PEPEUSDT') == 1 and '+1.22$' in txt                                   # ONCE: the bot line, with its real PnL
    import re
    assert not re.search(r'\d[eE][-+]\d', txt) and '0.00000334' in txt and '7500000' in txt


def test_a_journal_only_signal_is_still_shown(monkeypatch, out):
    bot.STATE['mode'] = 'MANUAL'
    s = _signal(symbol='AAAUSDT', base='AAA')
    s.update(user_status='taken', entry=0.5, sl=0.45, entry_time=trades.utcnow().isoformat())
    bot.STATE['open'], bot.STATE['closed'] = [s], []
    monkeypatch.setattr(bot, '_liq_status_line', lambda: 'liq')
    _msg('/status')
    assert out[-1].count('AAAUSDT') == 1 and 'دخول 0.5' in out[-1]


def test_plain_never_uses_e_notation_and_keeps_the_digits():
    cases = {3.34e-06: '0.00000334', 1e6: '1000000', 100.25: '100.25', 0.5: '0.5', 1234.5678: '1234.6', 0.0000334: '0.0000334', 7.5e6: '7500000', 0: '0'}
    for x, want in cases.items():
        assert trades.plain(x) == want
    assert trades.plain(None) == '؟' and trades.plain(float('nan')) == '؟'


# ====================================================================== item 5: /account unrealised PnL and side labels
import account_sync  # noqa: E402
import binance_account  # noqa: E402


def _acct(monkeypatch, rows, bal_upnl=0.0, rows_fail=False):
    monkeypatch.setattr(binance_account, 'enabled', lambda: True)
    monkeypatch.setattr(binance_account, 'balance', lambda: {'wallet_balance': 300.0, 'available_balance': 250.0, 'unrealized_pnl': bal_upnl})
    monkeypatch.setattr(binance_account, 'position_risk', (lambda: (_ for _ in ()).throw(RuntimeError('429'))) if rows_fail else (lambda: rows))
    return {'live_bot_positions': rows, 'manual_positions': [], 'open': [], 'closed': [], 'binance_matched': {}, 'dual_side_position': False}


def test_the_unrealised_pnl_of_an_isolated_position_is_counted(monkeypatch):
    rows = [_row('1000PEPEUSDT', 1.22), _row('NIGHTUSDT', -0.40, amt=-3.0)]
    txt = account_sync.account_text(_acct(monkeypatch, rows, bal_upnl=0.0))            # crossUnPnl says 0: the isolated positions are not in it
    assert '(الحساب كله): +0.82$' in txt


def test_when_the_rows_cannot_be_read_the_cross_figure_is_labelled_as_such(monkeypatch):
    txt = account_sync.account_text(_acct(monkeypatch, [], bal_upnl=0.0, rows_fail=True))
    assert '(الحساب كله): +0.00$ (cross فقط' in txt


def test_one_way_positions_show_long_or_short_never_both(monkeypatch):
    rows = [_row('1000PEPEUSDT', 1.22, amt=2.0), _row('NIGHTUSDT', -0.4, amt=-3.0), dict(_row('HEDGEUSDT', 0.1, amt=1.0), position_side='SHORT')]
    txt = account_sync.account_text(_acct(monkeypatch, rows))
    assert 'BOTH' not in txt and '1000PEPEUSDT LONG' in txt and 'NIGHTUSDT SHORT' in txt and 'HEDGEUSDT SHORT' in txt
    import re
    assert not re.search(r'\d[eE][-+]\d', txt) and '0.00000334' in txt


# ---- safety review of A7 item 1 (two HIGH findings): each test below failed on the first version ----
def test_a_mode_change_during_the_slow_gate_checks_cancels_the_pending_return(monkeypatch, out):
    """/mode MANUAL or /stop_all while the restart's gate checks run: the pending record must NOT be written afterwards (the operator's veto wins)."""
    gen0 = bot._MODE_GEN['v']

    def slow_gates():
        bot._set_mode('MANUAL')                                   # the operator acts while the network checks run
        return False, 'حد الخسارة اليومي متفعّل: z', True
    monkeypatch.setattr(bot, '_resume_safety_gates', slow_gates)
    resumed, why = bot._try_resume_mode('AUTO', 'deploy', _fresh(), gen0=gen0)
    assert resumed is False and 'اتغير يدوي' in why and 'pending_daily_resume' not in bot.STATE


def test_the_pending_return_is_still_written_when_nothing_changed_meanwhile(monkeypatch, out):
    _gates(monkeypatch, False, 'حد الخسارة اليومي متفعّل: z', True)
    assert bot._try_resume_mode('AUTO', 'deploy', _fresh(), gen0=bot._MODE_GEN['v'])[0] is False and 'pending_daily_resume' in bot.STATE


@pytest.mark.parametrize('reason,kept', [('deploy', True), ('crash', False), (None, False), ('weird', False)])
def test_only_a_planned_deploy_restart_keeps_the_pending_return(reason, kept):
    state = {'mode': 'MANUAL', 'pending_daily_resume': {'mode': 'AUTO', 'reset_date': '2026-11-26', 'attempts': 0, 'set_at': '2026-11-25T12:00:00'}}
    if reason is not None:
        state['_last_shutdown_reason'] = reason
    bot._pop_startup_mode_reset(state)
    assert ('pending_daily_resume' in state) is kept


@pytest.mark.parametrize('bad', [
    {'mode': 'AUTO', 'attempts': 0},                                                                                         # no dates at all (hand-edited)
    {'mode': 'AUTO', 'reset_date': '', 'set_at': '', 'attempts': 0},
    {'mode': 'AUTO', 'reset_date': 'garbage', 'set_at': 'garbage', 'attempts': 0},
])
def test_a_malformed_record_never_resumes(monkeypatch, out, bad):
    _gates(monkeypatch)
    bot.STATE['mode'] = 'MANUAL'
    bot.STATE['pending_daily_resume'] = dict(bad)
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and 'pending_daily_resume' not in bot.STATE and len(out) == 1 and 'اتلغى' in out[0]


def test_a_record_older_than_36_hours_has_lapsed(monkeypatch, out):
    _gates(monkeypatch)
    _pend()
    bot.STATE['pending_daily_resume']['set_at'] = (trades.utcnow() - timedelta(hours=40)).isoformat()
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and 'pending_daily_resume' not in bot.STATE and len(out) == 1 and 'اتلغى' in out[0]


def test_a_reset_date_more_than_a_day_in_the_past_has_lapsed(monkeypatch, out):
    _gates(monkeypatch)
    _pend(days=-3)
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and 'pending_daily_resume' not in bot.STATE


def test_a_record_dated_in_the_future_is_refused(monkeypatch, out):
    _gates(monkeypatch)
    _pend()
    bot.STATE['pending_daily_resume']['set_at'] = (trades.utcnow() + timedelta(hours=5)).isoformat()
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'MANUAL' and 'pending_daily_resume' not in bot.STATE


def test_the_normal_window_still_resumes(monkeypatch, out):
    _gates(monkeypatch)
    _pend()
    bot.STATE['pending_daily_resume']['set_at'] = (trades.utcnow() - timedelta(hours=24)).isoformat()
    bot.maybe_resume_after_daily_limit()
    assert bot.STATE['mode'] == 'AUTO'
