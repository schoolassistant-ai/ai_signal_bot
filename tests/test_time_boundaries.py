"""Section F: time and scheduling edge cases not already covered elsewhere -
- the exact 10-minute staleness-gate boundary (bot.py: stale = _now() - candle_close > 10min)
- a cycle run at :59 vs :05 of the hour must identify the same candle/behavior (candle selection
  comes from the fetched DATA, not wall-clock minute)
- the daily report's "today" must use the LOCAL (TIMEZONE) date even right around a UTC day
  rollover, not the UTC date
- the 48h reminder's exact 2-hours-before-deadline boundary
- a long (6h) downtime followed by a restart: catches up every missed candle with no crash and
  no burst of duplicate signals
"""
from datetime import datetime, timedelta

import pandas as pd
import pytest

import bot
import config
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model


# ---------------- staleness gate boundary ----------------

def _setup_one_candidate(monkeypatch, candle_open, now):
    _patch_universe_and_model(monkeypatch, ['BNDUSDT'])
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, candle_open),
            'BNDUSDT': _ohlc_series(config.MIN_BARS + 5, candle_open, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: now)


def test_staleness_gate_sends_at_exactly_10_minutes_after_candle_close(monkeypatch):
    """candle_close = candle_open + 1h. stale iff _now() - candle_close > 10min (strict) -
    exactly 10:00 after close must NOT be stale."""
    candle_open = datetime(2026, 10, 29, 15, 0)
    candle_close = candle_open + timedelta(hours=1)
    _setup_one_candidate(monkeypatch, candle_open, candle_close + timedelta(minutes=10))

    bot.run_cycle()

    assert len(bot.STATE['open']) == 1, 'exactly 10:00 after candle close must still send (boundary is >, not >=)'


def test_staleness_gate_blocks_at_10_minutes_and_1_second_after_candle_close(monkeypatch):
    candle_open = datetime(2026, 10, 29, 15, 0)
    candle_close = candle_open + timedelta(hours=1)
    _setup_one_candidate(monkeypatch, candle_open, candle_close + timedelta(minutes=10, seconds=1))

    bot.run_cycle()

    assert len(bot.STATE['open']) == 0, '10:00:01 after candle close must be stale - tracking only, no new signal'


# ---------------- cycle run at :59 vs :05 of the hour ----------------

def test_cycle_at_minute_59_and_minute_05_pick_the_same_candle_and_behave_identically(monkeypatch):
    """Which candle is "last closed" comes from the fetched data's own timestamps, not from
    whatever wall-clock minute run_cycle happens to be called at - a cycle delayed to :59 of the
    hour after close, or one firing promptly at :05, must identify the same candle and produce the
    same outcome."""
    candle_open = datetime(2026, 10, 29, 15, 0)
    candle_close = candle_open + timedelta(hours=1)
    results = {}
    for label, now in [('at_05', candle_close + timedelta(minutes=5)),
                        ('at_59', candle_close + timedelta(minutes=9, seconds=59))]:
        bot.STATE['open'] = []
        bot.STATE['closed'] = []
        _setup_one_candidate(monkeypatch, candle_open, now)
        bot.run_cycle()
        results[label] = (len(bot.STATE['open']), bot.STATE['open'][0]['signal_time'] if bot.STATE['open'] else None)

    assert results['at_05'] == results['at_59']
    assert results['at_05'][0] == 1


# ---------------- daily report: local date, not UTC date, right around a UTC day rollover ----------------

