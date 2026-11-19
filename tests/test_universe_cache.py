"""UNIVERSE_DISK_CACHE (default OFF): the last good universe is always written to DATA_DIR/universe_cache.json; with the flag ON it is used (max age 24 h) when the first
fetch after a restart fails (a ban), and the real fetch is retried every cycle. Flag off / old / corrupt / invalid file / rows already in memory = exactly the old behaviour."""
import json
import os
import time

import pytest

import binance
import bot
import config


def row(sym, base):
    return dict(symbol=sym, base=base, tick=0.01, qv=9e6, futures=sym, step_size=1.0, min_notional=5.0)


ROWS = [row('BTCUSDT', 'BTC'), row('AAAUSDT', 'AAA')] + [row(f'C{i}USDT', f'C{i}') for i in range(25)]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'SPOT_FEED', 'off')
    monkeypatch.setattr(bot, 'UNIVERSE', {'rows': [], 'ts': 0})
    return tmp_path


def banned():
    raise binance.RateLimited('spot', time.time() + 900, 418)


def write(tmp, rows=ROWS, age_h=1.0, **over):
    d = {'version': bot.UNIVERSE_CACHE_VERSION, 'at': time.time() - age_h * 3600, 'cfg': bot._universe_cfg(), 'rows': rows}
    d.update(over)
    (tmp / 'universe_cache.json').write_text(json.dumps(d))


def test_default_is_off_and_listed():
    assert config.UNIVERSE_DISK_CACHE is False and 'UNIVERSE_DISK_CACHE' in config.FEATURE_FLAGS and config.UNIVERSE_CACHE_MAX_AGE_H == 24


def test_a_good_fetch_writes_the_cache_even_with_the_flag_off(env, monkeypatch):
    monkeypatch.setattr(binance, 'universe', lambda: ROWS)
    assert bot.refresh_universe(force=True) == ROWS
    d = json.load(open(env / 'universe_cache.json'))
    assert d['rows'] == ROWS and abs(d['at'] - time.time()) < 5 and not (env / 'universe_cache.json.tmp').exists()


def test_flag_off_a_banned_first_fetch_raises_exactly_as_before_even_with_a_fresh_file(env, monkeypatch):
    write(env)
    monkeypatch.setattr(binance, 'universe', banned)
    with pytest.raises(binance.RateLimited):
        bot.refresh_universe(force=True)
    assert bot.UNIVERSE['rows'] == []


def test_flag_on_a_banned_first_fetch_uses_the_saved_universe_and_retries_next_cycle(env, monkeypatch):
    monkeypatch.setattr(config, 'UNIVERSE_DISK_CACHE', True)
    write(env, age_h=5)
    monkeypatch.setattr(binance, 'universe', banned)
    assert bot.refresh_universe(force=True) == ROWS and bot.UNIVERSE['ts'] == 0
    calls = []
    monkeypatch.setattr(binance, 'universe', lambda: calls.append(1) or [row('BTCUSDT', 'BTC'), row('NEWUSDT', 'NEW')] + ROWS[2:])
    out = bot.refresh_universe()                                                # ts == 0: the next cycle asks the exchange again ...
    assert calls == [1] and [r['symbol'] for r in out][:2] == ['BTCUSDT', 'NEWUSDT'] and bot.UNIVERSE['ts'] > 0        # ... and the fresh answer replaces the saved one
    assert json.load(open(env / 'universe_cache.json'))['rows'][1]['symbol'] == 'NEWUSDT'


@pytest.mark.parametrize('how', ['old', 'corrupt', 'empty', 'no_btc', 'missing_fields', 'missing_file', 'future', 'other_version', 'other_config'])
def test_flag_on_an_unusable_file_degrades_as_today(env, monkeypatch, how):
    monkeypatch.setattr(config, 'UNIVERSE_DISK_CACHE', True)
    if how == 'old':
        write(env, age_h=24.5)
    elif how == 'corrupt':
        (env / 'universe_cache.json').write_text('{not json')
    elif how == 'empty':
        write(env, rows=[])
    elif how == 'no_btc':
        write(env, rows=[row('AAAUSDT', 'AAA')])
    elif how == 'missing_fields':
        write(env, rows=[dict(symbol='BTCUSDT')])
    elif how == 'future':
        write(env, age_h=-3)                                                    # a future-dated file (clock skew) never expires: refused
    elif how == 'other_version':
        write(env, version=99)
    elif how == 'other_config':
        write(env, cfg=dict(bot._universe_cfg(), exclude=['XYZ']))             # EXCLUDE / FUTURES_BASE / MIN_VOLUME_USD / FUTURES_ONLY changed since the file was written
    monkeypatch.setattr(binance, 'universe', banned)
    with pytest.raises(binance.RateLimited):
        bot.refresh_universe(force=True)
    assert bot.UNIVERSE['rows'] == []


def test_rows_already_in_memory_keep_the_old_stale_behaviour(env, monkeypatch):
    monkeypatch.setattr(config, 'UNIVERSE_DISK_CACHE', True)
    write(env, rows=[row('BTCUSDT', 'BTC'), row('OLDDISKUSDT', 'OLD')])
    bot.UNIVERSE.update(rows=ROWS, ts=0)
    monkeypatch.setattr(binance, 'universe', banned)
    with pytest.raises(binance.RateLimited):                                    # the caller (run_cycle) then falls back to the in-memory rows as it always did
        bot.refresh_universe()
    assert bot.UNIVERSE['rows'] == ROWS


def test_a_failed_write_never_raises(env, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', os.path.join(str(env), 'no', 'such\0dir'))
    monkeypatch.setattr(binance, 'universe', lambda: ROWS)
    assert bot.refresh_universe(force=True) == ROWS


def test_run_cycle_goes_on_with_the_saved_universe_when_the_flag_is_on(env, monkeypatch):
    """The call run_cycle makes: with the flag on and a ban, rows come back (no 'no universe' degrade); off, it raises into run_cycle's own handler as before."""
    monkeypatch.setattr(binance, 'universe', banned)
    write(env)
    with pytest.raises(binance.RateLimited):
        bot.refresh_universe()
    monkeypatch.setattr(config, 'UNIVERSE_DISK_CACHE', True)
    assert [r['symbol'] for r in bot.refresh_universe()][:2] == ['BTCUSDT', 'AAAUSDT']


def test_a_degraded_answer_never_replaces_a_good_cache(env, monkeypatch):
    monkeypatch.setattr(binance, 'universe', lambda: ROWS)
    bot.refresh_universe(force=True)
    good = (env / 'universe_cache.json').read_text()
    monkeypatch.setattr(binance, 'universe', lambda: [dict(row('BTCUSDT', 'BTC'))] + [dict(row(f'D{i}USDT', 'D'), futures=None) for i in range(30)])   # futures_bases() failed: no mapping
    bot.refresh_universe(force=True)
    assert (env / 'universe_cache.json').read_text() == good
    monkeypatch.setattr(binance, 'universe', lambda: [row('BTCUSDT', 'BTC')])                                                                  # a BTC-only stub
    bot.refresh_universe(force=True)
    assert (env / 'universe_cache.json').read_text() == good


def test_using_the_saved_universe_is_logged_at_error_level(env, monkeypatch, caplog):
    monkeypatch.setattr(config, 'UNIVERSE_DISK_CACHE', True)
    write(env)
    monkeypatch.setattr(binance, 'universe', banned)
    with caplog.at_level('ERROR'):
        bot.refresh_universe(force=True)
    assert any('using the universe saved on disk' in r.message and r.levelname == 'ERROR' for r in caplog.records)
