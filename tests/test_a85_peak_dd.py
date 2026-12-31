"""A85: PEAK_DD_ALERT (default off): alert-only peak-drawdown watch. -10 % from the peak, then one more alert per new 2 % step; nothing is paused or changed."""
import json
import os

import pytest

import binance_live_execution as live_be
import bot
import config
import execution
import peakdd


@pytest.fixture(autouse=True)
def _dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    return tmp_path


class Out:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def __call__(self, text):
        self.sent.append(text)
        return 1 if self.ok else None


def _state(tmp_path):
    return json.load(open(os.path.join(str(tmp_path), 'peak_equity.json'), encoding='utf-8'))


def test_flag_off_by_default_and_listed():
    assert config.PEAK_DD_ALERT is False and 'PEAK_DD_ALERT' in config.FEATURE_FLAGS


def test_levels():
    assert [peakdd.level_of(x) for x in (0, 9.99, 10, 11.9, 12, 13.99, 14, 20.5)] == [0.0, 0.0, 10.0, 10.0, 12.0, 12.0, 14.0, 20.0]


def test_first_run_peak_is_max_of_equity_and_baseline_and_no_alert_when_fine(_dir):
    out = Out()
    assert peakdd.tick(320.0, 300.0, out) is None and out.sent == []
    assert _state(_dir)['peak'] == 320.0


def test_alert_at_minus_10_then_one_per_2_percent_step(_dir):
    out = Out()
    peakdd.reset(400.0)
    peakdd.tick(361.0, 300.0, out)                     # -9.75 %: nothing
    assert out.sent == []
    peakdd.tick(359.9, 300.0, out)                     # -10.03 %: first alert
    assert len(out.sent) == 1 and 'بص دلوقتي' in out.sent[0] and 'تنبيه فقط' in out.sent[0] and '255.00$' in out.sent[0]
    peakdd.tick(355.0, 300.0, out)                     # -11.25 %: same level, no repeat
    assert len(out.sent) == 1
    peakdd.tick(351.9, 300.0, out)                     # -12.02 %: next step
    assert len(out.sent) == 2
    peakdd.tick(340.0, 300.0, out)                     # -15 %: level 14 -> one alert, not three
    assert len(out.sent) == 3


def test_new_high_moves_the_peak_and_recovery_rearms(_dir):
    out = Out()
    peakdd.reset(400.0)
    peakdd.tick(350.0, None, out)                      # -12.5 %
    assert len(out.sent) == 1
    peakdd.tick(405.0, None, out)                      # new high
    assert _state(_dir)['peak'] == 405.0 and _state(_dir)['alerted'] == 0.0
    peakdd.tick(360.0, None, out)                      # -11.1 % from the NEW peak: alerts again
    assert len(out.sent) == 2


def test_undelivered_alert_is_retried(_dir):
    out = Out(ok=False)
    peakdd.reset(400.0)
    peakdd.tick(350.0, None, out)
    peakdd.tick(350.0, None, out)
    assert len(out.sent) == 2 and _state(_dir)['alerted'] == 0.0
    out.ok = True
    peakdd.tick(350.0, None, out)
    assert len(out.sent) == 3 and _state(_dir)['alerted'] == 12.0
    peakdd.tick(350.0, None, out)
    assert len(out.sent) == 3


def test_a_restart_keeps_the_peak(_dir):
    peakdd.reset(400.0)
    peakdd.tick(350.0, None, Out())
    again = Out()
    peakdd.tick(349.0, None, again)                    # a "new process": state comes from the file
    assert again.sent == [] and _state(_dir)['peak'] == 400.0


def test_a_withdrawal_moves_the_peak_with_the_baseline(_dir):
    peakdd.reset(400.0)
    peakdd.adjust(-50.0)
    out = Out()
    peakdd.tick(350.0, 250.0, out)                     # the same 50 $ left the wallet: not a drawdown
    assert out.sent == [] and _state(_dir)['peak'] == 350.0


def test_missing_equity_and_garbage_never_raise(_dir):
    out = Out()
    assert peakdd.tick(None, 300.0, out) is None and peakdd.tick(0, 300.0, out) is None
    open(os.path.join(str(_dir), 'peak_equity.json'), 'w').write('not json')
    assert peakdd.tick(350.0, 300.0, out) is None
    peakdd.adjust(5.0)
    peakdd.reset(1.0)


def test_alert_text_shows_the_unchanged_stop_floor(_dir):
    out = Out()
    peakdd.reset(400.0)
    peakdd.tick(350.0, 300.0, out)
    assert f'{300 * (1 - config.EQUITY_STOP_PCT / 100):.2f}$' in out.sent[0]


def test_snapshot_and_transfer_hooks_only_with_the_flag(monkeypatch, _dir):
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(config, 'PEAK_DD_ALERT', False)
    execution.live_snapshot_equity_baseline({}, 'manual_reset')
    assert not os.path.exists(os.path.join(str(_dir), 'peak_equity.json'))
    monkeypatch.setattr(config, 'PEAK_DD_ALERT', True)
    st = {}
    execution.live_snapshot_equity_baseline(st, 'manual_reset')
    assert _state(_dir)['peak'] == 300.0
    st['live_equity_baseline_set_at_ms'] = 1
    monkeypatch.setattr(live_be, 'income_paginated', lambda **k: [{'incomeType': 'TRANSFER', 'income': '-20'}])
    execution.live_adjust_baseline_for_transfers(st)
    assert st['live_equity_baseline'] == 280.0 and _state(_dir)['peak'] == 280.0


def test_risk_check_exposes_the_equity_the_stop_uses(monkeypatch):
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 301.0, 'unrealized_pnl': 1.0})
    assert execution.live_risk_check({'open': [], 'closed': []})['equity'] == 302.0


def test_bot_tick_flag_off_does_nothing_and_on_never_raises(monkeypatch, _dir):
    monkeypatch.setattr(config, 'PEAK_DD_ALERT', False)
    bot._peak_dd_tick({'equity': 1.0})
    assert not os.path.exists(os.path.join(str(_dir), 'peak_equity.json'))
    monkeypatch.setattr(config, 'PEAK_DD_ALERT', True)
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: 1)
    bot._peak_dd_tick({'equity': 300.0})
    bot._peak_dd_tick({})
    bot._peak_dd_tick(None)


def test_a_reset_during_the_send_wins_over_the_old_peak(_dir):
    peakdd.reset(400.0)

    def send_and_reset(text):
        peakdd.reset(340.0)                             # /reset_baseline on another thread while the alert is being sent
        return 1
    peakdd.tick(350.0, 300.0, send_and_reset)
    d = _state(_dir)
    assert d['peak'] == 340.0 and d['alerted'] == 12.0


def test_the_hooks_in_execution_never_block_a_baseline_change(monkeypatch, _dir):
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(config, 'PEAK_DD_ALERT', True)
    monkeypatch.setattr(peakdd, 'reset', lambda e: 1 / 0)
    st = {}
    assert execution.live_snapshot_equity_baseline(st, 'manual_reset') == 300.0 and st['live_equity_baseline'] == 300.0
