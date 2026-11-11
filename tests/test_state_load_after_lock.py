"""T0.2c: state.json must be read AFTER the single-instance lock is held. If an old instance overlaps
and the new one waits on the lock, the old one's final save (open signals + shutdown marker) must be
what the new one starts from - never the copy it read at import time."""
import json

import bot
import instance_lock
import trades


def _write_state(path, state):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(state, f)


def _restore(monkeypatch):
    """Put module globals back after a test (bot is imported once for the whole session)."""
    snap = dict(bot.STATE)
    monkeypatch.setattr(bot, '_STARTUP_SHUTDOWN_AT', bot._STARTUP_SHUTDOWN_AT)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', bot._STARTUP_MODE_RESET)
    monkeypatch.setattr(trades, 'LOAD_WARNING', trades.LOAD_WARNING)
    yield_snap = snap
    return yield_snap


def test_state_written_while_waiting_for_the_lock_is_what_the_new_instance_uses(monkeypatch, tmp_path):
    path = tmp_path / 'state.json'
    monkeypatch.setattr(trades, 'PATH', str(path))
    snap = _restore(monkeypatch)
    try:
        _write_state(path, {'open': [], 'closed': [], 'mode': 'MANUAL'})  # what the new instance read at import
        bot.STATE.clear(); bot.STATE.update(trades.load()); bot.STATE['mode'] = 'MANUAL'
        same_object = bot.STATE
        handle = object()

        def acquire(timeout_seconds=60, **kw):
            # the OLD instance finishes its cycle and saves its final state + marker while we wait
            _write_state(path, {'open': [{'id': 'BTCUSDT-1', 'symbol': 'BTCUSDT'}], 'closed': [], 'mode': 'AUTO',
                                '_last_shutdown_reason': 'deploy', '_last_shutdown_at': '2026-11-11T10:00:00'})
            return handle
        monkeypatch.setattr(instance_lock, 'acquire', acquire)

        assert bot._startup_under_lock() is handle
        assert bot.STATE is same_object                                   # reloaded in place
        assert [o['id'] for o in bot.STATE['open']] == ['BTCUSDT-1']      # the old instance's final save
        assert bot.STATE['mode'] == 'MANUAL'                              # still always starts MANUAL
        assert bot._STARTUP_MODE_RESET == ('AUTO', 'deploy')
        assert bot._STARTUP_SHUTDOWN_AT == '2026-11-11T10:00:00'
        assert '_last_shutdown_reason' not in bot.STATE and '_last_shutdown_at' not in bot.STATE
    finally:
        bot.STATE.clear(); bot.STATE.update(snap)


def test_lock_failure_does_not_touch_the_state(monkeypatch, tmp_path):
    path = tmp_path / 'state.json'
    monkeypatch.setattr(trades, 'PATH', str(path))
    snap = _restore(monkeypatch)
    try:
        _write_state(path, {'open': [{'id': 'X-1'}], 'closed': []})
        before = dict(bot.STATE)
        monkeypatch.setattr(instance_lock, 'acquire', lambda timeout_seconds=60, **kw: None)
        assert bot._startup_under_lock() is None
        assert dict(bot.STATE) == before
    finally:
        bot.STATE.clear(); bot.STATE.update(snap)


def test_no_marker_in_the_fresh_file_means_no_resume_candidate(monkeypatch, tmp_path):
    path = tmp_path / 'state.json'
    monkeypatch.setattr(trades, 'PATH', str(path))
    snap = _restore(monkeypatch)
    try:
        _write_state(path, {'open': [], 'closed': [], 'mode': 'AUTO'})  # hard kill: mode AUTO, no marker
        monkeypatch.setattr(instance_lock, 'acquire', lambda timeout_seconds=60, **kw: object())
        bot._startup_under_lock()
        assert bot._STARTUP_MODE_RESET == ('AUTO', None) and bot._STARTUP_SHUTDOWN_AT is None
        assert bot.STATE['mode'] == 'MANUAL'
    finally:
        bot.STATE.clear(); bot.STATE.update(snap)


def test_stale_load_warning_is_cleared_when_the_fresh_read_is_clean(monkeypatch, tmp_path):
    path = tmp_path / 'state.json'
    monkeypatch.setattr(trades, 'PATH', str(path))
    snap = _restore(monkeypatch)
    try:
        monkeypatch.setattr(trades, 'LOAD_WARNING', 'state.json was corrupted (import-time read)')
        _write_state(path, {'open': [], 'closed': []})
        monkeypatch.setattr(instance_lock, 'acquire', lambda timeout_seconds=60, **kw: object())
        bot._startup_under_lock()
        assert trades.LOAD_WARNING is None
    finally:
        bot.STATE.clear(); bot.STATE.update(snap)


def test_main_block_uses_startup_under_lock_before_signal_handler_and_main():
    src = open(bot.__file__, encoding='utf-8').read().split("if __name__ == '__main__':")[-1]
    assert src.index('_startup_under_lock()') < src.index('signal.signal') < src.rindex('main()')
    assert 'instance_lock.acquire' not in src  # acquire only via the helper, so the reload can't be skipped


def test_a_failing_reload_releases_the_lock_and_leaves_the_state_alone(monkeypatch, tmp_path):
    import pytest
    monkeypatch.setattr(trades, 'PATH', str(tmp_path / 'state.json'))
    snap = _restore(monkeypatch)
    try:
        handle, released = object(), []
        before = dict(bot.STATE)
        monkeypatch.setattr(instance_lock, 'acquire', lambda timeout_seconds=60, **kw: handle)
        monkeypatch.setattr(instance_lock, 'release', lambda h: released.append(h))
        monkeypatch.setattr(trades, 'load', lambda: (_ for _ in ()).throw(OSError('disk')))
        with pytest.raises(OSError):
            bot._startup_under_lock()
        assert released == [handle] and dict(bot.STATE) == before
    finally:
        bot.STATE.clear(); bot.STATE.update(snap)
