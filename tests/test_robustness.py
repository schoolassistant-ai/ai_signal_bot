"""Tests for the robustness fixes approved after the audit (TEST_REPORT.md M1/M2/M3/M5):
  M1: the retrain background thread must never die silently on an exception.
  M2: Model.load() must be atomic - a failed reload must not leave a mixed old/new model.
  M3: bot.main()'s startup sequence must survive a universe-fetch or Telegram failure.
  M5: an open signal whose symbol has no data for NO_DATA_CYCLES consecutive cycles must be
      force-closed in the bot layer (and the user layer, if taken) instead of staying a zombie.
None of this touches features/models/thresholds/signal-selection/SL-TP-48h logic."""
import os
import shutil
from datetime import datetime, timedelta

import pandas as pd
import pytest

import bot
import config
import trades
from model import Model


class _SyncThread:
    """Runs the thread's target synchronously, so tests are deterministic (no real threading)."""
    def __init__(self, target=None, daemon=None, **kwargs):
        self._target = target

    def start(self):
        self._target()


class _NoOpThread:
    """Never actually starts the target - used for the commands() thread, which is an infinite
    polling loop and must not run during a unit test."""
    def __init__(self, target=None, daemon=None, **kwargs):
        pass

    def start(self):
        pass


class _StopLoop(Exception):
    pass


# ---------------- M2: Model.load() atomicity ----------------

def test_model_load_is_atomic_on_partial_failure(tmp_path, monkeypatch):
    good_dir = tmp_path / 'good'
    good_dir.mkdir()
    for f in ('meta.json', 'model_L.txt', 'model_S.txt'):
        shutil.copy(os.path.join(config.BUNDLED_MODEL_DIR, f), good_dir / f)

    m = Model()
    monkeypatch.setattr(m, '_dir', lambda: str(good_dir))
    m.load()
    old_mL, old_thrL, old_features, old_dir = m.mL, m.thrL, m.features, m.dir

    bad_dir = tmp_path / 'bad'
    bad_dir.mkdir()
    shutil.copy(os.path.join(config.BUNDLED_MODEL_DIR, 'meta.json'), bad_dir / 'meta.json')
    shutil.copy(os.path.join(config.BUNDLED_MODEL_DIR, 'model_L.txt'), bad_dir / 'model_L.txt')
    (bad_dir / 'model_S.txt').write_text('not a real lightgbm model file')

    monkeypatch.setattr(m, '_dir', lambda: str(bad_dir))
    with pytest.raises(Exception):
        m.load()

    # must still be exactly the previously loaded, working model - no mixed old/new state
    assert m.dir == old_dir
    assert m.thrL == old_thrL
    assert m.features == old_features
    assert m.mL is old_mL


# ---------------- M1: retrain job exception safety ----------------

def test_maybe_retrain_job_survives_subprocess_crash(monkeypatch):
    monkeypatch.setattr(bot.threading, 'Thread', _SyncThread)
    monkeypatch.setattr(config, 'AUTO_RETRAIN', True)
    monkeypatch.setattr(config, 'RETRAIN_DAYS', -1)
    bot.RETRAIN['running'] = False
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(bot.subprocess, 'run', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('subprocess crashed')))

    bot.maybe_retrain()  # must not raise

    assert bot.RETRAIN['running'] is False
    assert any('خطأ غير متوقع' in s for s in sent)


def test_maybe_retrain_job_survives_model_reload_failure(monkeypatch):
    monkeypatch.setattr(bot.threading, 'Thread', _SyncThread)
    monkeypatch.setattr(config, 'AUTO_RETRAIN', True)
    monkeypatch.setattr(config, 'RETRAIN_DAYS', -1)
    bot.RETRAIN['running'] = False
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    class FakeCompleted:
        returncode = 0
        stderr = ''
    monkeypatch.setattr(bot.subprocess, 'run', lambda *a, **k: FakeCompleted())
    monkeypatch.setattr(bot.MODEL, 'load', lambda: (_ for _ in ()).throw(RuntimeError('corrupt model file')))

    bot.maybe_retrain()  # must not raise

    assert bot.RETRAIN['running'] is False
    assert any('فشل تحميله' in s for s in sent)


# ---------------- M3: guarded startup sequence ----------------

def test_main_startup_survives_universe_and_telegram_failures(monkeypatch):
    monkeypatch.setattr(bot.threading, 'Thread', _NoOpThread)
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: (_ for _ in ()).throw(RuntimeError('net down')))

    def fail_send(text, reply_markup=None):
        raise RuntimeError('telegram down')
    monkeypatch.setattr(bot.telegram, 'send', fail_send)
    monkeypatch.setattr(bot.time, 'sleep', lambda s: (_ for _ in ()).throw(_StopLoop()))
    monkeypatch.delenv('RUN_NOW', raising=False)

    # both the universe fetch and the startup Telegram message fail; main() must still reach
    # the scheduling loop (signaled by _StopLoop from the patched time.sleep) instead of crashing.
    with pytest.raises(_StopLoop):
        bot.main()


# ---------------- M5: stale/no-data signal force-close ----------------

def test_stale_symbol_force_closes_after_consecutive_no_data_cycles(monkeypatch):
    sig = trades.new_signal('ZZZUSDT', 'ZZZ', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=1),
                            100.0, 1.0, 0.5, None)
    sig['user_status'] = 'taken'
    bot.STATE['open'].append(sig)

    btc_df = pd.DataFrame({'time': [datetime.utcnow()], 'close': [1.0]})
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: [])
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {'BTCUSDT': btc_df})
    monkeypatch.setattr(bot.F, 'btc_frame', lambda df: object())
    edits = []
    monkeypatch.setattr(bot.telegram, 'edit_message', lambda mid, text, reply_markup=None: edits.append(text) or True)
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: 1)

    for _ in range(bot.NO_DATA_CYCLES - 1):
        bot.run_cycle()
        assert sig['remaining'] > 0
        assert sig in bot.STATE['open']

    bot.run_cycle()  # the Nth consecutive miss

    assert sig['remaining'] == 0
    assert sig['exit'] == 'NODATA'
    assert sig not in bot.STATE['open']
    assert any(c['id'] == sig['id'] for c in bot.STATE['closed'])
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_reason'] == 'nodata'
    assert any('مفيش بيانات' in t for t in edits)


def test_symbol_recovering_data_resets_no_data_counter(monkeypatch):
    sig = trades.new_signal('ZZZUSDT', 'ZZZ', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=1),
                            100.0, 1.0, 0.5, None)
    sig['user_status'] = 'taken'
    bot.STATE['open'].append(sig)

    now = datetime.utcnow()
    btc_df = pd.DataFrame({'time': [now], 'close': [1.0]})
    zzz_df = pd.DataFrame([{'time': now - timedelta(hours=1), 'open': 100.0, 'high': 100.5,
                            'low': 99.5, 'close': 100.2}])
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: [])
    monkeypatch.setattr(bot.F, 'btc_frame', lambda df: object())
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setattr(bot.telegram, 'edit_message', lambda *a, **k: True)

    # miss a few cycles (fewer than the threshold), then recover
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {'BTCUSDT': btc_df})
    for _ in range(bot.NO_DATA_CYCLES - 1):
        bot.run_cycle()
    assert sig['no_data_count'] == bot.NO_DATA_CYCLES - 1

    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {'BTCUSDT': btc_df, 'ZZZUSDT': zzz_df})
    bot.run_cycle()
    assert sig['no_data_count'] == 0
    assert sig in bot.STATE['open']
    assert sig['remaining'] > 0
