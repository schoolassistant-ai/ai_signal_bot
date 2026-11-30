"""AUTO-mode message clean-up (Ahmed's Telegram review, 2026-11-23): the signal card shows only the REAL plan's legs; the signal-tracker messages and the card outcome edits
are off in AUTO (AUTO_TRACKER_MESSAGES); the testnet engine is silent (TESTNET_NOTIFY=off); the real close message names the exit legs; the daily report has ONE real section;
the 48 h reminder never says 'close it manually' in AUTO; every message is in the append-only send log. MANUAL / CONFIRM are unchanged. No network."""
import json
from datetime import datetime

import pytest

import bot
import config
import execution
import telegram
import trades


def _sig(side='SHORT', sym='NEARUSDT', plan='TP2', entry=3.046, atr=0.064508, fut=3.049, **kw):
    s = trades.new_signal(sym, sym[:-4], 0.001, side, datetime(2026, 11, 20, 6, 0), entry, atr, 0.5, sym, entry_fut=fut, exit_plan=plan)
    s.update(kw)
    return s


# ---------------------------------------------------------------- (a) the signal card
def _card(plan, auto=True, **kw):
    return trades.signal_message(_sig(plan=plan, **kw), balance=305.5, balance_source='binance', auto=auto)


def test_the_auto_card_shows_only_the_legs_of_the_real_plan():
    out = _card('TP2')
    assert '🎯 <b>هدف 1:</b>' in out and '← نص الصفقة' in out and '🎯 <b>هدف 2:</b>' in out and '← النص التاني' in out
    assert 'TP3' not in out and 'اقفل 50%' not in out and 'هولد كامل' not in out and '📋 الخطط' not in out and 'اقفل اللي فاضل' not in out
    assert 'هقفلها تلقائي (48 ساعة)' in out and '• الخسارة لو ضرب الـ SL:' in out and '• الكمية:' in out
    cur = _card('CURRENT')
    assert 'TP1' not in cur and 'TP2' not in cur and 'TP3' not in cur and '🎯 <b>هدف 1:</b>' in cur and '🎯 <b>هدف 2:</b>' in cur and '+2R) ' in cur and '+3R) ' in cur and '← نص الصفقة' in cur and '← النص التاني' in cur
    one = _card('TP1')
    assert '🎯 <b>الهدف:</b>' in one and '+1R)  ← كل الصفقة' in one and 'TP' not in one and 'هدف 1' not in one
    three = _card('TP3')
    assert '🎯 <b>هدف 1:</b>' in three and '🎯 <b>هدف 2:</b>' in three and '🎯 <b>هدف 3:</b>' in three and '← تلت الصفقة' in three and '← التلت التاني' in three and '← التلت الأخير' in three


def test_the_card_outside_auto_is_the_old_text_byte_for_byte():
    old = trades.signal_message(_sig(plan='TP2'), balance=305.5, balance_source='binance')
    assert trades.signal_message(_sig(plan='TP2'), balance=305.5, balance_source='binance', auto=False) == old
    assert 'اقفل 50%' in old and '📋 الخطط' in old and 'اقفل اللي فاضل (48 ساعة)' in old


def test_the_auto_card_exact_text_for_tp2():
    s = _sig(plan='TP2')
    out = trades.signal_message(s, balance=305.5, balance_source='binance', auto=True)
    lines = out.split('\n')
    assert lines[0] == '🔴 <b>SHORT</b>  <b>NEARUSDT</b>'
    assert lines[3].startswith('💵 <b>الدخول:</b> <code>3.049') and lines[4].startswith('🛑 <b>Stop Loss:</b>')
    assert lines[5].startswith('🎯 <b>هدف 1:</b>') and lines[5].endswith('، +1R)  ← نص الصفقة') and lines[6].endswith('، +2R)  ← النص التاني')
    assert lines[7].startswith('⌛ لو موصلتش لحد ') and lines[7].endswith('هقفلها تلقائي (48 ساعة)')


