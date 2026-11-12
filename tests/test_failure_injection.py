"""Section G: failure injection. For each, confirm the bot neither crashes, loses state, nor
sends wrong messages - except where a real gap in error handling is found, which is reported
(not silently patched) per the task's rules.

Already covered elsewhere (not duplicated here): model files missing / corrupt partial retrain
(tests/test_robustness.py::test_model_load_is_atomic_on_partial_failure), retrain subprocess
crash and model-reload failure (test_robustness.py), one symbol missing / no data for N cycles
(test_robustness.py::test_stale_symbol_force_closes_after_consecutive_no_data_cycles), futures
endpoint down with spot still up (test_futures_scaling.py::test_futures_prices_unavailable_does_
not_block_signals), edit_message failing (test_production_bugs.py::test_failed_edit_on_expiry_is_
retried_next_cycle_not_dropped), liquidation-flush write failure (test_research.py).
"""
import json
import os
from datetime import datetime, timedelta

import pytest
import requests

import binance
import bot
import config
import research
import telegram
import trades


# ---------------- Binance HTTP failure modes ----------------

class _FakeResp:
    def __init__(self, status_code, json_data=None, text=''):
        self.status_code = status_code
        self._json = json_data or {}
        self.text = text

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f'{self.status_code}')


def test_binance_get_stops_on_418_and_429_and_resumes_only_after_the_backoff(monkeypatch):
    """T0.4e: replaces test_binance_get_retries_through_418_and_429_then_succeeds. Retrying INSIDE a 418/429 is what
    extended the 2026-11-12 ban (~800 requests in one cycle); now the first 418/429 stops all requests to that group
    until Retry-After / the backoff has passed."""
    calls = {'n': 0}
    clock = {'t': 5_000_000.0}

    def fake_get(url, params=None, timeout=15):
        calls['n'] += 1
        if calls['n'] == 1:
            return _FakeResp(418)
        return _FakeResp(200, {'ok': True})
    monkeypatch.setattr(binance.S, 'get', fake_get)
    monkeypatch.setattr(binance.time, 'sleep', lambda s: (_ for _ in ()).throw(AssertionError('slept inside a ban')))
    monkeypatch.setattr(binance, '_now', lambda: clock['t'])
    binance._BACKOFF.clear()

    with pytest.raises(binance.RateLimited):
        binance._get('/api/v3/ping')
    with pytest.raises(binance.RateLimited):
        binance._get('/api/v3/ping')
    assert calls['n'] == 1, 'nothing is sent while the ban/backoff is running'
    clock['t'] += config.BAN_DEFAULT_418_SECONDS + 1
    assert binance._get('/api/v3/ping') == {'ok': True}
    assert calls['n'] == 2
    binance._BACKOFF.clear()


def test_binance_get_raises_clear_error_when_every_base_sees_451(monkeypatch):
    def fake_get(url, params=None, timeout=15):
        return _FakeResp(451)
    monkeypatch.setattr(binance.S, 'get', fake_get)
    monkeypatch.setattr(binance.time, 'sleep', lambda s: None)

    with pytest.raises(RuntimeError, match='451'):
        binance._get('/api/v3/ping', bases=['https://a.example', 'https://b.example'], tries=1)


def test_binance_get_survives_repeated_timeouts_then_raises_clear_error(monkeypatch):
    def fake_get(url, params=None, timeout=15):
        raise requests.exceptions.Timeout('timed out')
    monkeypatch.setattr(binance.S, 'get', fake_get)
    monkeypatch.setattr(binance.time, 'sleep', lambda s: None)

    with pytest.raises(RuntimeError, match='Binance request failed'):
        binance._get('/api/v3/ping', tries=2)


# ---------------- Telegram HTTP failure modes ----------------

def test_telegram_send_retries_429_and_then_succeeds(monkeypatch):
    monkeypatch.setattr(config, 'DRY_RUN', False)
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', 'fake-token')
    calls = {'n': 0}

    class _R:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self._body = body
            self.text = json.dumps(body)

        def json(self):
            return self._body

    def fake_post(url, json=None, timeout=15):
        calls['n'] += 1
        if calls['n'] == 1:
            return _R(429, {'parameters': {'retry_after': 0}})
        return _R(200, {'result': {'message_id': 42}})
    monkeypatch.setattr(telegram.requests, 'post', fake_post)
    monkeypatch.setattr(telegram.time, 'sleep', lambda s: None)

    mid = telegram.send('hello')
    assert mid == 42
    assert calls['n'] == 2


