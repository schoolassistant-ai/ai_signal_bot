"""Section H: Telegram output checks. For every message-producing function, render with realistic
AND extreme values (tiny prices like 0.00000525, huge prices like 100,000, 1000x contracts, 20
open trades) and check: valid/balanced HTML tags, under 4096 characters, callback_data under 64
bytes, <code> on the numbers in a signal message, and never literally showing "nan"/"None"/"inf".
"""
import re
from datetime import datetime, timedelta

import pytest

import account_sync
import bot
import config
import research
import trades

TELEGRAM_MAX_CHARS = 4096
CALLBACK_DATA_MAX_BYTES = 64
BAD_SUBSTRINGS = ('nan', 'None', 'inf', 'NaN', 'Infinity')


def _assert_clean(text, where):
    assert len(text) <= TELEGRAM_MAX_CHARS, f'{where}: {len(text)} chars > {TELEGRAM_MAX_CHARS}'
    for bad in BAD_SUBSTRINGS:
        # word-boundary, not a plain substring check: "Binance" (a real word this bot legitimately
        # displays, e.g. in /account) contains the literal substring "nan" - \b avoids that false
        # positive while still catching a genuine NaN/None/inf leak, which always renders as its
        # own standalone word via Python's str()/f-string formatting.
        assert not re.search(rf'\b{re.escape(bad)}\b', text), f'{where}: contains literal {bad!r}:\n{text}'
    _assert_balanced_tags(text, where)


def _assert_balanced_tags(text, where):
    stack = []
    for tag in re.findall(r'</?[a-zA-Z]+>', text):
        name = tag.strip('<>/')
        if tag.startswith('</'):
            assert stack and stack[-1] == name, f'{where}: unbalanced closing </{name}> in:\n{text}'
            stack.pop()
        else:
            stack.append(name)
    assert not stack, f'{where}: unclosed tag(s) {stack} in:\n{text}'
    # bare & < > outside of tags would make Telegram reject the HTML - a crude but effective check:
    # every '&' must start a recognized entity.
    for m in re.finditer(r'&(?!amp;|lt;|gt;|#\d+;|\w+;)', text):
        pytest.fail(f'{where}: unescaped bare & at position {m.start()} in:\n{text}')


def _make_sig(symbol, side='LONG', entry=100.0, atr=1.0, price_scale=1, entry_fut=None,
              min_notional=None, step_size=None, model_version=None):
    base = symbol.replace('USDT', '')
    sig = trades.new_signal(symbol, base, entry / 1e5 or 0.0001, side, datetime(2026, 1, 1),
                             entry, atr, 0.5, symbol, min_notional=min_notional, step_size=step_size,
                             price_scale=price_scale, model_version=model_version, entry_fut=entry_fut)
    return sig


EXTREME_ENTRIES = [
    ('tiny', 0.00000525, 0.0000001),
    ('huge', 100000.0, 500.0),
    ('normal', 100.0, 1.0),
]


@pytest.mark.parametrize('label,entry,atr', EXTREME_ENTRIES)
@pytest.mark.parametrize('scale', [1, 1000, 1000000])
@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_signal_message_clean_html_and_code_tags_across_extreme_prices(label, entry, atr, scale, side):
    sig = _make_sig('XUSDT', side=side, entry=entry, atr=atr, price_scale=scale)
    text = trades.signal_message(sig)
    _assert_clean(text, f'signal_message[{label},scale={scale},{side}]')
    assert text.count('<code>') == 6, 'entry+SL+TP1-3+qty must all be <code>-wrapped'
    assert text.count('<code>') == text.count('</code>')


def test_signal_message_with_tp2_too_small_warning_stays_clean():
    sig = _make_sig('XUSDT', entry=0.00000525, atr=0.0000001, min_notional=1e9)
    text = trades.signal_message(sig)
    assert 'صغيرة' in text
    _assert_clean(text, 'signal_message[tp2_too_small]')