def test_the_signal_is_sent_with_the_auto_card_only_in_auto(monkeypatch):
    seen = []
    monkeypatch.setattr(trades, 'signal_message', lambda sig, **kw: seen.append(kw.get('auto')) or 'x')
    for mode in ('AUTO', 'CONFIRM'):
        monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode=mode))
        trades.signal_message(_sig(), auto=(bot.STATE.get('mode') == 'AUTO'))
    assert seen == [True, False]
    src = open(bot.__file__, encoding='utf-8').read()
    assert "auto=(STATE.get('mode') == 'AUTO')" in src


# ---------------------------------------------------------------- (b) the tracker is off in AUTO
EV = {'kind': 'tp1', 'price': 101.0, 'text': '✅✅ TP1 HIT'}


def test_tracker_messages_are_not_queued_in_auto_but_the_marker_is_kept(monkeypatch):
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode='AUTO'))
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', False)
    s, q = _sig(), []
    assert bot._queue_event_once(s, EV, q) is True and q == [] and 'ev:tp1' in s['announced']
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', True)
    assert bot._queue_event_once(s, EV, q) is False and q == []          # re-enabling later never replays an old event
    assert bot._queue_event_once(_sig('BBBUSDT'), EV, q) is True and len(q) == 1


@pytest.mark.parametrize('mode', ['MANUAL', 'CONFIRM'])
def test_tracker_messages_outside_auto_are_unchanged(monkeypatch, mode):
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode=mode))
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', False)
    q = []
    bot._queue_event_once(_sig(), EV, q)
    assert q == [EV['text']]


def test_card_outcome_edits_follow_the_same_switch(monkeypatch):
    edits = []
    monkeypatch.setattr(bot, '_edit_or_retry_later', lambda sig, text, kb: edits.append(text))
    monkeypatch.setattr(bot, '_resolve_journal_pnl', lambda sig: None)
    monkeypatch.setattr(trades, 'auto_close_from_bot', lambda sig, px, reason: sig.update(user_R=1.0))
    s = _sig(user_status='taken')
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode='AUTO'))
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', False)
    bot._report_bot_auto_close(s, {'kind': 'sl', 'price': 3.1}, 'sl')
    assert edits == []
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode='CONFIRM'))
    bot._report_bot_auto_close(s, {'kind': 'sl', 'price': 3.1}, 'sl')
    assert len(edits) == 1


# ---------------------------------------------------------------- (c) testnet is silent unless TESTNET_NOTIFY=on
def test_the_testnet_engine_is_silent_by_default_and_live_is_not(monkeypatch):
    sent, suppressed = [], []
    monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(telegram, 'log_suppressed', lambda text: suppressed.append(text))
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'off')
    assert execution._tg(execution._TESTNET_CTX, '🧪 Testnet x') is None
    assert execution._tg(execution._LIVE_CTX, '🤖 حقيقي x') == 1
    assert sent == ['🤖 حقيقي x'] and suppressed == ['🧪 Testnet x']
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'on')
    execution._tg(execution._TESTNET_CTX, '🧪 Testnet y')
    assert sent[-1] == '🧪 Testnet y'


def test_the_engine_gate_names_the_trade_in_the_send_log(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'TELEGRAM_SEND_LOG', True)
    monkeypatch.setattr(config, 'DRY_RUN', True)
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'off')
    execution._tg(execution._LIVE_CTX, '🤖 حقيقي ✅ X', ref='ID1')
    execution._tg(execution._TESTNET_CTX, '🧪 Testnet hidden', ref='ID1')
    rows = [json.loads(x) for x in open(tmp_path / telegram.SEND_LOG_FILE, encoding='utf-8')]
    assert [(r['ref'], r['line'], bool(r.get('suppressed'))) for r in rows] == [('ID1', '🤖 حقيقي ✅ X', False), ('ID1', '🧪 Testnet hidden', True)]


def test_no_engine_message_bypasses_the_gate():
    src = open(execution.__file__, encoding='utf-8').read()
    assert src.count('telegram.send(') == 1                                # only inside _tg itself
    assert config.TESTNET_NOTIFY in ('on', 'off')