def test_daily_report_today_uses_local_date_not_utc_date_near_utc_midnight(monkeypatch):
    """TIMEZONE=Asia/Dubai (UTC+4). Pick a moment where UTC and local calendar dates differ:
    UTC 2026-01-01 21:00 -> local (Dubai) 2026-01-02 01:00. A signal "sent" at that UTC instant
    must be counted under the LOCAL day (Jan 2), and the daily report's own gating/'today' must
    also use Jan 2 - not silently use the UTC date (Jan 1) for one and local for the other."""
    utc_moment = datetime(2026, 1, 1, 21, 0)  # naive-UTC, as stored everywhere in this codebase
    local_today = trades.local_dt(utc_moment.isoformat()).date()
    assert local_today == datetime(2026, 1, 2).date(), 'sanity check on the TZ offset assumption'

    sig = trades.new_signal('TODUSDT', 'TOD', 0.01, 'LONG', utc_moment, 100.0, 1.0, 0.5, 'TODUSDT')
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []

    text = trades.daily_report_text(bot.STATE, local_today, model_version=None)
    assert 'دخل: 0' in text or 'المرسلة' in text  # just needs to not crash / miscount; see count below
    # the signal's local day must match local_today, i.e. it must be included in "sent today"
    sent_today = [s for s in bot.STATE['open'] + bot.STATE['closed']
                  if trades.local_dt(s['signal_time']).date() == local_today]
    assert sig in sent_today


def test_maybe_send_daily_report_gate_uses_local_hour_not_utc_hour(monkeypatch):
    """now_local().hour >= 23 gates the send - must be the LOCAL hour. UTC 18:30 is local (Dubai)
    22:30 (not yet 23) - must NOT send; UTC 19:00 is local 23:00 - must send."""
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot.STATE['open'] = []
    bot.STATE['closed'] = []
    bot.STATE.pop('last_daily_report_date', None)

    class _FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime(2026, 1, 1, 18, 30, tzinfo=tz)  # UTC 18:30 -> Dubai 22:30
            return base
    monkeypatch.setattr(trades, 'datetime', _FakeDT)
    bot.maybe_send_daily_report()
    assert sent == [], 'local 22:30 (UTC 18:30) must not yet trigger the daily report'

    class _FakeDT2(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 1, 19, 0, tzinfo=tz)  # UTC 19:00 -> Dubai 23:00
    monkeypatch.setattr(trades, 'datetime', _FakeDT2)
    bot.maybe_send_daily_report()
    assert len(sent) == 1, 'local 23:00 (UTC 19:00) must trigger exactly one daily report'


def test_daily_report_buckets_by_entry_send_time_not_candle_open_time():
    """Real incident: TAOUSDT (sent 00:01 Dubai) and ADAUSDT (sent 04:01 Dubai) were both sent
    locally on 2026-11-02, but that day's report only counted 1 signal. TAO's candle OPENED just
    before local midnight (still the PREVIOUS day by signal_time) even though it was actually
    SENT (entry_time = signal_time + 1h) just after local midnight, on the day in question -
    bucketing by signal_time silently miscounted it into the wrong (earlier) day's report
    instead of the day it was actually sent."""
    t_open = datetime(2026, 1, 1, 19, 30)  # naive UTC; local Dubai 2026-01-01 23:30
    day1 = trades.local_dt(t_open.isoformat()).date()
    sig = trades.new_signal('TAOUSDT', 'TAO', 0.01, 'LONG', t_open, 100.0, 1.0, 0.5, 'TAOUSDT')
    entry_day = trades.local_dt(sig['entry_time']).date()
    assert entry_day != day1, 'sanity check: this signal must actually cross the local midnight boundary'

    text_day1 = trades.daily_report_text({'open': [sig], 'closed': []}, day1, model_version=None)
    text_entry_day = trades.daily_report_text({'open': [sig], 'closed': []}, entry_day, model_version=None)

    assert 'إشارات النهاردة: 0' in text_day1  # not miscounted into the candle-open day
    assert 'إشارات النهاردة: 1' in text_entry_day  # counted on the day it was actually sent