def test_signal_message_with_real_non_ascii_symbol_stays_under_callback_limits():
    """币安人生USDT is a real, currently-TRADING Binance pair found in Section A.4/C - not a
    synthetic worst case. Its id/callback_data must still respect Telegram's 64-byte limit."""
    sig = _make_sig('币安人生USDT', entry=0.5247, atr=0.002)
    text = trades.signal_message(sig)
    _assert_clean(text, 'signal_message[non_ascii_symbol]')
    kb = trades.entry_keyboard(sig['id'])
    for row in kb['inline_keyboard']:
        for btn in row:
            n = len(btn['callback_data'].encode('utf-8'))
            assert n <= CALLBACK_DATA_MAX_BYTES, f"callback_data {btn['callback_data']!r} is {n} bytes"


def test_callback_data_stays_under_64_bytes_for_the_longest_real_coin_names():
    """Sweep every coin name that appears anywhere in config.TRAIN_SYMBOLS (the longest realistic
    names this bot will ever see) plus the known non-ASCII pair, building worst-case ids."""
    longest = max(config.TRAIN_SYMBOLS, key=len) + 'USDT'
    for sym in [longest, '币安人生USDT', '1000000SHIBUSDT']:
        sig = _make_sig(sym, entry=1.0, atr=0.01)
        for kb_fn in (trades.entry_keyboard, trades.close_keyboard):
            kb = kb_fn(sig['id'])
            for row in kb['inline_keyboard']:
                for btn in row:
                    n = len(btn['callback_data'].encode('utf-8'))
                    assert n <= CALLBACK_DATA_MAX_BYTES, \
                        f"{kb_fn.__name__} for {sym}: callback_data {btn['callback_data']!r} is {n} bytes"


def test_status_with_20_open_trades_stays_under_4096_chars(monkeypatch):
    bot.STATE['open'] = []
    bot.STATE['closed'] = []
    for i in range(10):
        sig = _make_sig(f'SYM{i}USDT', entry=100.0 + i, atr=1.0)
        sig['user_status'] = 'taken'
        bot.STATE['open'].append(sig)
    for i in range(10, 20):
        sig = _make_sig(f'SYM{i}USDT', entry=100.0 + i, atr=1.0)
        bot.STATE['open'].append(sig)  # stays 'pending'

    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot.handle_message({'text': '/status'})

    assert len(sent) == 1
    _assert_clean(sent[0], '/status[20 open]')
    assert 'صفقات داخلها' in sent[0] and 'منتظرة قرارك' in sent[0]


def test_status_shows_a_dedicated_section_for_open_live_and_testnet_bot_positions(monkeypatch):
    """Item 4 of the XPLUSDT incident follow-up: /status must show open LIVE bot positions in
    their own section (symbol/side/entry/SL/plan/qty/hours/unrealized PnL), and the same for
    testnet - distinct from the generic 'taken' section, which doesn't carry SL/plan/qty/PnL."""
    bot.STATE['open'] = []
    bot.STATE['closed'] = []
    live_sig = _make_sig('XPLUSDT', side='SHORT', entry=0.05176, atr=0.001)
    live_sig['user_status'] = 'bot_live'  # account_sync's own correction: never 'taken'
    live_sig['live_status'] = 'open'
    live_sig['live_entry_price'] = 0.05176
    live_sig['live_qty'] = 396.0
    live_sig['live_opened_at'] = datetime(2026, 11, 10, 4, 1).isoformat()
    bot.STATE['open'].append(live_sig)
    testnet_sig = _make_sig('ETHUSDT', side='LONG', entry=2000.0, atr=10.0)
    testnet_sig['exec_status'] = 'open'
    testnet_sig['exec_entry_price'] = 2000.0
    testnet_sig['exec_qty'] = 1.5
    testnet_sig['exec_opened_at'] = datetime(2026, 11, 10, 3, 0).isoformat()
    bot.STATE['open'].append(testnet_sig)

    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(bot.execution._LIVE_CTX.be, 'position_risk',
                        lambda: [{'symbol': 'XPLUSDT', 'unrealized_pnl': 3.21}])
    monkeypatch.setattr(bot.execution._TESTNET_CTX.be, 'position_risk',
                        lambda: [{'symbol': 'ETHUSDT', 'unrealized_pnl': -1.5}])
    monkeypatch.setattr(bot.trades, 'utcnow', lambda: datetime(2026, 11, 10, 7, 1))
    bot.handle_message({'text': '/status testnet'})

    assert len(sent) == 1
    text = sent[0]
    _assert_clean(text, '/status[live+testnet sections]')
    assert 'صفقات البوت الحقيقية' in text and 'XPLUSDT' in text and '+3.21' in text
    assert 'Testnet' in text and 'ETHUSDT' in text and '-1.50' in text
    assert 'صفقات داخلها' not in text, \
        "a 'bot_live' signal must never also appear under the generic taken/manual section"