# ---------------------------------------------------------------- (d) the real close message: reason + legs
def fill(price, qty, t):
    return {'price': str(price), 'qty': str(qty), 'time': t}


def test_classify_a_two_leg_take_profit():
    s = _sig()
    legs, reason = trades.classify_exit(s, [fill(2.929, 4, 1000), fill(2.811, 5, 9_000_000)], 3.049)
    assert reason == 'TP2' and [l['label'] for l in legs] == ['TP1', 'TP2'] and [round(l['frac'], 2) for l in legs] == [0.44, 0.56]
    assert trades.exit_summary_text(legs, reason) == '✅ TP1 (نص، +1R) + TP2 (نص، +2R)'
    assert [round(l['frac'], 2) for l in legs] == [0.44, 0.56]            # 4 + 5 of 9: still 'half' / 'half' in words


def test_exit_summary_text_exact():
    legs = [{'label': 'TP1', 'frac': 0.5, 'r': 1.0}, {'label': 'TP2', 'frac': 0.5, 'r': 2.0}]
    assert trades.exit_summary_text(legs, 'TP2') == '✅ TP1 (نص، +1R) + TP2 (نص، +2R)'
    assert trades.exit_summary_text([{'label': 'SL', 'frac': 1.0, 'r': -1.08}], 'SL') == '🛑 SL (كل الصفقة، -1.1R)'
    assert trades.exit_summary_text([{'label': 'TP1', 'frac': 0.5, 'r': 1.0}, {'label': 'TIME', 'frac': 0.5, 'r': 0.2}], 'TP+TIME') == '✅ TP1 (نص، +1R) + 48 ساعة (نص، +0.2R)'
    assert trades.exit_summary_text([], None) == ''


def test_classify_a_stop_loss_a_time_exit_and_dust():
    s = _sig()
    legs, reason = trades.classify_exit(s, [fill(3.17, 9, 1000)], 3.049)
    assert reason == 'SL' and legs[0]['label'] == 'SL' and legs[0]['frac'] == 1.0
    legs, reason = trades.classify_exit(s, [fill(2.929, 4.5, 1000), fill(3.01, 4.5, 9_000_000)], 3.049, close_reason='time')
    assert reason == 'TP+TIME' and [l['label'] for l in legs] == ['TP1', 'TIME']
    legs, reason = trades.classify_exit(s, [fill(2.929, 127.3, 1000), fill(2.811, 127.3, 9_000_000), fill(3.0, 0.1, 99_000_000)], 3.049, close_reason='time')
    assert [l['label'] for l in legs] == ['TP1', 'TP2'] and reason == 'TP2'              # a 0.1 dust remainder is not a leg of its own
    legs, reason = trades.classify_exit(s, [fill(3.049, 9, 1000)], 3.049, close_reason='panic')
    assert reason == 'PANIC'
    assert trades.classify_exit(s, [], 3.049) == ([], None)


def test_fills_within_three_seconds_are_one_leg():
    s = _sig()
    legs, _ = trades.classify_exit(s, [fill(3.17, 3, 1000), fill(3.17, 4, 2500), fill(3.17, 2, 3900)], 3.049)
    assert len(legs) == 1 and legs[0]['qty'] == 9


class FakeBe:
    def __init__(self, fills):
        self.fills = fills

    def _request(self, method, path, params=None, **kw):
        assert method == 'GET' and path == '/fapi/v1/userTrades'
        return self.fills


def _closed_live(**kw):
    s = _sig(live_status='closed', live_entry_price=3.049, live_qty=9.0, live_entry_sent_at='2026-11-20T07:04:08', live_opened_at='2026-11-20T07:04:09',
             live_closed_at='2026-11-20T16:03:36', live_close_reason='closed')
    s.update(kw)
    return s


