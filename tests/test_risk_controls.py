"""A55: Telegram risk controls (TELEGRAM_RISK_CONTROLS, default off): ceilings, two-step confirm, the raise's second confirm with the max total open risk, persistence,
startup re-apply within the ceilings, reset, /flags source rows. No network."""
import json

import pytest

import config
import risk_controls as RC


@pytest.fixture()
def rc(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'TELEGRAM_RISK_CONTROLS', True)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(config, 'LEVERAGE', 5.0)
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 5)
    monkeypatch.setattr(RC, '_ENV', {})
    monkeypatch.setattr(RC, '_PENDING', {})
    import telegram
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 1)          # QA #14: no test in this file may reach the network (startup notice)
    sent = []
    return sent, (lambda t: sent.append(t) or len(sent))


def test_default_is_off():
    assert config.TELEGRAM_RISK_CONTROLS is False and 'TELEGRAM_RISK_CONTROLS' in config.FEATURE_FLAGS


def test_flag_off_refuses_and_changes_nothing(rc, monkeypatch):
    sent, send = rc
    monkeypatch.setattr(config, 'TELEGRAM_RISK_CONTROLS', False)
    assert RC.handle('/set_risk', ['0.5', 'confirm'], send) == 'off'
    assert config.RISK_PCT == 0.25 and not (config.DATA_DIR and __import__('os').path.exists(RC._path()))


@pytest.mark.parametrize('cmd,bad', [('/set_risk', '1.01'), ('/set_risk', '0.09'), ('/set_risk', 'nan'), ('/set_risk', 'abc'), ('/set_risk', 'inf'),
                                     ('/set_leverage', '11'), ('/set_leverage', '1.9'), ('/set_leverage', '2.5'), ('/set_max_trades', '11'), ('/set_max_trades', '0'),
                                     ('/set_max_trades', '2.5')])
def test_ceilings_and_garbage_rejected(rc, cmd, bad):
    sent, send = rc
    assert RC.handle(cmd, [bad], send) == 'invalid'
    assert config.RISK_PCT == 0.25 and config.LEVERAGE == 5.0 and config.MAX_OPEN_LIVE == 5


def test_ceiling_edges_accepted_by_parse():
    assert RC.parse('risk', '0.10') == 0.10 and RC.parse('risk', '1.00') == 1.0 and RC.parse('leverage', '2') == 2 and RC.parse('leverage', '10x') == 10
    assert RC.parse('max_trades', '1') == 1 and RC.parse('max_trades', '10') == 10 and isinstance(RC.parse('max_trades', '10'), int)


def test_lower_needs_one_confirm_and_applies_to_config_and_file(rc):
    sent, send = rc
    assert RC.handle('/set_risk', ['0.15'], send) == 'staged' and config.RISK_PCT == 0.25
    assert RC.handle('/set_risk', ['0.15', 'confirm'], send) == 'applied'
    assert config.RISK_PCT == 0.15
    assert json.load(open(RC._path()))['set'] == {'RISK_PCT': 0.15}
    assert '0.25' in sent[-1] and '0.15' in sent[-1]                      # announced old -> new


def test_raise_needs_a_second_confirm_stating_the_max_total_open_risk(rc):
    sent, send = rc
    RC.handle('/set_risk', ['0.5'], send)
    assert RC.handle('/set_risk', ['0.5', 'confirm'], send) == 'stage2' and config.RISK_PCT == 0.25
    assert '2.50%' in sent[-1] and 'confirm2' in sent[-1]                 # 0.5 % x 5 trades
    assert RC.handle('/set_risk', ['0.5', 'confirm2'], send) == 'applied' and config.RISK_PCT == 0.5


def test_raise_cannot_skip_to_confirm2(rc):
    sent, send = rc
    RC.handle('/set_max_trades', ['8'], send)
    assert RC.handle('/set_max_trades', ['8', 'confirm2'], send) == 'need_confirm2' and config.MAX_OPEN_LIVE == 5
    assert RC.handle('/set_max_trades', ['9', 'confirm'], send) == 'no_pending'
    RC.handle('/set_max_trades', ['8', 'confirm'], send)
    assert '2.00%' in sent[-1]                    # 0.25 % x 8
    RC.handle('/set_max_trades', ['8', 'confirm2'], send)
    assert config.MAX_OPEN_LIVE == 8 and isinstance(config.MAX_OPEN_LIVE, int)


def test_pending_expires(rc):
    sent, send = rc
    RC.handle('/set_leverage', ['3'], send, now=1000.0)
    assert RC.handle('/set_leverage', ['3', 'confirm'], send, now=1000.0 + RC.CONFIRM_TTL_S + 1) == 'no_pending' and config.LEVERAGE == 5.0
    RC.handle('/set_leverage', ['3'], send, now=2000.0)
    assert RC.handle('/set_leverage', ['3', 'confirm'], send, now=2100.0) == 'applied' and config.LEVERAGE == 3.0


def test_same_value_is_a_noop(rc):
    sent, send = rc
    assert RC.handle('/set_risk', ['0.25'], send) == 'same'


