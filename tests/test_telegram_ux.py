"""Telegram UX additions: 48h close reminder, daily report, copy-friendly <code> numbers,
/pause and /resume, /model, and the performance guard that auto-pauses new signals on a losing
streak. None of this touches features.py, train.py, model.py, models/, signal ranking, or the
SL/TP/48h math - only Telegram/bookkeeping layered on top of what the bot already decided.
Pure DRY_RUN (conftest.py sets it), no real Telegram or Binance calls."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import bot
import config
import trades


def make_sig(sym, side='LONG', entry=100.0, atr=1.0, t0=None, model_version=None):
    t0 = t0 or (datetime.utcnow() - timedelta(hours=3))
    sig = trades.new_signal(sym, sym.replace('USDT', ''), 0.01, side, t0, entry, atr, 0.5, sym,
                            model_version=model_version or bot.MODEL.model_version)
    sig['message_id'] = 1
    sig['message_text'] = 'entry message'
    bot.STATE['open'].append(sig)
    return sig


def _ohlc_series(n, start, close=100.0):
    times = [start - timedelta(hours=(n - 1 - i)) for i in range(n)]
    return pd.DataFrame({'time': times, 'open': close, 'high': close, 'low': close, 'close': close})


def _patch_universe_and_model(monkeypatch, symbols):
    """Same isolation trick as test_production_bugs.py: fixes the universe and forces every
    symbol to be a strong LONG candidate, so pause/performance-guard gating can be tested without
    depending on the real model/feature pipeline."""
    rows = [{'symbol': s, 'base': s.replace('USDT', ''), 'tick': 0.0001, 'qv': 1e9, 'futures': s}
            for s in symbols]
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: rows)
    monkeypatch.setattr(bot.F, 'btc_frame', lambda df: object())

    def fake_coin_features(df, btc, with_labels=False):
        n = len(df)
        data = {f: np.full(n, 0.5) for f in bot.MODEL.features}
        data['atr'] = np.full(n, 1.0)
        data['time'] = df.time.to_numpy()
        return pd.DataFrame(data)
    monkeypatch.setattr(bot.F, 'coin_features', fake_coin_features)
    monkeypatch.setattr(bot.MODEL, 'predict',
                        lambda X: (np.full(len(X), bot.MODEL.thrL + 10), np.full(len(X), -10.0)))


# ======================================================================================
# 1) 48h close reminder
# ======================================================================================

def test_48h_reminder_fires_two_hours_before_deadline_with_current_price(monkeypatch):
    sig = make_sig('RMDUSDT')
    sig['user_status'] = 'taken'
    sig['last_known_close'] = 101.0
    deadline = datetime.fromisoformat(sig['entry_time']) + timedelta(hours=trades.MAX_HOLD)
    monkeypatch.setattr(bot, '_now', lambda: deadline - timedelta(hours=2))

    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot._check_48h_reminder(sig)

    assert sig['reminder_48h_sent'] is True
    assert len(sent) == 1
    assert 'RMDUSDT' in sent[0] and 'ساعتين' in sent[0] and '101' in sent[0]


def test_48h_reminder_does_not_fire_early_and_fires_only_once(monkeypatch):
    sig = make_sig('RM2USDT')
    sig['user_status'] = 'taken'
    deadline = datetime.fromisoformat(sig['entry_time']) + timedelta(hours=trades.MAX_HOLD)

    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    monkeypatch.setattr(bot, '_now', lambda: deadline - timedelta(hours=3))  # too early
    bot._check_48h_reminder(sig)
    assert not sent and sig['reminder_48h_sent'] is False

    monkeypatch.setattr(bot, '_now', lambda: deadline - timedelta(hours=1))  # now due
    bot._check_48h_reminder(sig)
    assert len(sent) == 1 and sig['reminder_48h_sent'] is True

    bot._check_48h_reminder(sig)  # a later cycle, same signal - must not repeat
    assert len(sent) == 1


@pytest.mark.parametrize('user_status,remaining', [('pending', 1.0), ('taken', 0.0), ('skipped', 1.0)])
def test_48h_reminder_only_applies_to_an_open_taken_signal(monkeypatch, user_status, remaining):
    sig = make_sig('SKPUSDT')
    sig['user_status'] = user_status
    sig['remaining'] = remaining
    monkeypatch.setattr(bot, '_now', lambda: datetime.utcnow() + timedelta(days=10))  # always "due"
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot._check_48h_reminder(sig)

    assert not sent
    assert sig['reminder_48h_sent'] is False


def test_48h_reminder_fires_inside_a_real_run_cycle(monkeypatch):
    """Integration check that run_cycle() actually wires the reminder into the tracking loop."""
    _patch_universe_and_model(monkeypatch, [])
    t0 = datetime(2026, 10, 29, 0, 0)
    sig = trades.new_signal('RUNUSDT', 'RUN', 0.01, 'LONG', t0 - timedelta(hours=47), 100.0, 1.0, 0.5, 'RUNUSDT')
    sig['user_status'] = 'taken'
    bot.STATE['open'].append(sig)
    deadline = datetime.fromisoformat(sig['entry_time']) + timedelta(hours=trades.MAX_HOLD)
    assert deadline - timedelta(hours=2) <= t0 + timedelta(hours=1)  # sanity: due by this cycle

    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'RUNUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.run_cycle()

    assert any('RUNUSDT' in t and 'ساعتين' in t for t in sent)
    assert sig['reminder_48h_sent'] is True


# ======================================================================================
# 2) daily report
# ======================================================================================

def test_daily_report_text_covers_sent_closed_and_open_taken():
    today = datetime(2026, 10, 30).date()
    today_iso = datetime(2026, 10, 30, 10, 0).isoformat()
    tomorrow_early_utc = datetime(2026, 10, 30, 19, 30).isoformat()  # still "today" in Asia/Dubai (+4)

    taken_open = trades.new_signal('OPNUSDT', 'OPN', 0.01, 'LONG',
                                   datetime(2026, 10, 30, 8, 0), 100.0, 1.0, 0.5, 'OPNUSDT')
    taken_open['signal_time'] = today_iso
    taken_open['user_status'] = 'taken'

    skipped = trades.new_signal('SKPUSDT', 'SKP', 0.01, 'LONG',
                                datetime(2026, 10, 30, 2, 0), 50.0, 1.0, 0.5, 'SKPUSDT')
    skipped['signal_time'] = today_iso
    skipped['user_status'] = 'skipped'

    expired = trades.new_signal('EXPUSDT', 'EXP', 0.01, 'LONG',
                                datetime(2026, 10, 30, 1, 0), 20.0, 1.0, 0.5, 'EXPUSDT')
    expired['signal_time'] = today_iso
    expired['user_status'] = 'expired'

    closed_today = {'symbol': 'CLDUSDT', 'side': 'LONG', 'signal_time': today_iso,
                    'user_status': 'closed', 'user_R': 2.0, 'user_closed_at': tomorrow_early_utc,
                    'last_checked': tomorrow_early_utc}

    old_signal_not_today = trades.new_signal('OLDUSDT', 'OLD', 0.01, 'LONG',
                                             datetime(2026, 10, 20, 0, 0), 10.0, 1.0, 0.5, 'OLDUSDT')

    st = {'open': [taken_open, skipped, expired, old_signal_not_today], 'closed': [closed_today]}
    text = trades.daily_report_text(st, today, 'v1')

    assert 'تقرير يومي' in text and 'v1' in text
    assert 'إشارات النهاردة: 4' in text  # OLDUSDT excluded, the other 4 counted
    assert 'دخل: 2' in text  # OPNUSDT (still taken) + CLDUSDT (taken today, also closed today)
    assert 'تخطى: 1' in text  # SKPUSDT
    assert 'بدون رد: 1' in text  # EXPUSDT
    assert 'CLDUSDT' in text and '+2.00R' in text
    assert 'OPNUSDT' in text  # listed under "currently open taken trades"


def test_daily_report_text_handles_empty_day():
    st = {'open': [], 'closed': []}
    text = trades.daily_report_text(st, datetime(2026, 10, 30).date(), 'v1')
    assert 'إشارات النهاردة: 0' in text
    assert 'مفيش صفقات قفلتها النهاردة' in text
    assert 'مفيش صفقات داخلها دلوقتي' in text


def test_daily_report_counts_closed_trades_user_took_and_exited_as_taken():
    """A signal that was taken and later closed shows status 'closed', not 'taken' - it must
    still count as having been taken in the day's breakdown."""
    sig = trades.new_signal('TKCUSDT', 'TKC', 0.01, 'LONG', datetime(2026, 10, 30, 5, 0),
                            10.0, 1.0, 0.5, 'TKCUSDT')
    sig['signal_time'] = datetime(2026, 10, 30, 10, 0).isoformat()
    sig['user_status'] = 'closed'
    sig['user_R'] = 1.0
    sig['user_closed_at'] = datetime(2026, 10, 30, 12, 0).isoformat()
    st = {'open': [], 'closed': [sig]}

    text = trades.daily_report_text(st, datetime(2026, 10, 30).date(), 'v1')

    assert 'إشارات النهاردة: 1' in text
    assert 'دخل: 1' in text