def test_record_exit_stores_reason_and_legs_and_returns_the_summary(monkeypatch):
    class Ctx(execution._Ctx):
        pass
    fills = [{'side': 'SELL', 'price': '3.049', 'qty': '9', 'time': 1}, {'side': 'BUY', 'price': '2.929', 'qty': '4', 'time': 2000}, {'side': 'BUY', 'price': '2.811', 'qty': '5', 'time': 9_000_000}]
    monkeypatch.setattr(execution._LIVE_CTX, 'be', FakeBe(fills), raising=False)
    s = _closed_live()
    text = execution._record_exit(s, 'NEARUSDT', execution._LIVE_CTX)
    assert text.startswith('✅ هدف 1 (') and s['live_exit_reason'] == 'TP2' and [l[0] for l in s['live_exit_legs']] == ['TP1', 'TP2']


def test_record_exit_never_raises_and_falls_back(monkeypatch):
    class Boom:
        def _request(self, *a, **k):
            raise RuntimeError('network')
    monkeypatch.setattr(execution._LIVE_CTX, 'be', Boom(), raising=False)
    s = _closed_live(live_close_reason='time')
    assert execution._record_exit(s, 'NEARUSDT', execution._LIVE_CTX) == '' and s['live_exit_reason'] == 'TIME'
    s2 = _closed_live()
    assert execution._record_exit(s2, 'NEARUSDT', execution._LIVE_CTX) == '' and 'live_exit_reason' not in s2


def test_the_close_message_names_the_legs_and_falls_back_to_the_plain_text(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(execution, '_cancel_all_bot_orders', lambda *a, **k: None)
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    monkeypatch.setattr(execution.journal, 'resolve_close', lambda sig, p, fsym: sig.update(live_realized_pnl_usdt=1.65, live_realized_R=1.54))
    monkeypatch.setattr(execution, '_record_exit', lambda sig, fsym, ctx: '✅ TP1 (نص، +1R) + TP2 (نص، +2R)')
    s = _closed_live(live_status='open')
    execution._finalize_close(s, 'NEARUSDT', execution._LIVE_CTX)
    assert sent == ['🤖 حقيقي 🏁 NEARUSDT اتقفلت ✅ TP1 (نص، +1R) + TP2 (نص، +2R) = +1.54R | +1.65$']
    sent.clear()
    monkeypatch.setattr(execution, '_record_exit', lambda sig, fsym, ctx: '')
    s2 = _closed_live(live_status='open', id='X2')
    execution._finalize_close(s2, 'NEARUSDT', execution._LIVE_CTX)
    assert sent == ['🤖 حقيقي 🏁 NEARUSDT: الصفقة اتقفلت | PnL: +1.65$ | +1.54R']


# ---------------------------------------------------------------- (e) the AUTO daily report
DAY = datetime(2026, 11, 20).date()


def _live_trade(sym, side, closed_at, R, usd, reason, legs, **kw):
    s = _sig(side=side, sym=sym, live_status='closed', live_opened_at='2026-11-20T07:04:09', live_closed_at=closed_at, live_realized_R=R, live_realized_pnl_usdt=usd,
             live_pnl_source='binance', live_exit_reason=reason, live_exit_legs=legs)
    s.update(kw)
    return s


def test_the_auto_daily_report_is_one_real_section():
    closed = [_live_trade('NEARUSDT', 'SHORT', '2026-11-20T16:03:36', 1.54, 1.65, 'TP2', [['TP1', 0.5, 0.93], ['TP2', 0.5, 1.84]]),
              _live_trade('STRKUSDT', 'LONG', '2026-11-20T15:13:48', -1.08, -1.15, 'SL', [['SL', 1.0, -1.08]])]
    op = _sig(side='LONG', sym='XRPUSDT', plan='TP2', entry=0.9179, atr=0.0087, fut=0.9181, live_status='open', live_entry_price=0.9181, live_tp1_filled_at='2026-11-23T06:00:53')
    out = trades.daily_report_text({'open': [op], 'closed': closed, 'mode': 'AUTO'}, DAY, 'v1', live_extra={'wallet': (303.22, 306.47), 'upnl': {'XRPUSDT': 0.51}})
    assert out.split('\n')[0].startswith('📅 <b>تقرير يومي</b> (Fri 20-11-2026)')
    assert '💰 الرصيد: بداية اليوم 303.22$ ← نهاية اليوم 306.47$ (+3.25$)' in out
    assert '🏁 <b>اتقفل النهاردة</b> (2 صفقة): +0.46R | +0.50$' in out
    assert '• NEARUSDT SHORT | ✅ هدف 1 (نص، +1R) + هدف 2 (نص، +2R) | +1.54R | +1.65$' in out
    assert '• STRKUSDT LONG | 🛑 SL (كل الصفقة، -1.1R) | -1.08R | -1.15$' in out
    assert '📂 <b>صفقات مفتوحة دلوقتي</b> (1)' in out and 'أهداف 1/2' in out and 'الهدف الجاي: هدف 2' in out and 'غير محقق +0.51$' in out
    assert 'تتبع' not in out and 'افتراضي' not in out and 'لسه منتظر' not in out


def test_the_daily_report_outside_auto_is_unchanged():
    out = trades.daily_report_text({'open': [], 'closed': [], 'mode': 'CONFIRM'}, DAY, 'v1')
    assert '📊 تتبع الإشارات (افتراضي - مش حقيقي)' in out and '💰' not in out


# ---------------------------------------------------------------- (f) the 48 h reminder
def test_the_48h_reminder_never_says_close_it_manually_in_auto(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(bot, '_now', lambda: datetime(2026, 11, 22, 5, 30))
    s = _sig(user_status='taken', last_known_close=3.0, live_status='open')
    s['entry_time'] = '2026-11-20T07:00:00'
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode='AUTO'))
    bot._check_48h_reminder(s)
    assert len(sent) == 1 and 'هقفلها تلقائي' in sent[0] and 'اقفلها يدوي' not in sent[0]
    sent.clear()
    s3 = _sig('CCCUSDT', user_status='taken')                              # AUTO but the engine never opened it: no promise to close anything
    s3['entry_time'] = '2026-11-20T07:00:00'
    bot._check_48h_reminder(s3)
    assert sent == [] and s3['reminder_48h_sent'] is True
    s2 = _sig('BBBUSDT', user_status='taken')
    s2['entry_time'] = '2026-11-20T07:00:00'
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, mode='CONFIRM'))
    bot._check_48h_reminder(s2)
    assert 'اقفلها يدوي' in sent[0]


