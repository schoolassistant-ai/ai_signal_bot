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


def test_binance_get_retries_through_418_and_429_then_succeeds(monkeypatch):
    calls = {'n': 0}

    def fake_get(url, params=None, timeout=15):
        calls['n'] += 1
        if calls['n'] <= 2:
            return _FakeResp(418 if calls['n'] == 1 else 429)
        return _FakeResp(200, {'ok': True})
    monkeypatch.setattr(binance.S, 'get', fake_get)
    monkeypatch.setattr(binance.time, 'sleep', lambda s: None)

    result = binance._get('/api/v3/ping')
    assert result == {'ok': True}
    assert calls['n'] == 3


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


# ---------------- state.json corruption: NO backup/recovery exists today (a real finding) ----------------

def test_corrupted_state_json_crashes_load_with_no_recovery(tmp_path, monkeypatch):
    """FINDING (Section G): trades.load() has no corruption/backup recovery at all. Since
    bot.py does `STATE = trades.load()` at MODULE IMPORT TIME, a corrupted or truncated
    /data/state.json (e.g. a disk hiccup, a crash mid-write on a filesystem where os.replace
    isn't atomic, or external interference) crashes the entire bot at startup with no fallback -
    not just a degraded cycle. Reproduced directly against trades.load(), not a synthetic mock."""
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', os.path.join(str(tmp_path), 'state.json'))
    with open(trades.PATH, 'w') as f:
        f.write('{"open": [')  # truncated / corrupted JSON

    with pytest.raises(json.JSONDecodeError):
        trades.load()


def test_empty_state_json_crashes_load_with_no_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', os.path.join(str(tmp_path), 'state.json'))
    open(trades.PATH, 'w').close()  # empty file

    with pytest.raises(json.JSONDecodeError):
        trades.load()


# ---------------- disk write failing ----------------

def test_save_failure_propagates_uncaught_to_the_caller(tmp_path, monkeypatch):
    """FINDING (Section G, same root cause as above): trades.save() has no try/except either, and
    none of its ~10 call sites in bot.py wrap it in one. A transient disk-full/permission error on
    save() would propagate all the way up and crash whichever cycle/command triggered it (and, for
    the run_cycle() call sites, the whole hourly cycle - not just that one signal)."""
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    bad_path = os.path.join(str(tmp_path), 'nonexistent_subdir', 'state.json')
    monkeypatch.setattr(trades, 'PATH', bad_path)

    with pytest.raises(OSError):
        trades.save({'open': [], 'closed': []})
