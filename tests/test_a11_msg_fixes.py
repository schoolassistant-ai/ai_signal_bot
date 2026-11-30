"""A11 (LOW): (1) prices printed next to a 1000x symbol (1000PEPEUSDT) are the FUTURES contract's price, not the spot PEPE price (1000x smaller); ordinary symbols are byte-identical.
(2) every live CLOSE message rings (win or loss) - see also tests/test_a2_ux.py."""
from datetime import datetime, timedelta

import pandas as pd
import pytest

import bot
import trades

T0 = datetime(2026, 11, 24, 15, 0, 0)


def _sig(sym='1000PEPEUSDT', base='PEPE', spot=0.00000332, scale=1000, fut=None, tick=1e-10):
    s = trades.new_signal('PEPEUSDT' if scale != 1 else sym, base, tick, 'LONG', T0, spot, spot * 0.02, 0.5, sym, price_scale=scale, entry_fut=fut)
    s['user_status'] = 'taken'
    return s


def test_display_price_scales_only_1000x_contracts():
    s = _sig()
    assert trades.display_price(s, 0.00000352) == pytest.approx(0.00352)                       # spot x scale (no live futures price captured)
    assert trades.display_price(_sig(fut=0.0033264), 0.00000332) == pytest.approx(0.0033264)    # anchored to the futures price at signal time, basis included
    o = _sig('BTCUSDT', 'BTC', spot=100.0, scale=1, tick=0.01)
    assert trades.display_price(o, 101.5) == 101.5 and trades.display_price(o, None) is None    # an ordinary symbol: unchanged
    assert trades.display_decimals(o) == trades.decimals(o['tick'], o['entry'])                 # ... and its decimals exactly as before


def test_the_48h_reminder_shows_the_futures_price_for_a_1000x_symbol(monkeypatch):
    s = _sig()
    s['last_known_close'] = 0.00000352                                                          # the spot candle close
    deadline = datetime.fromisoformat(s['entry_time']) + timedelta(hours=trades.MAX_HOLD)
    monkeypatch.setattr(bot, '_now', lambda: deadline - timedelta(hours=2))
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot._check_48h_reminder(s)
    assert len(sent) == 1 and '1000PEPEUSDT' in sent[0]
    assert '0.00352' in sent[0] and '0.00000352' not in sent[0]


def test_the_48h_reminder_of_an_ordinary_symbol_is_unchanged(monkeypatch):
    s = _sig('BTCUSDT', 'BTC', spot=100.0, scale=1, tick=0.01)
    s['last_known_close'] = 101.0
    deadline = datetime.fromisoformat(s['entry_time']) + timedelta(hours=trades.MAX_HOLD)
    monkeypatch.setattr(bot, '_now', lambda: deadline - timedelta(hours=2))
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot._check_48h_reminder(s)
    assert '101' in sent[0]


def _candles(sig, **row):
    t = datetime.fromisoformat(sig['last_checked']) + timedelta(hours=1)
    return pd.DataFrame({'time': [t], 'open': [row.get('open', sig['entry'])], 'high': [row['high']], 'low': [row['low']], 'close': [row['close']]})


def test_tracker_event_texts_show_futures_prices_for_a_1000x_symbol():
    s = _sig()
    tp1 = s['tp'][0]
    ev = trades.update(s, _candles(s, high=tp1 * 1.001, low=s['entry'], close=tp1))
    assert ev and ev[0]['kind'] == 'tp1' and ev[0]['price'] == tp1                              # the internal event price stays SPOT (it drives the R math)
    assert f'{tp1 * 1000:.5f}'.rstrip('0')[:7] in ev[0]['text'] and f'{tp1:.8f}' not in ev[0]['text']
    t = _sig()
    ev = trades.update(t, _candles(t, high=t['entry'], low=t['sl'] * 0.99, close=t['sl'], open=t['entry']))
    assert ev[0]['kind'] == 'sl' and 'e-' not in ev[0]['text'] and '0.00000' not in ev[0]['text']


def test_tracker_event_texts_of_an_ordinary_symbol_are_byte_identical():
    o = _sig('BTCUSDT', 'BTC', spot=100.0, scale=1, tick=0.01)
    ev = trades.update(o, _candles(o, high=o['tp'][0] + 0.5, low=99.5, close=o['tp'][0]))
    d = trades.decimals(o['tick'], o['entry'])
    assert f"({trades.fmt(o['tp'][0], d)})" in ev[0]['text']


def test_status_and_report_lines_show_futures_prices_for_a_1000x_symbol():
    s = _sig()
    s['user_status'] = 'taken'
    txt = trades.daily_report_text({'open': [s], 'closed': []}, s['entry_time'][:10] if False else T0.date(), 'v')
    assert '1000PEPEUSDT' in txt and '0.00000332' not in txt and '0.00332' in txt
