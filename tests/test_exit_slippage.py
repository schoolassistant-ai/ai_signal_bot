"""Exit slippage in R, both engines. For a closed trade with REAL income:
    gross_R      = (real pnl - commission - funding) / risk_usd              (price result only)
    entry_slip_R = adverse (fill - signal entry) x qty / risk_usd             (what the entry cost)
    exit_slip_R  = tracker realized_R - gross_R - entry_slip_R                (+ = the exit was worse than the tracker assumed)
Outliers (|exit_slip_R| > 3) are listed separately and never enter the mean/median (testnet books are thin). No network."""
import json

import pytest

import bot
import health
import telegram
import trades
from datetime import datetime


def _sig(prefix='live', side='LONG', sym='AAAUSDT', exp_R=2.0, pnl=12.5, comm=-0.4, fund=-0.1, fill=100.2, signal=100.0, qty=10.0, risk=10.0,
         source='binance', closed_at='2026-11-12T12:00:00'):
    sig = trades.new_signal(sym, sym[:-4], 0.01, side, datetime(2026, 11, 12), 100.0, 1.0, 0.5, sym)
    sig['realized_R'] = exp_R
    sig.update({f'{prefix}_status': 'closed', f'{prefix}_realized_pnl_usdt': pnl, f'{prefix}_pnl_source': source, f'{prefix}_commission_usdt': comm,
                f'{prefix}_funding_usdt': fund, f'{prefix}_entry_price': fill, f'{prefix}_signal_entry': signal, f'{prefix}_qty': qty,
                f'{prefix}_risk_usd': risk, f'{prefix}_realized_R': pnl / risk if risk else 0.0, f'{prefix}_closed_at': closed_at})
    return sig


def test_long_exit_slippage_value():
    r = health.exit_slippage_r(_sig(), 'live')
    assert r == pytest.approx({'R': 0.5, 'gross_R': 1.3, 'entry_R': 0.2})                       # 2.0 - 1.3 - 0.2


def test_short_is_symmetric():
    sig = _sig(side='SHORT', fill=99.8, signal=100.0, pnl=12.5)                                  # filled 0.2 lower = 0.2 adverse; same dollars
    r = health.exit_slippage_r(sig, 'live')
    assert r['entry_R'] == pytest.approx(0.2) and r['R'] == pytest.approx(0.5)


def test_a_better_than_tracker_exit_is_negative():
    r = health.exit_slippage_r(_sig(pnl=22.5), 'exec')
    assert r is None                                                                             # the fields are for 'live': another prefix has none
    r = health.exit_slippage_r(_sig('exec', pnl=22.5), 'exec')
    assert r['R'] == pytest.approx(-0.5)


@pytest.mark.parametrize('mut', [dict(source='estimate'), dict(comm=None), dict(fund=None), dict(risk=0.0), dict(exp_R=None), dict(signal=None),
                                 dict(fill=None), dict(qty=0.0)])
def test_unknown_inputs_give_none_never_a_guess(mut):
    assert health.exit_slippage_r(_sig(**mut), 'live') is None


def _txt(rows, prefix='live', n=20):
    return health.exit_slippage_text({'open': [], 'closed': rows}, prefix, n)


def test_text_mean_median_and_the_outliers_stay_out_of_the_mean():
    rows = [_sig(sym='AAAUSDT', pnl=12.5), _sig(sym='BBBUSDT', pnl=11.5), _sig(sym='CCCUSDT', pnl=-25.0, comm=-0.4, fund=-0.1),
            _sig(sym='DDDUSDT', pnl=12.5)]
    for i, s in enumerate(rows):
        s['live_closed_at'] = f'2026-11-12T1{i}:00:00'
    out = _txt(rows)
    lines = out.split('\n')
    # exit_slip: AAA 0.5, BBB 0.6, DDD 0.5 ; CCC = 2.0 - (-24.5/10) - 0.2 = 4.25 -> an outlier
    assert lines[0] == 'فرق الخروج عن المتوقع (R، + = أسوأ): متوسط +0.533R | وسيط +0.500R (3 صفقة)'
    assert lines[1] == 'قيم شاذة (أكتر من 3R) مش داخلة في المتوسط: CCCUSDT +4.25R'
    assert len(lines) == 2