def test_status_live_section_degrades_pnl_gracefully_when_position_risk_fails(monkeypatch):
    bot.STATE['open'] = []
    bot.STATE['closed'] = []
    live_sig = _make_sig('XPLUSDT', side='SHORT', entry=0.05176, atr=0.001)
    live_sig['user_status'] = 'bot_live'
    live_sig['live_status'] = 'open'
    live_sig['live_entry_price'] = 0.05176
    live_sig['live_qty'] = 396.0
    bot.STATE['open'].append(live_sig)

    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(bot.execution._LIVE_CTX.be, 'position_risk',
                        lambda: (_ for _ in ()).throw(RuntimeError('down')))
    bot.handle_message({'text': '/status'})  # must not raise

    assert len(sent) == 1
    _assert_clean(sent[0], '/status[position_risk failure]')
    assert 'XPLUSDT' in sent[0]


def test_account_with_many_manual_positions_is_chunked_under_4096_chars_each(monkeypatch):
    """AUDIT v3 / Layer 7: unlike every other message in this bot, /account's manual_positions
    list is bounded only by however many real positions the user actually has open on Binance
    right now (they trade manually there too) - nothing in this codebase caps that count, so with
    enough of them the single-message text genuinely exceeds Telegram's 4096-char limit. Must now
    split into multiple clean messages instead of one oversized one Telegram would reject."""
    monkeypatch.setattr(config, 'BINANCE_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', 's')
    manual = [{'symbol': f'SYM{i}USDT', 'position_side': 'BOTH', 'position_amt': 1.0,
              'entry_price': 100.0 + i, 'unrealized_pnl': 1.23} for i in range(100)]
    st = {'open': [], 'manual_positions': manual, 'binance_matched': {}, 'dual_side_position': False}
    monkeypatch.setattr(account_sync.binance_account, 'balance',
                        lambda: {'wallet_balance': 1000.0, 'available_balance': 900.0, 'unrealized_pnl': 0.0})
    full_text = account_sync.account_text(st)
    assert len(full_text) > TELEGRAM_MAX_CHARS, \
        'this test is only meaningful if the un-split text actually exceeds the limit'

    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or len(sent))
    bot.STATE['open'] = st['open']
    bot.STATE['manual_positions'] = manual
    bot.STATE['binance_matched'] = {}
    bot.STATE['dual_side_position'] = False

    bot.handle_message({'text': '/account'})

    assert len(sent) > 1, 'must have been split into more than one message'
    for i, chunk in enumerate(sent):
        _assert_clean(chunk, f'/account chunk {i}')
    assert 'SYM0USDT' in sent[0] and 'SYM99USDT' in sent[-1]


