"""T0.11a: the G2 simulation history is ONE canonical, tracked, sha256-pinned file."""
import hashlib
import os
import pickle

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, 'fixtures', 'longrun_cache.pkl')
SHA = os.path.join(HERE, 'fixtures', 'longrun_cache.sha256')
ROOT = os.path.dirname(HERE)


def test_cache_matches_the_committed_sha256():
    expected = open(SHA, encoding='utf-8').read().split()[0].lower()
    assert len(expected) == 64
    assert hashlib.sha256(open(CACHE, 'rb').read()).hexdigest() == expected


def test_cache_is_not_gitignored_and_holds_the_expected_symbols_and_enough_hours():
    ignore = open(os.path.join(ROOT, '.gitignore'), encoding='utf-8').read().splitlines()
    assert not [ln for ln in ignore if ln.strip() in ('tests/fixtures/longrun_cache.pkl', 'tests/fixtures/', '*.pkl')]
    data = pickle.load(open(CACHE, 'rb'))
    assert set(data) >= {'BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'DOGEUSDT', 'LINKUSDT', 'ADAUSDT'}
    assert len(data['BTCUSDT']) >= 24 * 7 * 8


def test_simulation_loader_refuses_a_cache_with_a_different_hash(tmp_path, monkeypatch):
    import test_long_run_simulation as sim
    other = tmp_path / 'x.pkl'
    other.write_bytes(b'not the canonical file')
    monkeypatch.setattr(sim, 'CACHE_PATH', str(other))
    try:
        sim._load_history()
    except AssertionError as e:
        assert 'do not regenerate' in str(e)
    else:
        raise AssertionError('a cache with another hash must be refused')