# ---------------------------------------------------------------- (g) the send log
def test_every_message_is_in_the_send_log_with_its_trade_id(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'TELEGRAM_SEND_LOG', True)
    monkeypatch.setattr(config, 'DRY_RUN', True)
    with telegram.ref('NEARUSDT-2026112006'):
        telegram.send('🤖 حقيقي ✅ NEARUSDT SHORT دخلت عند 3.049\nline two')
    telegram.send('<b>أمر</b> عادي')
    telegram.log_suppressed('🧪 Testnet hidden')
    rows = [json.loads(x) for x in open(tmp_path / telegram.SEND_LOG_FILE, encoding='utf-8')]
    assert [r['ref'] for r in rows] == ['NEARUSDT-2026112006', None, None]
    assert rows[0]['line'] == '🤖 حقيقي ✅ NEARUSDT SHORT دخلت عند 3.049' and rows[0]['ok'] is True
    assert rows[1]['line'] == 'أمر عادي' and rows[2]['suppressed'] is True and rows[2]['ok'] is False
    assert all(len(r['line']) <= 200 and set(r) <= {'t', 'ok', 'ref', 'line', 'suppressed'} for r in rows)


def test_the_send_log_is_rotated_and_never_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'TELEGRAM_SEND_LOG', True)
    monkeypatch.setattr(telegram, 'SEND_LOG_MAX_BYTES', 50)
    for i in range(5):
        telegram._log_sent(f'message number {i} with some length', True)
    assert (tmp_path / (telegram.SEND_LOG_FILE + '.1')).exists()
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path / 'nonexistent' / 'deeper'))
    telegram._log_sent('x', True)                                         # a failing write is swallowed
    monkeypatch.setattr(config, 'TELEGRAM_SEND_LOG', False)
    telegram._log_sent('y', True)