def test_stats_clean_with_mixed_legacy_and_current_model_signals(monkeypatch):
    bot.STATE['open'] = []
    bot.STATE['closed'] = []
    for i in range(5):
        sig = _make_sig(f'CURUSDT{i}', entry=100.0, atr=1.0, model_version='2026-10-30-xs1')
        sig['realized_R'] = 1.5
        sig['user_status'] = 'closed'
        sig['user_R'] = 1.5
        bot.STATE['closed'].append(sig)
    for i in range(5):
        sig = _make_sig(f'OLDUSDT{i}', entry=100.0, atr=1.0, model_version=None)  # legacy, no stamp
        sig['realized_R'] = -1.0
        bot.STATE['closed'].append(sig)

    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot.handle_message({'text': '/stats'})

    assert len(sent) == 1
    _assert_clean(sent[0], '/stats[mixed legacy+current]')


def test_model_command_clean_with_missing_optional_meta_fields(monkeypatch):
    monkeypatch.setattr(bot.MODEL, 'meta', {'trained_at': '2026-10-30 07:00:00', 'thr_L': 0.1, 'thr_S': 0.2})
    monkeypatch.setattr(bot.MODEL, 'features', ['a'] * 65)
    monkeypatch.setattr(bot.MODEL, 'thrL', 0.1)
    monkeypatch.setattr(bot.MODEL, 'thrS', 0.2)
    monkeypatch.setattr(bot.MODEL, 'dir', '/data/models')
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_message({'text': '/model'})

    assert len(sent) == 1
    _assert_clean(sent[0], '/model[missing optional fields]')


def test_research_status_text_clean_before_and_after_data_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(research, 'PREDICTIONS_CSV', str(tmp_path / 'p.csv'))
    monkeypatch.setattr(research, 'FUTURES_CSV', str(tmp_path / 'f.csv'))
    monkeypatch.setattr(research, 'LIQUIDATIONS_CSV', str(tmp_path / 'l.csv'))
    _assert_clean(research.status_text(), 'research.status_text[no files]')

    (tmp_path / 'p.csv').write_text('time,symbol\n2026-01-01,X\n')
    _assert_clean(research.status_text(), 'research.status_text[one file]')


def test_daily_report_clean_with_extreme_prices_and_many_signals():
    bot.STATE['open'] = []
    bot.STATE['closed'] = []
    today = trades.now_local().date()
    t0 = datetime.combine(today, datetime.min.time())
    for i, entry in enumerate([0.00000525, 100000.0, 0.5]):
        sig = _make_sig(f'EXTUSDT{i}', entry=entry, atr=entry * 0.01)
        sig['signal_time'] = t0.isoformat()
        sig['user_status'] = 'closed'
        sig['exit'] = 'SL'
        sig['realized_R'] = -1.0
        sig['user_R'] = -1.0
        sig['user_closed_at'] = t0.isoformat()
        bot.STATE['closed'].append(sig)
    for i in range(5):
        sig = _make_sig(f'OPNUSDT{i}', entry=100.0, atr=1.0)
        sig['signal_time'] = t0.isoformat()
        sig['user_status'] = 'taken'
        bot.STATE['open'].append(sig)

    text = trades.daily_report_text(bot.STATE, today, model_version='2026-10-30-xs1')
    _assert_clean(text, 'daily_report_text[extreme prices]')


def test_48h_reminder_text_clean_with_extreme_prices(monkeypatch):
    for entry in (0.00000525, 100000.0):
        sig = _make_sig('EXTUSDT', entry=entry, atr=entry * 0.01)
        sig['user_status'] = 'taken'
        sig['last_known_close'] = entry * 1.001
        bot.STATE['open'] = [sig]
        sent = []
        monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
        deadline = datetime.fromisoformat(sig['entry_time']) + timedelta(hours=trades.MAX_HOLD)
        monkeypatch.setattr(bot, '_now', lambda deadline=deadline: deadline - timedelta(hours=2))
        bot._check_48h_reminder(sig)
        assert len(sent) == 1
        _assert_clean(sent[0], f'48h_reminder[entry={entry}]')