def test_telegram_send_gives_up_cleanly_after_persistent_500(monkeypatch):
    monkeypatch.setattr(config, 'DRY_RUN', False)
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', 'fake-token')

    class _R:
        status_code = 500
        text = 'server error'

        def json(self):
            return {}
    monkeypatch.setattr(telegram.requests, 'post', lambda url, json=None, timeout=15: _R())
    monkeypatch.setattr(telegram.time, 'sleep', lambda s: None)

    assert telegram.send('hello') is None  # must return None, not raise - callers already handle this


# ---------------- liquidation websocket dropping repeatedly ----------------

def test_liquidation_ws_loop_reconnects_after_repeated_failures(monkeypatch):
    """_ws_loop must survive the websocket library raising repeatedly (dropped connection) and
    keep retrying, never propagate the exception out of the background thread's entry point."""
    attempts = {'n': 0}

    class _FakeWSApp:
        def __init__(self, url, on_message=None, on_error=None, on_open=None):
            pass

        def run_forever(self, ping_interval=180, ping_timeout=10):
            attempts['n'] += 1
            if attempts['n'] < 3:
                raise ConnectionError('dropped')
            raise SystemExit('test done')  # escape the infinite loop - _ws_loop's `except
            # Exception` (correctly) does not catch this, unlike StopIteration/other Exception
            # subclasses, which would otherwise be silently swallowed and spin forever.

    import types
    fake_module = types.ModuleType('websocket')
    fake_module.WebSocketApp = _FakeWSApp
    monkeypatch.setitem(__import__('sys').modules, 'websocket', fake_module)
    monkeypatch.setattr(research.time, 'sleep', lambda s: None)
    monkeypatch.setattr(research, 'RECONNECT_DELAY_SECONDS', 0, raising=False)

    with pytest.raises(SystemExit):
        research._ws_loop()  # the real reconnect loop - only escapes via our injected SystemExit
    assert attempts['n'] == 3, 'must have retried through the first 2 dropped-connection failures'


# ---------------- state.json corruption: G-1 fix - falls back to state.json.bak ----------------

def test_corrupted_state_json_falls_back_to_backup(tmp_path, monkeypatch):
    """G-1 fix: a corrupted/truncated state.json must no longer crash the bot at startup - it
    falls back to state.json.bak (rotated by save(), see below) and warns via trades.LOAD_WARNING
    (bot.py sends this to Telegram once it's up, since load() itself runs at module-import time,
    too early for Telegram)."""
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', os.path.join(str(tmp_path), 'state.json'))
    monkeypatch.setattr(trades, 'LOAD_WARNING', None)
    good = {'open': [{'id': 'A'}], 'closed': []}
    with open(trades.PATH + '.bak', 'w') as f:
        json.dump(good, f)
    with open(trades.PATH, 'w') as f:
        f.write('{"open": [')  # truncated / corrupted JSON

    st = trades.load()
    assert st == good
    assert trades.LOAD_WARNING and 'bak' in trades.LOAD_WARNING


def test_empty_state_json_falls_back_to_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', os.path.join(str(tmp_path), 'state.json'))
    monkeypatch.setattr(trades, 'LOAD_WARNING', None)
    good = {'open': [], 'closed': [{'id': 'B'}]}
    with open(trades.PATH + '.bak', 'w') as f:
        json.dump(good, f)
    open(trades.PATH, 'w').close()  # empty file

    st = trades.load()
    assert st == good
    assert trades.LOAD_WARNING


def test_missing_state_json_falls_back_to_backup_too(tmp_path, monkeypatch):
    """AUDIT v3 / Layer 6: save()'s own rotation is two separate os.replace() calls - rotate the
    old state.json to .bak, THEN move the new tmp file into place. A crash in the narrow window
    between those two calls leaves state.json genuinely MISSING (not corrupted) with a perfectly
    good .bak sitting right next to it. load()'s old 'file doesn't exist' branch returned an
    empty state immediately, without ever trying .bak - exactly the scenario save()'s own crash
    window can produce, silently discarding every open signal even though a valid backup exists."""
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', os.path.join(str(tmp_path), 'state.json'))
    monkeypatch.setattr(trades, 'LOAD_WARNING', None)
    good = {'open': [{'id': 'A'}], 'closed': []}
    with open(trades.PATH + '.bak', 'w') as f:
        json.dump(good, f)
    # state.json itself does not exist at all (simulates a crash between save()'s two renames)

    st = trades.load()

    assert st == good
    assert trades.LOAD_WARNING and 'bak' in trades.LOAD_WARNING