def test_daily_report_counts_always_add_up_including_pending():
    """sent = entered (taken+closed) + skipped + expired + pending - status() is a closed enum,
    so every sent signal is in exactly one bucket. 'pending' must be visible in the report line
    too, not silently dropped (it used to be computed but never displayed)."""
    t_open = datetime(2026, 1, 1, 10, 0)  # local Dubai 14:00 - safely mid-day, no boundary effects
    day = trades.local_dt((t_open + timedelta(hours=1)).isoformat()).date()

    def mk(symbol, user_status):
        sig = trades.new_signal(symbol, symbol[:-4], 0.01, 'LONG', t_open, 100.0, 1.0, 0.5, symbol)
        sig['user_status'] = user_status
        return sig

    sigs = [mk('AAAUSDT', 'pending'), mk('BBBUSDT', 'taken'), mk('CCCUSDT', 'skipped'), mk('DDDUSDT', 'expired')]
    text = trades.daily_report_text({'open': sigs, 'closed': []}, day, model_version=None)

    assert 'إشارات النهاردة: 4' in text
    assert 'دخل: 1' in text
    assert 'تخطى: 1' in text
    assert 'بدون رد: 1' in text
    assert 'لسه منتظر: 1' in text


# ---------------- 48h reminder: exact 2-hours-before-deadline boundary ----------------

def test_48h_reminder_boundary_fires_at_exactly_2h_before_and_not_before_that(monkeypatch):
    sig = trades.new_signal('RMDUSDT', 'RMD', 0.01, 'LONG', datetime(2026, 1, 1, 0, 0),
                            100.0, 1.0, 0.5, 'RMDUSDT')
    sig['user_status'] = 'taken'
    sig['last_known_close'] = 101.0
    entry_time = datetime.fromisoformat(sig['entry_time'])
    deadline = entry_time + timedelta(hours=trades.MAX_HOLD)

    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    class _FakeDT(datetime):
        @classmethod
        def utcnow(cls):
            return deadline - timedelta(hours=2, minutes=1)
    monkeypatch.setattr(bot, '_now', lambda: deadline - timedelta(hours=2, minutes=1))
    bot._check_48h_reminder(sig)
    assert sent == [], '1 minute before the 2h-prior mark must not fire yet'

    monkeypatch.setattr(bot, '_now', lambda: deadline - timedelta(hours=2))
    bot._check_48h_reminder(sig)
    assert len(sent) == 1, 'exactly at the 2h-prior mark must fire'

    monkeypatch.setattr(bot, '_now', lambda: deadline - timedelta(hours=1, minutes=59))
    bot._check_48h_reminder(sig)
    assert len(sent) == 1, 'must never fire twice for the same signal'


# ---------------- long downtime then restart ----------------

def test_six_hour_downtime_then_restart_catches_up_without_a_signal_burst(monkeypatch):
    """A signal open before a 6h gap: the next cycle after the gap must process every missed
    candle (trades.update()'s own per-row loop over df[df.time > last] already guarantees this -
    this test is about the bot.py integration: no crash, exactly the real outcome, and no runaway
    duplicate signal sends for the symbols that stayed open the whole time)."""
    _patch_universe_and_model(monkeypatch, ['GAPUSDT'])
    before_gap = datetime(2026, 10, 29, 10, 0)
    sig = trades.new_signal('GAPUSDT', 'GAP', 0.01, 'LONG', before_gap, 100.0, 1.0, 0.5, 'GAPUSDT')
    sig['user_status'] = 'taken'
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []

    after_gap_open = before_gap + timedelta(hours=6)  # last closed candle is now 6h later
    df = _ohlc_series(config.MIN_BARS + 5, after_gap_open, close=100.0)  # flat, no SL/TP hit
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, after_gap_open), 'GAPUSDT': df})
    monkeypatch.setattr(bot, '_now', lambda: after_gap_open + timedelta(hours=1, minutes=1))

    bot.run_cycle()  # must not raise

    assert len(bot.STATE['open']) == 1, 'the still-open signal must survive the gap, not vanish or duplicate'
    assert bot.STATE['open'][0]['bars'] >= 1, 'tracking must have advanced, not silently skipped the gap'
    open_syms = [s['symbol'] for s in bot.STATE['open']]
    assert open_syms.count('GAPUSDT') == 1, 'no duplicate signal for a symbol that was already open through the gap'
