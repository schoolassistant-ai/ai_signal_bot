"""Daily report: the REAL live result of the local day comes first (count, R, $), then the tracker line - labelled as hypothetical (no execution).
Real $ only from Binance income; an estimate is shown in R but kept out of the $ total. No network."""
from datetime import datetime

import pytest

import trades

DAY = datetime(2026, 11, 12).date()
CLOSED_AT = datetime(2026, 11, 12, 10, 0).isoformat()          # 14:00 local (UTC+4) - the same local day


def _sig(sym, side='LONG', live=None, tracker=None, live_closed_at=CLOSED_AT):
    s = trades.new_signal(sym, sym[:-4], 0.01, side, datetime(2026, 11, 12, 5, 0), 100.0, 1.0, 0.5, sym)
    s['signal_time'] = datetime(2026, 11, 12, 6, 0).isoformat()
    if live is not None:
        R, usd, source = live
        s.update({'live_status': 'closed', 'live_closed_at': live_closed_at, 'live_realized_R': R, 'live_realized_pnl_usdt': usd, 'live_pnl_source': source})
    if tracker is not None:
        s.update({'remaining': 0.0, 'realized_R': tracker, 'last_checked': CLOSED_AT, 'exit': 'SL' if tracker < 0 else 'TP3'})
    return s


def _lines(st):
    return trades.daily_report_text(st, DAY, 'v1').split('\n')


def test_live_result_comes_first_then_the_labelled_tracker_line():
    st = {'open': [], 'closed': [_sig('AAAUSDT', live=(1.5, 15.0, 'binance'), tracker=2.0), _sig('BBBUSDT', 'SHORT', live=(-0.5, -5.0, 'binance'), tracker=-1.0)]}
    lines = _lines(st)
    assert lines[0].startswith('📅 <b>تقرير يومي</b>') and lines[1] == 'الموديل: v1' and lines[2] == ''
    assert lines[3] == '🤖 <b>لايف - النتيجة الحقيقية</b> (2 صفقة): +1.00R | +10.00$'
    assert lines[4] == '• AAAUSDT LONG | +1.50R | +15.00$'
    assert lines[5] == '• BBBUSDT SHORT | -0.50R | -5.00$'
    assert lines[6] == ''
    assert lines[7] == '📊 <b>تتبع الإشارات</b> (افتراضي - مش حقيقي): 2 إشارة خلصت | +1.00R'
    assert lines[8] == ''
    assert lines[9].startswith('📨 إشارات النهاردة: 2')                                       # the old report follows unchanged


def test_an_estimate_is_shown_in_r_but_never_summed_into_the_dollars():
    st = {'open': [], 'closed': [_sig('AAAUSDT', live=(1.0, 10.0, 'binance')), _sig('BBBUSDT', live=(0.5, 5.0, 'estimate'))]}
    lines = _lines(st)
    assert lines[3] == '🤖 <b>لايف - النتيجة الحقيقية</b> (2 صفقة): +1.50R | +10.00$ (منها 1 قيد التأكيد - مش داخلة في الـ$)'
    assert lines[5] == '• BBBUSDT LONG | +0.50R | $ قيد التأكيد'


def test_only_the_local_day_counts():
    other = _sig('CCCUSDT', live=(9.0, 90.0, 'binance'), live_closed_at=datetime(2026, 11, 11, 10, 0).isoformat())
    late = _sig('DDDUSDT', live=(9.0, 90.0, 'binance'), live_closed_at=datetime(2026, 11, 12, 21, 0).isoformat())     # 01:00 local next day
    st = {'open': [], 'closed': [other, late, _sig('AAAUSDT', live=(1.0, 10.0, 'binance'))]}
    assert _lines(st)[3] == '🤖 <b>لايف - النتيجة الحقيقية</b> (1 صفقة): +1.00R | +10.00$'


def test_live_that_has_been_used_but_closed_nothing_today_says_so():
    st = {'open': [], 'closed': [_sig('CCCUSDT', live=(1.0, 10.0, 'binance'), live_closed_at=datetime(2026, 11, 11, 10, 0).isoformat())]}
    lines = _lines(st)
    assert lines[3] == '🤖 لايف: مفيش صفقات اتقفلت النهاردة.'


def test_no_live_block_at_all_when_live_never_traded():
    lines = _lines({'open': [], 'closed': []})
    assert lines[2] == '' and lines[3] == '📊 تتبع الإشارات (افتراضي - مش حقيقي): مفيش إشارات خلصت النهاردة.'
    assert not any('لايف' in l for l in lines)


def test_tracker_line_counts_only_signals_the_tracker_closed_that_day():
    still_open = _sig('AAAUSDT')
    done = _sig('BBBUSDT', tracker=3.0)
    old = _sig('CCCUSDT', tracker=5.0)
    old['last_checked'] = datetime(2026, 11, 9, 10, 0).isoformat()
    lines = _lines({'open': [still_open], 'closed': [done, old]})
    assert '📊 <b>تتبع الإشارات</b> (افتراضي - مش حقيقي): 1 إشارة خلصت | +3.00R' in lines


def test_the_unchanged_old_sections_are_still_there():
    text = trades.daily_report_text({'open': [], 'closed': []}, DAY, 'v1')
    assert 'إشارات النهاردة: 0' in text and 'مفيش صفقات قفلتها النهاردة' in text and 'مفيش صفقات داخلها دلوقتي' in text


def test_a_malformed_stored_field_never_costs_the_daily_report(caplog):
    bad = _sig('AAAUSDT', live=(1.0, 10.0, 'binance'))
    bad['live_closed_at'] = 'not-a-date'
    worse = _sig('BBBUSDT')
    worse['remaining'] = None
    text = trades.daily_report_text({'open': [], 'closed': [bad, worse]}, DAY, 'v1')
    lines = text.split('\n')
    assert '⚠️ تعذر عرض نتيجة اللايف في التقرير - التفاصيل في اللوج' in lines
    assert 'إشارات النهاردة: 2' in text and 'مفيش صفقات قفلتها النهاردة' in text                 # the rest of the report is intact


def test_many_live_trades_are_capped_but_the_total_covers_all():
    sigs = [_sig(f'S{i:03d}USDT', live=(1.0, 10.0, 'binance')) for i in range(100)]
    lines = _lines({'open': [], 'closed': sigs})
    assert lines[3] == '🤖 <b>لايف - النتيجة الحقيقية</b> (100 صفقة): +100.00R | +1,000.00$'
    assert sum(1 for l in lines if l.startswith('• S')) == trades.DAILY_LIVE_LINES_MAX
    assert 'و 70 صفقة كمان' in '\n'.join(lines)


def test_the_daily_report_is_sent_in_pieces_when_long(monkeypatch):
    import bot
    sent = []
    monkeypatch.setattr(bot.telegram, 'send_long', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(bot.telegram, 'send', lambda text, *a, **k: sent.append(('short', text)) or 1)
    src = open(bot.__file__, encoding='utf-8').read()
    body = src[src.index('def maybe_send_daily_report'):src.index('BACKUP_UNCONFIGURED_TEXT')]
    assert 'telegram.send_long(text)' in body and 'telegram.send(text)' not in body