def test_text_without_outliers_has_one_line_and_empty_when_nothing_is_known():
    assert _txt([_sig()]) == 'فرق الخروج عن المتوقع (R، + = أسوأ): متوسط +0.500R | وسيط +0.500R (1 صفقة)'
    assert _txt([_sig(source='estimate')]) == ''
    assert _txt([]) == ''


def test_only_the_last_n_trades_of_that_engine_count():
    rows = [_sig(sym='AAAUSDT', closed_at='2026-11-12T01:00:00', pnl=1.0), _sig(sym='BBBUSDT', closed_at='2026-11-12T02:00:00'),
            _sig('exec', sym='CCCUSDT', closed_at='2026-11-12T03:00:00', pnl=-40.0)]
    assert _txt(rows, 'live', 1) == 'فرق الخروج عن المتوقع (R، + = أسوأ): متوسط +0.500R | وسيط +0.500R (1 صفقة)'


def test_live_health_text_gets_the_exit_block_and_the_old_text_is_otherwise_unchanged():
    st = {'open': [], 'closed': [_sig()]}
    base = health.health_command_text({'open': [], 'closed': [dict(_sig(), live_commission_usdt=None)]})
    new = health.health_command_text(st)
    assert new.startswith(base.split('\n')[0]) and new.split('\n')[-1] == 'فرق الخروج عن المتوقع (R، + = أسوأ): متوسط +0.500R | وسيط +0.500R (1 صفقة)'
    assert 'قيم شاذة' not in base


def test_testnet_health_text_and_dispatch(monkeypatch):
    st = {'open': [], 'closed': [_sig('exec', sym='ZZZUSDT', pnl=-25.0)]}
    txt = health.health_command_text(st, 20, 'exec')
    assert txt.split('\n')[0] == '🩺 <b>صحة التنفيذ (تستنت)</b> - آخر 1 صفقة'
    assert txt.split('\n')[-1] == 'قيم شاذة (أكتر من 3R) مش داخلة في المتوسط: ZZZUSDT +4.25R'
    assert health.health_command_text({'open': [], 'closed': []}, 20, 'exec') == 'لسه مفيش صفقات تستنت مقفولة أقارنها.'
    sent = []
    monkeypatch.setattr(telegram, 'send_long', lambda t, *a, **k: sent.append(t) or 1)
    monkeypatch.setattr(bot, 'STATE', st)
    bot.handle_message({'text': '/health testnet 5'})
    assert sent[-1] == txt
    sent.clear()
    bot.handle_message({'text': '/health 5 testnet'})
    assert sent[-1] == txt


@pytest.mark.parametrize('bad', [float('nan'), float('inf')])
def test_nan_and_inf_inputs_give_none(bad):
    assert health.exit_slippage_r(_sig(pnl=bad), 'live') is None
    assert health.exit_slippage_r(_sig(exp_R=bad), 'live') is None


def test_the_exit_block_uses_the_same_trades_as_the_header():
    a, b = _sig(sym='AAAUSDT', closed_at='2026-11-12T01:00:00'), _sig(sym='BBBUSDT', closed_at='2026-11-12T02:00:00')
    b.pop('realized_R')                                                                          # not in the header window (no tracker R) -> not in the exit block either
    txt = health.health_command_text({'open': [], 'closed': [a, b]}, 20)
    assert 'آخر 1 صفقة' in txt and txt.split('\n')[-1].endswith('(1 صفقة)')


def test_health_arg_out_of_range_falls_back_to_the_default(monkeypatch):
    got = []
    monkeypatch.setattr(health, 'health_command_text', lambda st, n, prefix='live': got.append((n, prefix)) or 'x')
    monkeypatch.setattr(telegram, 'send_long', lambda *a, **k: 1)
    for cmd in ('/health 0', '/health 500', '/health testnet', '/health 7'):
        bot.handle_message({'text': cmd})
    assert got == [(20, 'live'), (20, 'live'), (20, 'exec'), (7, 'live')]
