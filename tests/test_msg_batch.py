"""Low-risk message batch: (1) AUTO-mode TP/SL tracking messages are labelled as SIGNAL tracking (not the real trade); (2) AUTO has no 'waiting for your decision' prompts (/status section,
daily-report counters); (3) /flags shows the effective feature flags first; one startup log line with the same values. Text only - no behaviour change."""
import os
from datetime import datetime

import pytest

import bot
import config
import telegram
import trades


def _sig(sym='AAAUSDT', **kw):
    s = trades.new_signal(sym, sym[:-4], 0.01, 'LONG', datetime(2026, 11, 18, 5, 0), 100.0, 1.0, 0.5, sym)
    s.update(kw)
    return s


EV = {'kind': 'tp1', 'price': 101.0, 'text': '✅✅ TP1 HIT'}
LABEL = '📊 <b>تتبع الإشارة</b> (مش صفقتك الحقيقية - صفقة البوت الحقيقية ليها خطة خروج تانية)\n'


# ---------------------------------------------------------------- (1) tracking label
def test_the_tracking_message_is_labelled_in_auto_and_for_a_signal_with_a_live_trade(monkeypatch):
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', True)           # the tracker is OFF in AUTO by default (test_auto_messages.py); on, it keeps its label
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode='AUTO'))
    q = []
    assert bot._queue_event_once(_sig(), EV, q) is True
    assert q == [LABEL + EV['text']]
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode='CONFIRM'))
    q2 = []
    bot._queue_event_once(_sig('BBBUSDT', live_status='open'), EV, q2)
    assert q2 == []                                                      # A7 item 2: a live bot position is tracked by its own messages, so the signal tracker is suppressed


def test_the_tracking_message_is_unchanged_in_manual_and_confirm_without_a_live_trade(monkeypatch):
    for mode in ('MANUAL', 'CONFIRM'):
        monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode=mode))
        q = []
        bot._queue_event_once(_sig(f'X{mode[:3]}USDT'), EV, q)
        assert q == [EV['text']]


def test_the_label_does_not_break_announce_once(monkeypatch):
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', True)
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode='AUTO'))
    s = _sig()
    q = []
    assert bot._queue_event_once(s, EV, q) and not bot._queue_event_once(s, EV, q) and len(q) == 1


# ---------------------------------------------------------------- (2) no 'waiting for your decision' in AUTO
def _status(monkeypatch, mode):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(bot.telegram, 'send_long', lambda text, *a, **k: sent.append(text) or 1)
    pending = _sig('PNDUSDT')
    pending['user_status'] = 'pending'
    pending['entry_deadline'] = datetime(2099, 1, 1).isoformat()
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode=mode, open=[pending], closed=[]))
    bot.handle_message({'text': '/status'})
    return '\n'.join(sent)


def test_status_has_no_waiting_section_in_auto_but_keeps_it_in_confirm(monkeypatch):
    assert '⏳ <b>إشارات لسه منتظرة قرارك</b>' not in _status(monkeypatch, 'AUTO')
    assert 'PNDUSDT' not in _status(monkeypatch, 'AUTO')
    out = _status(monkeypatch, 'CONFIRM')
    assert '⏳ <b>إشارات لسه منتظرة قرارك</b>' in out and 'PNDUSDT' in out


def test_the_daily_report_drops_the_waiting_counters_in_auto_only():
    day = datetime(2026, 11, 18).date()
    s = _sig('RPTUSDT')
    s['entry_time'] = datetime(2026, 11, 18, 6, 0).isoformat()
    s['signal_time'] = datetime(2026, 11, 18, 5, 0).isoformat()
    s['user_status'] = 'pending'
    auto = trades.daily_report_text({'open': [s], 'closed': [], 'mode': 'AUTO'}, day, 'v1')
    manual = trades.daily_report_text({'open': [s], 'closed': [], 'mode': 'CONFIRM'}, day, 'v1')
    assert '📨 إشارات النهاردة: 1 | دخلت حقيقي: 0\n' in auto + '\n' and 'لسه منتظر' not in auto and 'خلصت بدون رد' not in auto
    assert '📨 إشارات النهاردة: 1 | دخل: 0 | تخطى: 0 | خلصت بدون رد: 0 | لسه منتظر: 1' in manual


