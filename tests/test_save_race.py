"""T0.10: trades.save() must survive engines mutating signals concurrently (no lock held by the
writers) and two saves running at once: no failed save, no torn state.json."""
import json
import os
import sys
import threading

import pytest

import trades


@pytest.fixture(autouse=True)
def _isolated_state_path(tmp_path, monkeypatch):
    # never let these tests write to a real DATA_DIR/state.json (safety review finding 3)
    monkeypatch.setattr(trades, 'PATH', str(tmp_path / 'state.json'))


def _state(n=40):
    return {'open': [{'id': f'S{i}', 'f': {f'k{j}': j for j in range(30)}} for i in range(n)], 'closed': []}


def test_concurrent_mutation_never_fails_a_save(monkeypatch):
    st = _state()
    stop = threading.Event()
    errors = []

    def writer():
        i = 0
        while not stop.is_set():
            sig = st['open'][i % len(st['open'])]
            key = f'live_{i % 7}'
            sig['f'][key] = i          # grows the dict ...
            sig['f'].pop(key, None)    # ... and shrinks it again
            i += 1

    ths = [threading.Thread(target=writer, daemon=True) for _ in range(1)]
    old_si = sys.getswitchinterval()
    sys.setswitchinterval(1e-4)  # maximise interleaving
    for t in ths:
        t.start()
    try:
        for i in range(3000):
            try:
                if i % 500 == 0:
                    trades.save(st)        # real file write (slow on Windows: every 500th)
                else:
                    trades._serialize(st)  # the racy part, every iteration
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))
                break
    finally:
        stop.set()
        for t in ths:
            t.join()
        sys.setswitchinterval(old_si)
    assert not errors, errors[:1]
    with open(trades.PATH) as f:
        assert len(json.load(f)['open']) == 40  # parses: not torn


def test_two_concurrent_saves_do_not_clobber_the_tmp_file():
    st = _state(10)
    errors = []

    def saver():
        for _ in range(60):
            try:
                trades.save(st)
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))
                return
    ths = [threading.Thread(target=saver) for _ in range(4)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert not errors, errors[:1]
    with open(trades.PATH) as f:
        json.load(f)
    assert not os.path.exists(trades.PATH + '.tmp')


def test_persistent_runtimeerror_is_raised_after_bounded_retries(monkeypatch):
    calls = {'n': 0}

    def boom(*a, **k):
        calls['n'] += 1
        raise RuntimeError('dictionary changed size during iteration')
    monkeypatch.setattr(trades.json, 'dumps', boom)
    with pytest.raises(RuntimeError):
        trades.save(_state(2))
    assert 2 <= calls['n'] <= 10


def test_retry_recovers_after_one_transient_runtimeerror(monkeypatch):
    real = trades.json.dumps
    calls = {'n': 0}

    def flaky(*a, **k):
        calls['n'] += 1
        if calls['n'] == 1:
            raise RuntimeError('dictionary changed size during iteration')
        return real(*a, **k)
    monkeypatch.setattr(trades.json, 'dumps', flaky)
    trades.save(_state(2))
    assert calls['n'] == 2


def test_deterministic_mutation_during_serialization_is_retried():
    """A signal dict that grows exactly once WHILE json iterates it (the T0.9 race, forced):
    the old json.dump-to-file raised 'dictionary changed size'; now the pass is retried."""
    sig = {'a': 1, 'b': 2}

    class Grower(dict):
        fired = False

        def items(self):
            for k, v in list(super().items()):
                if not Grower.fired:
                    Grower.fired = True
                    super().__setitem__('late', 1)   # grows while the C iterator is live
                    raise RuntimeError('dictionary changed size during iteration')
                yield k, v

    Grower.fired = False
    st = {'open': [Grower(sig)], 'closed': []}
    trades.save(st)
    with open(trades.PATH) as f:
        assert json.load(f)['open'][0]['late'] == 1