def test_a_save_failure_changes_nothing(rc, monkeypatch):
    sent, send = rc
    monkeypatch.setattr(RC, '_save', lambda o: (_ for _ in ()).throw(OSError('disk')))
    RC.handle('/set_risk', ['0.2'], send)
    assert RC.handle('/set_risk', ['0.2', 'confirm'], send) == 'save_failed' and config.RISK_PCT == 0.25


def test_startup_reapplies_within_ceilings_and_ignores_others(rc, monkeypatch):
    sent, send = rc
    RC.handle('/set_risk', ['0.15'], send)
    RC.handle('/set_risk', ['0.15', 'confirm'], send)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)                          # a restart: env value again
    monkeypatch.setattr(RC, '_ENV', {})
    assert RC.apply_startup() == {'RISK_PCT': 0.15} and config.RISK_PCT == 0.15
    with open(RC._path(), 'w') as f:
        json.dump({'set': {'RISK_PCT': 5.0, 'LEVERAGE': 'x', 'MAX_OPEN_LIVE': 7, 'DAILY_LOSS_LIMIT_R': 99}, 'env_at': {'RISK_PCT': 0.25, 'LEVERAGE': 5.0, 'MAX_OPEN_LIVE': 5}}, f)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(RC, '_ENV', {})
    assert RC.apply_startup() == {'MAX_OPEN_LIVE': 7} and config.RISK_PCT == 0.25 and config.DAILY_LOSS_LIMIT_R == 3.0     # out of range / junk / other names ignored


def test_startup_does_nothing_with_the_flag_off(rc, monkeypatch):
    sent, send = rc
    RC.handle('/set_risk', ['0.15'], send)
    RC.handle('/set_risk', ['0.15', 'confirm'], send)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(config, 'TELEGRAM_RISK_CONTROLS', False)
    assert RC.apply_startup() == {} and config.RISK_PCT == 0.25


def test_reset_restores_env_values_and_removes_the_file(rc):
    import os
    sent, send = rc
    RC.handle('/set_risk', ['0.15'], send)
    RC.handle('/set_risk', ['0.15', 'confirm'], send)
    assert RC.handle('/reset_risk', [], send) == 'staged' and config.RISK_PCT == 0.15
    assert RC.handle('/reset_risk', ['confirm'], send) == 'reset' and config.RISK_PCT == 0.25 and not os.path.exists(RC._path())
    assert RC.handle('/reset_risk', [], send) == 'nothing'


def test_flag_rows_show_the_source(rc):
    sent, send = rc
    rows = RC.flag_rows()
    assert any(r.startswith('• RISK_PCT = 0.25 (') and 'telegram' not in r for r in rows) and len(rows) == 3
    RC.handle('/set_risk', ['0.15'], send)
    RC.handle('/set_risk', ['0.15', 'confirm'], send)
    assert any('RISK_PCT = 0.15 (telegram override; env/default 0.25)' in r for r in RC.flag_rows())


def test_the_other_limits_have_no_command():
    assert set(RC.BY_COMMAND) == {'/set_risk', '/set_leverage', '/set_max_trades'}
    assert {v[0] for v in RC.CONTROLS.values()} == {'RISK_PCT', 'LEVERAGE', 'MAX_OPEN_LIVE'}


def test_only_the_owner_reaches_the_command_through_the_bot(rc, monkeypatch):
    import bot
    import telegram
    sent, _ = rc
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    owner = str(config.TELEGRAM_CHAT_ID)
    bot.handle_message({'text': '/set_risk 0.5', 'from': {'id': 999999}, 'chat': {'id': 999999}})
    assert sent == [] and config.RISK_PCT == 0.25                            # a non-owner gets silence
    bot.handle_message({'text': '/set_risk@MyBot 0.15', 'from': {'id': int(owner)}, 'chat': {'id': int(owner)}})
    assert len(sent) == 1 and 'confirm' in sent[0] and config.RISK_PCT == 0.25


def test_a_changed_railway_value_cancels_the_override_at_startup(rc, monkeypatch):
    sent, send = rc
    import telegram
    monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: sent.append(t) or 1)
    RC.handle('/set_risk', ['0.8'], send)
    RC.handle('/set_risk', ['0.8', 'confirm'], send)
    RC.handle('/set_risk', ['0.8', 'confirm2'], send)
    assert config.RISK_PCT == 0.8
    monkeypatch.setattr(config, 'RISK_PCT', 0.15)                          # a restart with a LOWER Railway value
    monkeypatch.setattr(RC, '_ENV', {})
    assert RC.apply_startup() == {} and config.RISK_PCT == 0.15
    assert 'RISK_PCT' not in RC._load() and 'اتلغت' in sent[-1]
    # an unchanged env keeps the override, and says so
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(RC, '_ENV', {})
    RC.handle('/set_risk', ['0.1'], send)
    RC.handle('/set_risk', ['0.1', 'confirm'], send)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(RC, '_ENV', {})
    assert RC.apply_startup() == {'RISK_PCT': 0.1} and 'تعديلات تيليجرام' in sent[-1]