# ---------------------------------------------------------------- (3) /flags: effective feature flags first + one startup log line
def test_effective_flags_report_default_env_and_ignored_values(monkeypatch):
    for k in config.FEATURE_FLAGS:
        monkeypatch.delenv(k, raising=False)
    assert config.effective_flags() == [('FLAT_CHECK', config.FLAT_CHECK, 'default'), ('SAME_DIR_HALF_SIZE', config.SAME_DIR_HALF_SIZE, 'default'),
                                        ('ANNOUNCE_WATCHER', 'true' if config.ANNOUNCE_WATCHER else 'false', 'default'),
                                        ('SHADOW_ENABLED', 'true' if config.SHADOW_ENABLED else 'false', 'default'),
                                        ('FUTFEED_ENABLED', 'true' if config.FUTFEED_ENABLED else 'false', 'default'),
                                        ('LIVE_STARTUP_ORPHAN_RECOVERY', 'true' if config.LIVE_STARTUP_ORPHAN_RECOVERY else 'false', 'default'),
                                        ('MODEL_PROMOTION', 'true' if config.MODEL_PROMOTION else 'false', 'default'),
                                        ('SPOT_WEIGHT_LOG', 'true' if config.SPOT_WEIGHT_LOG else 'false', 'default'),
                                        ('SPOT_FEED', config.SPOT_FEED, 'default'),
                                        ('UNIVERSE_DISK_CACHE', 'true' if config.UNIVERSE_DISK_CACHE else 'false', 'default'),
                                        ('AUTO_TRACKER_MESSAGES', 'true' if config.AUTO_TRACKER_MESSAGES else 'false', 'default'),
                                        ('TESTNET_NOTIFY', config.TESTNET_NOTIFY, 'default'),
                                        ('TELEGRAM_SEND_LOG', 'true' if config.TELEGRAM_SEND_LOG else 'false', 'default'),
                                        ('LIVE_USER_STREAM', 'true' if config.LIVE_USER_STREAM else 'false', 'default'),
                                        ('LIVE_DUST_SWEEP', 'true' if config.LIVE_DUST_SWEEP else 'false', 'default'),
                                        ('FINALIZE_DOUBLE_FLAT', config.FINALIZE_DOUBLE_FLAT, 'default'),
                                        ('PANIC_EXTENDED', 'true' if config.PANIC_EXTENDED else 'false', 'default'),
                                        ('CLOSE_LIVE_COMMAND', config.CLOSE_LIVE_COMMAND, 'default'),
                                        ('RESUME_MODE_AFTER_PLANNED_RESTART', 'true' if config.RESUME_MODE_AFTER_PLANNED_RESTART else 'false', 'default'),
                                        ('DAILY_LOSS_LIMIT_R', str(config.DAILY_LOSS_LIMIT_R), 'default'),
                                        ('EQUITY_STOP_PCT', str(config.EQUITY_STOP_PCT), 'default'),
                                        ('RESTORE_VIA_TELEGRAM', 'true' if config.RESTORE_VIA_TELEGRAM else 'false', 'default'),
                                        ('WATCHDOG_ENABLED', 'true' if config.WATCHDOG_ENABLED else 'false', 'default'),
                                        ('LIVE_ENTRY_FAIL_CLOSED', 'true' if config.LIVE_ENTRY_FAIL_CLOSED else 'false', 'default'),
                                        ('JOURNAL_P1', 'true' if config.JOURNAL_P1 else 'false', 'default'),
                                        ('ENTRY_FILL_RECORD', 'true' if config.ENTRY_FILL_RECORD else 'false', 'default'),
                                        ('DAILY_LIMIT_AUTO_RESUME', 'true' if config.DAILY_LIMIT_AUTO_RESUME else 'false', 'default'),
                                        ('EQUITY_STOP_ISOLATED', config.EQUITY_STOP_ISOLATED, 'default'),
                                        ('MANUAL_CLOSE_SPOT_SCALE', 'true' if config.MANUAL_CLOSE_SPOT_SCALE else 'false', 'default'),
                                        ('BROADCAST_ENABLED', 'true' if config.BROADCAST_ENABLED else 'false', 'default'),
                                        ('SL_ALGO_STATUS_STRICT', 'true' if config.SL_ALGO_STATUS_STRICT else 'false', 'default'),
                                        ('LIVE_BALANCE_FAIL_BLOCK', 'true' if config.LIVE_BALANCE_FAIL_BLOCK else 'false', 'default'),
                                        ('SIZE_AT_PRICE_NOW', 'true' if config.SIZE_AT_PRICE_NOW else 'false', 'default'),
                                        ('TELEGRAM_ASYNC_LIVE', 'true' if config.TELEGRAM_ASYNC_LIVE else 'false', 'default'),
                                        ('SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM', 'true' if config.SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM else 'false', 'default'),
                                        ('WEIGHT_PROBE', 'true' if config.WEIGHT_PROBE else 'false', 'default'),
                                        ('HEALTHCHECK_BAN_AS_ALIVE', 'true' if config.HEALTHCHECK_BAN_AS_ALIVE else 'false', 'default'),
                                        ('SPOTFEED_PREWARM', 'true' if config.SPOTFEED_PREWARM else 'false', 'default'),
                                        ('LIVE_DAILY_PROVISIONAL_R', 'true' if config.LIVE_DAILY_PROVISIONAL_R else 'false', 'default'),
                                        ('LIVE_RISK_RECONSTRUCT', 'true' if config.LIVE_RISK_RECONSTRUCT else 'false', 'default'),
                                        ('RECONCILER_ENABLED', 'true' if config.RECONCILER_ENABLED else 'false', 'default'),
                                        ('STATUS_EXPORT_ENABLED', 'true' if config.STATUS_EXPORT_ENABLED else 'false', 'default'),
                                        ('STATUS_EXPORT_DOLLARS', 'true' if config.STATUS_EXPORT_DOLLARS else 'false', 'default'),
                                        ('STATUS_EXPORT_BRAIN', 'true' if config.STATUS_EXPORT_BRAIN else 'false', 'default'),
                                        ('STATUS_EXPORT_BTC', 'true' if config.STATUS_EXPORT_BTC else 'false', 'default'),
                                        ('DRIFT_ENABLED', 'true' if config.DRIFT_ENABLED else 'false', 'default'),
                                        ('FETCH_TIMING', config.FETCH_TIMING, 'default'),
                                        ('PROMOTE_READY_NOTICE', 'true' if config.PROMOTE_READY_NOTICE else 'false', 'default'),
                                        ('NEEDS_AHMED_NOTICE', 'true' if config.NEEDS_AHMED_NOTICE else 'false', 'default'),
                                        ('TELEGRAM_RISK_CONTROLS', 'true' if config.TELEGRAM_RISK_CONTROLS else 'false', 'default'),
                                        ('WEEKLY_SUMMARY', 'true' if config.WEEKLY_SUMMARY else 'false', 'default'),
                                        ('BRAIN_SHADOW', 'true' if config.BRAIN_SHADOW else 'false', 'default'),
                                        ('BROADCAST_REALTIME', 'true' if config.BROADCAST_REALTIME else 'false', 'default'),
                                        ('SL_ALGO_SWEEP', 'true' if config.SL_ALGO_SWEEP else 'false', 'default'),
                                        ('SL_ALGO_STREAM', 'true' if config.SL_ALGO_STREAM else 'false', 'default'),
                                        ('MARGIN_CAP_REAL_LEVERAGE', 'true' if config.MARGIN_CAP_REAL_LEVERAGE else 'false', 'default'),
                                        ('MODE_SWITCH_SAFETY_GATES', 'true' if config.MODE_SWITCH_SAFETY_GATES else 'false', 'default'),
                                        ('STARTUP_LIVE_RECONCILE', 'true' if config.STARTUP_LIVE_RECONCILE else 'false', 'default'),
                                        ('SHADOW_COMMITTEE', 'true' if config.SHADOW_COMMITTEE else 'false', 'default'),
                                        ('LIVE_COMMITTEE_C1', 'true' if config.LIVE_COMMITTEE_C1 else 'false', 'default'),
                                        ('BAN_ALERT_QUIET', 'true' if config.BAN_ALERT_QUIET else 'false', 'default'),
                                        ('STATUS_EXPORT_WIDGET', 'true' if config.STATUS_EXPORT_WIDGET else 'false', 'default'),
                                        ('PROMOTE_REFIT_EVIDENCE', 'true' if config.PROMOTE_REFIT_EVIDENCE else 'false', 'default'),
                                        ('GUARDS_ALERT_ONLY', 'true' if config.GUARDS_ALERT_ONLY else 'false', 'default'),
                                        ('WEEKLY_NORMAL_LINE', 'true' if config.WEEKLY_NORMAL_LINE else 'false', 'default')]
    monkeypatch.setenv('SAME_DIR_HALF_SIZE', 'testnet')
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'testnet')
    monkeypatch.setenv('FLAT_CHECK', 'bothh')                                            # refused by the strict parser -> the default is in force
    monkeypatch.setattr(config, 'FLAT_CHECK', 'off')
    monkeypatch.setenv('SHADOW_ENABLED', 'true')
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    got = {n: (v, s) for n, v, s in config.effective_flags()}
    assert got['SAME_DIR_HALF_SIZE'] == ('testnet', 'env') and got['FLAT_CHECK'] == ('off', 'default (env value ignored)') and got['SHADOW_ENABLED'] == ('true', 'env')


