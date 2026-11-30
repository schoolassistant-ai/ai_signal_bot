"""A13 (audit-only diagnostics): a new daily coverage minimum remembers its time and the missing coins; the coverage after the REST fallback is tracked apart; check 2 is unchanged."""
import numpy as np
import pandas as pd
import pytest

import binance
import bot
import config
import spotfeed as SF
from test_spotfeed_unicode_warmup import END, H, NOW_S, _cycle, env  # noqa: F401


def _seed(f, sym):
    f.cache.merge(sym, np.array([[END - (config.WINDOW_BARS - 1 - k) * H, 1, 2, 0.5, 1.5, 10, 15] for k in range(config.WINDOW_BARS)], dtype=np.float64))
    f._seed_tried.add(sym)


def test_a_new_minimum_records_when_and_which_coins(env):
    f = env.feed
    _cycle(f, 50, 50)                                                    # warmed up
    syms = [f'C{i}USDT' for i in range(50)] + ['NEWAUSDT', 'NEWBUSDT']
    f.frames(syms)
    d = f._day()
    assert d['cov_min'] == pytest.approx(50 / 52) and d['cov_min_missing'] == ['NEWAUSDT', 'NEWBUSDT'] and d['cov_min_pop'] == 52
    assert d['cov_min_at'].endswith('Z') and len(d['cov_min_at']) == 20
    at = d['cov_min_at']
    f._clock = (lambda t=f._clock() + 60: t)
    f.frames(syms[:51])                                                  # a better cycle: the minimum (and its record) stays
    assert f._day()['cov_min_at'] == at and f._day()['cov_min_missing'] == ['NEWAUSDT', 'NEWBUSDT']


def test_check_2_still_counts_exactly_what_it_counted(env):
    f = env.feed
    _cycle(f, 50, 50)
    f.frames([f'C{i}USDT' for i in range(50)] + ['N1USDT', 'N2USDT', 'N3USDT'])      # 50/53 = 94%
    f._day()['compared'] = 10_000                                        # enough compared candles for the day to count in the promotion checks
    assert f.promotion()['cov_min'] == pytest.approx(50 / 53) and f.promotion()['checks'][1] is False


def test_the_status_text_shows_the_new_lines_only_once_a_minimum_exists(env):
    f = env.feed
    assert 'أقل تغطية حصلت' not in f.status_text()
    _cycle(f, 50, 50)
    f.frames([f'C{i}USDT' for i in range(50)] + ['N1USDT'])
    f.note_effective(51, 51)
    f._day()['compared'] = 10_000
    t = f.status_text()
    assert 'N1USDT' in t and 'أقل تغطية فعلية بعد REST: 100.0%' in t and 'مش داخلة في الفحص 2' in t


def test_effective_coverage_is_tracked_apart_and_never_raises(env):
    f = env.feed
    f.note_effective(48, 50)
    f.note_effective(50, 50)
    f.note_effective(0, 0)
    f.note_effective(None, 50)                                           # garbage: swallowed
    d = f._day()
    assert d['eff_cycles'] == 2 and d['eff_min'] == pytest.approx(0.96) and 'eff_min_at' in d
    d['compared'] = 10_000
    assert f.promotion()['eff_min'] == pytest.approx(0.96)


def test_audit_mode_records_the_effective_coverage_from_the_rest_frames(env):
    f = env.feed
    for s in ('AAAUSDT', 'BTCUSDT'):
        _seed(f, s)
    mk = lambda: SF.frame_from(f.cache.load('AAAUSDT')[-config.WINDOW_BARS:])      # noqa: E731
    data = {'AAAUSDT': mk(), 'BTCUSDT': mk(), 'CCCUSDT': mk()}                  # REST got CCC, the feed did not have it
    f.audit_frames(data, ['AAAUSDT', 'BTCUSDT', 'CCCUSDT', 'DDDUSDT'])         # DDD: nobody has it
    d = f._day()
    assert d['eff_min'] == pytest.approx(3 / 4) and d['warm_min_missing'] == ['CCCUSDT', 'DDDUSDT']


def test_on_mode_reports_the_coverage_after_the_rest_fallback(monkeypatch):
    seen = []

    class Feed:
        def set_population(self, s): pass
        def frames(self, symbols): return ({'A': pd.DataFrame({'open_time': [1.0]})}, ['B', 'C'])
        def note_effective(self, got, n): seen.append((got, n))
    monkeypatch.setattr(config, 'SPOT_FEED', 'on')
    monkeypatch.setattr(bot, '_spot_feed', lambda: Feed())
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: {'B': pd.DataFrame({'open_time': [1.0]})})   # REST returns B, not C
    assert list(bot._fetch_market(['A', 'B', 'C'])) == ['A', 'B'] and seen == [(2, 3)]