def test_leverage_stays_a_float_and_max_trades_an_int(rc):
    sent, send = rc
    RC.handle('/set_leverage', ['3'], send)
    RC.handle('/set_leverage', ['3', 'confirm'], send)
    assert config.LEVERAGE == 3.0 and isinstance(config.LEVERAGE, float)


def test_max_trades_confirm_mentions_the_signal_slot_cap(rc, monkeypatch):
    sent, send = rc
    monkeypatch.setattr(config, 'MAX_OPEN', 5)
    RC.handle('/set_max_trades', ['9'], send)
    RC.handle('/set_max_trades', ['9', 'confirm'], send)
    assert 'MAX_OPEN = 5' in sent[-1]


def test_corrupt_override_file_is_ignored_with_a_warning(rc, caplog):
    sent, send = rc
    with open(RC._path(), 'w') as f:
        f.write('{bad')
    with caplog.at_level('WARNING'):
        assert RC.apply_startup() == {}
    assert 'unreadable' in caplog.text


def test_reset_restores_the_railway_env_value_not_the_code_default(rc, monkeypatch):
    """Railway RISK_PCT=0.35 (code default 0.25): /reset_risk and a removed override give 0.35 back, never 0.25."""
    import os
    sent, send = rc
    monkeypatch.setattr(config, 'RISK_PCT', 0.35)                          # what the process started with = the Railway value
    monkeypatch.setattr(RC, '_ENV', {})
    RC.handle('/set_risk', ['0.2'], send)
    RC.handle('/set_risk', ['0.2', 'confirm'], send)
    assert config.RISK_PCT == 0.2
    RC.handle('/reset_risk', ['confirm'], send)
    assert config.RISK_PCT == 0.35 and not os.path.exists(RC._path())
    # the override file deleted while running: reset still restores the env value
    RC.handle('/set_risk', ['0.2'], send)
    RC.handle('/set_risk', ['0.2', 'confirm'], send)
    os.remove(RC._path())
    assert RC.handle('/reset_risk', [], send) == 'staged'
    assert RC.handle('/reset_risk', ['confirm'], send) == 'reset' and config.RISK_PCT == 0.35
    # a restart with the override file gone: the env value is what the process has
    monkeypatch.setattr(RC, '_ENV', {})
    assert RC.apply_startup() == {} and config.RISK_PCT == 0.35


def test_an_old_override_file_without_env_at_is_dropped(rc, monkeypatch):
    sent, send = rc
    import telegram
    monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: 1)
    monkeypatch.setattr(config, 'RISK_PCT', 0.35)
    monkeypatch.setattr(RC, '_ENV', {})
    with open(RC._path(), 'w') as f:
        json.dump({'version': 1, 'set': {'RISK_PCT': 0.8}}, f)
    assert RC.apply_startup() == {} and config.RISK_PCT == 0.35


def test_unknown_keys_in_the_override_file_do_not_break_reset(rc):
    sent, send = rc
    RC.handle('/set_risk', ['0.15'], send)
    RC.handle('/set_risk', ['0.15', 'confirm'], send)
    with open(RC._path(), 'w') as f:
        json.dump({'set': {'RISK_PCT': 0.15, 'FOO': 1}, 'env_at': {'RISK_PCT': 0.25}}, f)
    assert RC.handle('/reset_risk', ['confirm'], send) == 'reset' and config.RISK_PCT == 0.25


def test_raise_confirm2_states_worst_case_and_daily_limit_in_pct_and_dollars(rc, monkeypatch):
    """QA #3: the second confirm names the all-SLs-at-once worst case and the daily limit, in % of balance and $."""
    sent, send = rc
    monkeypatch.setattr(RC, '_balance', lambda: 10000.0)
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 3.0)
    monkeypatch.setattr(config, 'MAX_OPEN', 10, raising=False)
    RC.handle('/set_risk', ['1.0'], send)
    RC.handle('/set_risk', ['1.0', 'confirm'], send)
    txt = sent[-1]
    assert '5.00%' in txt and '$500' in txt            # 1.0 % x 5 trades on $10,000
    assert '3.00%' in txt and '$300' in txt            # 3R x 1.0 %
    assert 'confirm2' in txt


def test_worst_case_without_a_balance_still_shows_percentages(rc, monkeypatch):
    monkeypatch.setattr(RC, '_balance', lambda: None)
    t = RC.worst_case_text('max_trades', 10)
    assert '%' in t and '$' not in t


def test_flag_off_at_startup_disables_a_saved_override_file(rc, monkeypatch):
    import os
    sent, send = rc
    RC.handle('/set_risk', ['0.15'], send)
    RC.handle('/set_risk', ['0.15', 'confirm'], send)
    assert os.path.exists(RC._path())
    monkeypatch.setattr(config, 'TELEGRAM_RISK_CONTROLS', False)
    assert RC.apply_startup() == {}
    assert not os.path.exists(RC._path()) and os.path.exists(RC._path() + '.disabled')
    monkeypatch.setattr(config, 'TELEGRAM_RISK_CONTROLS', True)                 # switched on again later with the same Railway values
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(RC, '_ENV', {})
    assert RC.apply_startup() == {} and config.RISK_PCT == 0.25                 # the old raise does not come back