def test_a_genuinely_fresh_install_with_neither_file_stays_silent(tmp_path, monkeypatch):
    """Must not regress into warning on every brand-new deploy: with NEITHER state.json nor
    state.json.bak present at all (a real first-ever run, nothing in /data yet), load() returns
    an empty state exactly as before, with no LOAD_WARNING - there is nothing to recover from or
    warn about."""
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', os.path.join(str(tmp_path), 'state.json'))
    monkeypatch.setattr(trades, 'LOAD_WARNING', None)

    st = trades.load()

    assert st == {'open': [], 'closed': []}
    assert trades.LOAD_WARNING is None


def test_corrupted_state_json_with_no_usable_backup_starts_empty_instead_of_crashing(tmp_path, monkeypatch):
    """With no good backup to fall back to, load() must still never crash the bot - it starts
    with an empty (but valid) state and sets LOAD_WARNING loudly, instead of raising."""
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', os.path.join(str(tmp_path), 'state.json'))
    monkeypatch.setattr(trades, 'LOAD_WARNING', None)
    with open(trades.PATH, 'w') as f:
        f.write('not json at all')

    st = trades.load()
    assert st == {'open': [], 'closed': []}
    assert trades.LOAD_WARNING and 'EMPTY' in trades.LOAD_WARNING


def test_save_rotates_the_previous_state_json_to_bak_before_replacing_it(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', os.path.join(str(tmp_path), 'state.json'))

    trades.save({'open': [], 'closed': [], 'v': 1})
    trades.save({'open': [], 'closed': [], 'v': 2})

    assert json.load(open(trades.PATH)) == {'open': [], 'closed': [], 'v': 2}
    assert json.load(open(trades.PATH + '.bak')) == {'open': [], 'closed': [], 'v': 1}


# ---------------- disk write failing: G-2 fix - bot.py never lets save() crash a cycle ----------------

def test_save_failure_still_propagates_from_trades_save_itself(tmp_path, monkeypatch):
    """trades.save() itself is unchanged by the G-2 fix - it still raises on a real disk error.
    The fix is that every call site in bot.py now wraps it (bot.py's _safe_save(), covered in
    test_production_bugs.py / test_robustness.py), not that save() silently swallows failures."""
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    bad_path = os.path.join(str(tmp_path), 'nonexistent_subdir', 'state.json')
    monkeypatch.setattr(trades, 'PATH', bad_path)

    with pytest.raises(OSError):
        trades.save({'open': [], 'closed': []})


def test_safe_save_alerts_only_once_while_a_disk_failure_keeps_failing(monkeypatch):
    """AUDIT v3 / Layer 6: _safe_save() is called many times per cycle now (once per signal sent,
    once per testnet entry fill, ...), not just once at the end - without a dedup flag, a
    sustained failure (e.g. a genuinely full disk) would alert on every single one of those
    calls, not once per failing episode as the docstring claims."""
    monkeypatch.setattr(bot.trades, 'save', lambda st: (_ for _ in ()).throw(OSError('disk full')))
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot._safe_save()
    bot._safe_save()
    bot._safe_save()

    assert len(sent) == 1


def test_safe_save_alerts_again_on_a_new_failing_episode_after_a_successful_save(monkeypatch):
    monkeypatch.setattr(bot.trades, 'save', lambda st: (_ for _ in ()).throw(OSError('disk full')))
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot._safe_save()
    bot._safe_save()
    assert len(sent) == 1

    monkeypatch.setattr(bot.trades, 'save', lambda st: None)  # disk recovers
    assert bot._safe_save() is True

    monkeypatch.setattr(bot.trades, 'save', lambda st: (_ for _ in ()).throw(OSError('disk full again')))
    bot._safe_save()
    bot._safe_save()

    assert len(sent) == 2, 'a NEW failing episode after a successful save must alert again'