def test_the_flags_header_text_is_exact(monkeypatch):
    for k in config.FEATURE_FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config, 'FLAT_CHECK', 'live')
    monkeypatch.setenv('FLAT_CHECK', 'live')
    monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'off')
    monkeypatch.setattr(config, 'ANNOUNCE_WATCHER', True)
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    monkeypatch.setenv('SHADOW_ENABLED', 'true')
    monkeypatch.setattr(config, 'FUTFEED_ENABLED', False)
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'off')
    monkeypatch.setattr(config, 'TELEGRAM_SEND_LOG', True)
    monkeypatch.delenv('RISK_PCT', raising=False)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(config, 'DEFAULT_EXIT_PLAN', 'CURRENT')
    bot.STATE.pop('default_exit_plan', None)
    assert bot._feature_flags_text() == ('⚙️ <b>إعدادات الميزات (القيم الفعلية)</b>\n'
                                         '• FLAT_CHECK = live (env)\n'
                                         '• SAME_DIR_HALF_SIZE = off (default)\n'
                                         '• ANNOUNCE_WATCHER = true (default)\n'
                                         '• SHADOW_ENABLED = true (env)\n'
                                         '• FUTFEED_ENABLED = false (default)\n'
                                         '• LIVE_STARTUP_ORPHAN_RECOVERY = false (default)\n'
                                         '• MODEL_PROMOTION = false (default)\n'
                                         '• SPOT_WEIGHT_LOG = true (default)\n'
                                         '• SPOT_FEED = off (default)\n'
                                         '• UNIVERSE_DISK_CACHE = false (default)\n'
                                         '• AUTO_TRACKER_MESSAGES = false (default)\n'
                                         '• TESTNET_NOTIFY = off (default)\n'
                                         '• TELEGRAM_SEND_LOG = true (default)\n'
                                         '• LIVE_USER_STREAM = false (default)\n'
                                         '• LIVE_DUST_SWEEP = false (default)\n'
                                         '• FINALIZE_DOUBLE_FLAT = off (default)\n'
                                         '• PANIC_EXTENDED = false (default)\n'
                                         '• CLOSE_LIVE_COMMAND = refuse (default)\n'
                                         '• RESUME_MODE_AFTER_PLANNED_RESTART = true (default)\n'
                                         '• DAILY_LOSS_LIMIT_R = 3.0 (default)\n'
                                         '• EQUITY_STOP_PCT = 15.0 (default)\n'
                                         '• RESTORE_VIA_TELEGRAM = false (default)\n'
                                         '• WATCHDOG_ENABLED = false (default)\n'
                                         '• LIVE_ENTRY_FAIL_CLOSED = false (default)\n'
                                         '• JOURNAL_P1 = false (default)\n'
                                         '• ENTRY_FILL_RECORD = false (default)\n'
                                         '• DAILY_LIMIT_AUTO_RESUME = true (default)\n'
                                         '• EQUITY_STOP_ISOLATED = off (default)\n'
                                         '• MANUAL_CLOSE_SPOT_SCALE = true (default)\n'
                                         '• BROADCAST_ENABLED = false (default)\n'
                                         '• SL_ALGO_STATUS_STRICT = false (default)\n'
                                         '• LIVE_BALANCE_FAIL_BLOCK = false (default)\n'
                                         '• SIZE_AT_PRICE_NOW = false (default)\n'
                                         '• TELEGRAM_ASYNC_LIVE = false (default)\n'
                                         '• SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM = false (default)\n'
                                         '• WEIGHT_PROBE = false (default)\n'
                                         '• HEALTHCHECK_BAN_AS_ALIVE = false (default)\n'
                                         '• SPOTFEED_PREWARM = false (default)\n'
                                         '• LIVE_DAILY_PROVISIONAL_R = false (default)\n'
                                         '• LIVE_RISK_RECONSTRUCT = false (default)\n'
                                         '• RECONCILER_ENABLED = false (default)\n'
                                         '• STATUS_EXPORT_ENABLED = false (default)\n'
                                         '• STATUS_EXPORT_DOLLARS = false (default)\n'
                                         '• STATUS_EXPORT_BRAIN = false (default)\n'
                                         '• STATUS_EXPORT_BTC = false (default)\n'
                                         '• DRIFT_ENABLED = false (default)\n'
                                         '• FETCH_TIMING = default (default)\n'
                                         '• PROMOTE_READY_NOTICE = false (default)\n'
                                         '• NEEDS_AHMED_NOTICE = false (default)\n'
                                         '• TELEGRAM_RISK_CONTROLS = false (default)\n'
                                         '• WEEKLY_SUMMARY = false (default)\n'
                                         '• BRAIN_SHADOW = false (default)\n'
                                         '• BROADCAST_REALTIME = false (default)\n'
                                         '• SL_ALGO_SWEEP = false (default)\n'
                                         '• SL_ALGO_STREAM = false (default)\n'
                                         '• MARGIN_CAP_REAL_LEVERAGE = false (default)\n'
                                         '• MODE_SWITCH_SAFETY_GATES = false (default)\n'
                                         '• STARTUP_LIVE_RECONCILE = false (default)\n'
                                         '• SHADOW_COMMITTEE = false (default)\n'
                                         '• LIVE_COMMITTEE_C1 = false (default)\n'
                                         '• BAN_ALERT_QUIET = false (default)\n'
                                         '• STATUS_EXPORT_WIDGET = false (default)\n'
                                         '• PROMOTE_REFIT_EVIDENCE = false (default)\n'
                                         '• GUARDS_ALERT_ONLY = false (default)\n'
                                         '• WEEKLY_NORMAL_LINE = false (default)\n'
                                         '• DEFAULT_EXIT_PLAN (/mode) = CURRENT\n'
                                         '• RISK_PCT = 0.25 (default)')


def test_flags_command_shows_the_flags_before_the_delisting_list(monkeypatch, tmp_path):
    import announcements
    monkeypatch.setattr(announcements, '_STORE', announcements.Store(str(tmp_path / 'f.json')))
    sent = []
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text) or 1)
    bot.handle_message({'text': '/flags'})
    assert sent[-1].startswith('⚙️ <b>إعدادات الميزات (القيم الفعلية)</b>\n• FLAT_CHECK = ')
    assert sent[-1].index('FUTFEED_ENABLED') < sent[-1].index('لا توجد عملات عليها تحذير')


def test_the_startup_log_line_has_the_same_values_and_main_logs_it(monkeypatch):
    for k in config.FEATURE_FLAGS:
        monkeypatch.delenv(k, raising=False)
    line = config.effective_flags_line()
    assert line == ('feature flags: ' + ', '.join(f'{n}={v} (default)' for n, v, s in config.effective_flags()))
    src = open(bot.__file__, encoding='utf-8').read().replace(chr(13) + chr(10), chr(10))
    assert 'log.info(config.effective_flags_line())' in src and src.index('def main():') < src.index('log.info(config.effective_flags_line())')