def test_maybe_send_daily_report_fires_once_per_local_day_at_23h(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    early = datetime(2026, 10, 29, 20, 0, tzinfo=trades.TZ)
    monkeypatch.setattr(trades, 'now_local', lambda: early)
    bot.maybe_send_daily_report()
    assert not sent, 'must not fire before 23:00 local time'

    due = datetime(2026, 10, 29, 23, 5, tzinfo=trades.TZ)
    monkeypatch.setattr(trades, 'now_local', lambda: due)
    bot.maybe_send_daily_report()
    assert len(sent) == 1
    assert bot.STATE.get('last_daily_report_date') == datetime(2026, 10, 29).date().isoformat()

    bot.maybe_send_daily_report()  # same local day, later cycle - must not repeat
    assert len(sent) == 1

    next_day = datetime(2026, 10, 30, 23, 10, tzinfo=trades.TZ)
    monkeypatch.setattr(trades, 'now_local', lambda: next_day)
    bot.maybe_send_daily_report()
    assert len(sent) == 2, 'a new local day must send a fresh report'


# ======================================================================================
# 3) copy-friendly numbers in the signal message
# ======================================================================================

def test_signal_message_wraps_entry_sl_tp_and_qty_in_code_tags():
    sig = trades.new_signal('CPYUSDT', 'CPY', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'CPYUSDT')
    text = trades.signal_message(sig)

    assert text.count('<code>') == 6 and text.count('</code>') == 6  # entry, SL, TP1-3, qty
    for value in (sig['entry'], sig['sl'], sig['tp'][0], sig['tp'][1], sig['tp'][2]):
        d = trades.decimals(sig['tick'], sig['entry'])
        assert f"<code>{trades.fmt(value, d)}</code>" in text
    # everything else (headers, labels, pct) stays unwrapped
    assert '<b>الدخول:</b> <code>' in text
    assert '<b>Stop Loss:</b> <code>' in text


# ======================================================================================
# 4) /pause and /resume
# ======================================================================================

def test_pause_blocks_new_signals_persists_and_resume_restores(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_message({'text': '/pause'})
    assert bot.STATE['paused'] is True
    assert bot.STATE['pause_reason'] == 'manual'
    assert trades.load().get('paused') is True, 'pause must be persisted to disk'

    bot.handle_message({'text': '/resume'})
    assert bot.STATE['paused'] is False
    assert 'pause_reason' not in bot.STATE
    assert trades.load().get('paused') is False


def test_paused_blocks_new_signals_but_tracking_and_reminders_continue(monkeypatch):
    _patch_universe_and_model(monkeypatch, ['NEWUSDT'])
    bot.STATE['paused'] = True
    t0 = datetime(2026, 10, 29, 0, 0)

    existing = trades.new_signal('OLDUSDT', 'OLD', 0.01, 'LONG', t0 - timedelta(hours=1), 100.0, 1.0, 0.5, 'OLDUSDT')
    existing['user_status'] = 'taken'
    bot.STATE['open'].append(existing)

    def make_data(t):
        old_df = _ohlc_series(config.MIN_BARS + 5, t)
        old_df.loc[old_df.index[-1], ['open', 'high', 'low', 'close']] = [100.0, 100.5, 97.0, 97.5]  # SL hit
        return {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t),
                'NEWUSDT': _ohlc_series(config.MIN_BARS + 5, t), 'OLDUSDT': old_df}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: make_data(t0))
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    bot.run_cycle()

    assert all(s['symbol'] != 'NEWUSDT' for s in bot.STATE['open'] + bot.STATE['closed']), \
        'no new signal should be sent while paused'
    closed_old = next(s for s in bot.STATE['closed'] if s['symbol'] == 'OLDUSDT')
    assert closed_old['exit'] == 'SL', 'bot-layer tracking of already-open signals must continue while paused'


