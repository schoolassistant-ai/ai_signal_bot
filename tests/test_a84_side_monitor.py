"""A84: LIVE_SIDE_MONITOR (default off): alert-only per-side rolling mean R of the last 30 / 100 live trades. A partial window never alerts."""
import bot
import config
import sidemon
from test_mode import _capture_telegram


def _t(i, side, r):
    return {'side': side, 'live_realized_R': r, 'live_closed_at': f'2026-12-{1 + i // 24:02d}T{i % 24:02d}:00:00', 'live_status': 'closed'}


def _book(n_short, r_short, n_long=0, r_long=0.5, last30=None):
    rows = [_t(i, 'SHORT', r_short) for i in range(n_short)]
    if last30 is not None and n_short >= 30:
        for k in range(30):
            rows[n_short - 1 - k]['live_realized_R'] = last30
    rows += [_t(1000 + i, 'LONG', r_long) for i in range(n_long)]
    return rows


def test_flag_off_by_default_and_listed():
    assert config.LIVE_SIDE_MONITOR is False and 'LIVE_SIDE_MONITOR' in config.FEATURE_FLAGS


def test_partial_windows_never_alert():
    stats, trig = sidemon.short_alert(_book(29, -1.0))
    assert trig == [] and stats['SHORT'][30] is None and stats['SHORT'][100] is None
    stats, trig = sidemon.short_alert(_book(99, -0.5, last30=0.5))
    assert 100 not in trig and stats['SHORT'][100] is None


def test_last_100_below_zero_fires():
    stats, trig = sidemon.short_alert(_book(100, -0.01))
    assert 100 in trig and abs(stats['SHORT'][100] + 0.01) < 1e-9


def test_last_30_below_minus_030_fires_even_if_100_is_fine():
    stats, trig = sidemon.short_alert(_book(100, 0.4, last30=-0.31))
    assert trig == [30] and stats['SHORT'][100] > 0


def test_exact_thresholds_do_not_fire():
    _, trig = sidemon.short_alert(_book(100, 0.0))
    assert trig == []
    _, trig = sidemon.short_alert(_book(100, 0.5, last30=-0.30))
    assert trig == []


def test_long_side_is_reported_but_never_triggers():
    stats, trig = sidemon.short_alert(_book(100, 0.3, n_long=100, r_long=-1.0))
    assert trig == [] and stats['LONG'][100] == -1.0
    text = sidemon.alert_text(*sidemon.short_alert(_book(100, -0.2, n_long=30, r_long=0.1)))
    assert 'تنبيه فقط' in text and 'مش كفاية صفقات' in text and '<b>' in text


def _tick(monkeypatch, flag, closed):
    monkeypatch.setattr(config, 'LIVE_SIDE_MONITOR', flag)
    monkeypatch.setattr(bot.execution, '_live_closed_trades', lambda st: closed)
    monkeypatch.setattr(bot, '_GUARD_ALERT_AT', {})
    sent, _, _ = _capture_telegram(monkeypatch)
    return sent


def test_tick_flag_off_sends_nothing(monkeypatch):
    sent = _tick(monkeypatch, False, _book(100, -1.0))
    bot._side_monitor_tick()
    assert sent == []


def test_tick_flag_on_alerts_once_a_day_and_changes_nothing(monkeypatch):
    sent = _tick(monkeypatch, True, _book(100, -1.0))
    mode0, paused0 = bot.STATE.get('mode'), bot.STATE.get('paused')
    bot._side_monitor_tick()
    bot._side_monitor_tick()
    assert len(sent) == 1 and 'LIVE_SIDE_MONITOR' in sent[0][0]
    assert bot.STATE.get('mode') == mode0 and bot.STATE.get('paused') == paused0


def test_tick_never_raises(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_SIDE_MONITOR', True)

    def boom(st):
        raise RuntimeError('x')
    monkeypatch.setattr(bot.execution, '_live_closed_trades', boom)
    bot._side_monitor_tick()