def test_status_and_startup_show_pause_banner_with_reason(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.STATE['paused'] = True
    bot.STATE['pause_reason'] = 'guard'
    assert 'ضعف الأداء' in bot._pause_status_text()

    bot.handle_message({'text': '/status'})
    assert 'متوقفة' in sent[-1]

    bot.STATE['pause_reason'] = 'manual'
    assert 'يدوي' in bot._pause_status_text()


def test_status_shows_liquidation_feed_freshness(monkeypatch):
    """AUDIT v3 / Layer 10: the ONLY thing that would have caught the liquidation collector
    silently receiving zero messages for months - the socket itself reported 'connected' the
    whole time, so /status has to surface the data flow directly, not the connection state."""
    import research
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    research._liq_last_message_at['t'] = None
    bot.handle_message({'text': '/status'})
    assert 'liquidations' in sent[-1]
    assert 'لسه مفيش' in sent[-1]

    import time as time_mod
    research._liq_last_message_at['t'] = time_mod.time() - 600  # 10 minutes ago
    sent.clear()
    bot.handle_message({'text': '/status'})
    assert 'liquidations' in sent[-1]
    assert '10' in sent[-1]


# ======================================================================================
# 5) /model
# ======================================================================================

def test_model_command_reports_model_metadata(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_message({'text': '/model'})

    text = sent[0]
    assert bot.MODEL.model_version in text
    assert bot.MODEL.meta['trained_at'] in text
    assert str(len(bot.MODEL.features)) in text
    assert f"{bot.MODEL.thrL:.4f}" in text and f"{bot.MODEL.thrS:.4f}" in text
    assert f"{bot.MODEL.meta['train_rows']:,}" in text
    assert bot.MODEL.dir in text
    assert str(bot.MODEL.age_days) in text


def test_model_command_handles_missing_optional_meta_fields(monkeypatch):
    """The bundled model shipped before 'feature_set'/'coins' existed in meta.json - /model must
    not crash and should show a readable fallback instead."""
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    assert 'feature_set' not in bot.MODEL.meta and 'coins' not in bot.MODEL.meta  # true for this bundled model

    bot.handle_message({'text': '/model'})

    assert 'غير معروف' in sent[0]
    assert 'base' in sent[0]  # feature_set default


# ======================================================================================
# 6) performance guard
# ======================================================================================

def _closed_signal(model_version, realized_R, checked_at):
    return {'symbol': 'XUSDT', 'side': 'LONG', 'model_version': model_version,
            'realized_R': realized_R, 'last_checked': checked_at.isoformat()}


def test_performance_guard_check_requires_a_full_window():
    now = datetime.utcnow()
    closed = [_closed_signal('v1', -1.0, now - timedelta(hours=i)) for i in range(config.PERF_GUARD_WINDOW - 1)]
    st = {'open': [], 'closed': closed}

    should_pause, avg_r, n = trades.performance_guard_check(st, 'v1', config.PERF_GUARD_WINDOW, config.PERF_GUARD_THRESHOLD)

    assert should_pause is False and n == config.PERF_GUARD_WINDOW - 1


def test_performance_guard_check_triggers_below_threshold():
    now = datetime.utcnow()
    closed = [_closed_signal('v1', -0.5, now - timedelta(hours=i)) for i in range(config.PERF_GUARD_WINDOW)]
    st = {'open': [], 'closed': closed}

    should_pause, avg_r, n = trades.performance_guard_check(st, 'v1', config.PERF_GUARD_WINDOW, config.PERF_GUARD_THRESHOLD)

    assert should_pause is True
    assert avg_r == pytest.approx(-0.5)
    assert n == config.PERF_GUARD_WINDOW


def test_performance_guard_check_ignores_other_model_versions_and_old_entries():
    now = datetime.utcnow()
    window = config.PERF_GUARD_WINDOW
    # window-worth of OLD losing trades under a different model_version - must not count
    old_losses = [_closed_signal('v0-old', -5.0, now - timedelta(days=10, hours=i)) for i in range(window)]
    # exactly `window` recent winning trades under the current model
    recent_wins = [_closed_signal('v1', 1.0, now - timedelta(hours=i)) for i in range(window)]
    st = {'open': [], 'closed': old_losses + recent_wins}

    should_pause, avg_r, n = trades.performance_guard_check(st, 'v1', window, config.PERF_GUARD_THRESHOLD)

    assert should_pause is False
    assert avg_r == pytest.approx(1.0)
    assert n == window


def test_performance_guard_check_uses_only_the_most_recent_window():
    now = datetime.utcnow()
    window = config.PERF_GUARD_WINDOW
    # strictly older than every recent_wins entry (no overlap in offsets), so there's no ambiguity
    # about which `window` entries are "most recent".
    older_losses = [_closed_signal('v1', -5.0, now - timedelta(hours=window + 10 + i)) for i in range(window)]
    recent_wins = [_closed_signal('v1', 1.0, now - timedelta(hours=i)) for i in range(window)]
    st = {'open': [], 'closed': older_losses + recent_wins}

    should_pause, avg_r, n = trades.performance_guard_check(st, 'v1', window, config.PERF_GUARD_THRESHOLD)

    assert should_pause is False
    assert avg_r == pytest.approx(1.0), 'only the most recent `window` closes should be averaged'


def test_maybe_check_performance_guard_auto_pauses_and_warns(monkeypatch):
    now = datetime.utcnow()
    window = config.PERF_GUARD_WINDOW
    bot.STATE['closed'] = [_closed_signal(bot.MODEL.model_version, -0.5, now - timedelta(hours=i))
                           for i in range(window)]
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.maybe_check_performance_guard()

    assert bot.STATE['paused'] is True
    assert bot.STATE['pause_reason'] == 'guard'
    assert len(sent) == 1
    assert '-0.500' in sent[0] or '-0.50' in sent[0]
    assert str(window) in sent[0]


def test_maybe_check_performance_guard_does_not_repeat_once_paused(monkeypatch):
    now = datetime.utcnow()
    window = config.PERF_GUARD_WINDOW
    bot.STATE['closed'] = [_closed_signal(bot.MODEL.model_version, -0.5, now - timedelta(hours=i))
                           for i in range(window)]
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.maybe_check_performance_guard()
    bot.maybe_check_performance_guard()  # next cycle, still losing - must not warn again

    assert len(sent) == 1


def test_resume_overrides_the_performance_guard(monkeypatch):
    now = datetime.utcnow()
    window = config.PERF_GUARD_WINDOW
    bot.STATE['closed'] = [_closed_signal(bot.MODEL.model_version, -0.5, now - timedelta(hours=i))
                           for i in range(window)]
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: 1)
    bot.maybe_check_performance_guard()
    assert bot.STATE['paused'] is True and bot.STATE['pause_reason'] == 'guard'

    bot.handle_message({'text': '/resume'})

    assert bot.STATE['paused'] is False
    assert 'pause_reason' not in bot.STATE
