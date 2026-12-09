"""A52: needs_notice (one Telegram message per 'needs Ahmed' queue item, once each), the 5-minute healthchecks cache and the models panel's live/shadow fields. No network."""
import time

import config
import needs_notice as NN
import status_export as se
from test_status_export import _build, _facts, NOW

CSV = ('id,kind,title,priority,status,created,eta,needs_ahmed,note\n'
       'Q-1,run,"Run A",1,QUEUED,2026-12-07,-,no,fine\n'
       'Q-8,review,"Live review 12-20",2,QUEUED,2026-12-09,-,yes,"NEEDS (Ahmed 12-20): approve or stop. Recommend: approve."\n'
       'Q-9,run,"Entry checks",3,WAITING_AHMED,2026-12-09,-,no,"NEEDS (Ahmed): start it"\n')


def _setup(tmp_path, monkeypatch, on=True):
    p = tmp_path / 'q.csv'
    p.write_text(CSV, encoding='utf-8')
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'NEEDS_AHMED_NOTICE', on)
    return str(p)


def test_sends_each_item_once(tmp_path, monkeypatch):
    p = _setup(tmp_path, monkeypatch)
    got = []
    assert NN.maybe_send(lambda t: got.append(t) or True, p) == 2
    assert len(got) == 2 and 'Q-8' in got[0] and 'Recommend' in got[0] and 'Q-9' in got[1]
    assert NN.maybe_send(lambda t: got.append(t) or True, p) == 0 and len(got) == 2


def test_changed_note_resends_and_failed_send_retries(tmp_path, monkeypatch):
    p = _setup(tmp_path, monkeypatch)
    assert NN.maybe_send(lambda t: False, p) == 0
    got = []
    assert NN.maybe_send(lambda t: got.append(t) or True, p) == 2
    (tmp_path / 'q.csv').write_text(CSV.replace('approve or stop', 'approve or stop NOW'), encoding='utf-8')
    assert NN.maybe_send(lambda t: got.append(t) or True, p) == 1


def test_flag_off_sends_nothing(tmp_path, monkeypatch):
    p = _setup(tmp_path, monkeypatch, on=False)
    assert NN.maybe_send(lambda t: 1 / 0, p) == 0
    assert config.NEEDS_AHMED_NOTICE is False



def test_hc_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(se, 'read_healthchecks', lambda s: calls.append(1) or ({'x': 1}, None))
    se._HC.update(at=0.0, val=None)
    se._hc_cached(None)
    se._hc_cached(None)
    assert len(calls) == 1
    se._HC['at'] = time.time() - se.HC_CACHE_S - 1
    se._hc_cached(None)
    assert len(calls) == 2
    se._hc_cached(object())              # a test session bypasses the cache
    assert len(calls) == 3


def test_models_fields():
    snap = _build(facts=_facts(books=[dict(id='champion', status='champion', feed='spot', all=dict(n=12, mean=0.1, win=0.5), rate=0.02, gaps=0, drift=False),
                         dict(id='fut1', status='challenger', feed='futures', all=dict(n=40, mean=-0.1, win=0.4), rate=0.02, gaps=0, drift=False)],
                  pairs=[dict(id='fut1', hours=240, chall=dict(n=35))], promotion_min=dict(min_days=14.0, min_trades=60)))
    live, sh = snap['models']['books']
    assert live['role'] == 'live' and live['days'] is None and live['min_days'] is None
    assert sh['role'] == 'shadow' and sh['days'] == 10.0 and sh['trades_window'] == 35 and sh['min_days'] == 14.0 and sh['min_trades'] == 60
    assert tuple(sh) == se.BOOK_KEYS


def test_send_returning_none_is_retried(tmp_path, monkeypatch):
    p = _setup(tmp_path, monkeypatch)
    assert NN.maybe_send(lambda t: None, p) == 0
    got = []
    assert NN.maybe_send(lambda t: got.append(t) or 7, p) == 2


def test_state_write_failure_stops_the_flood(tmp_path, monkeypatch):
    p = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(NN, '_save', lambda st: False)
    got = []
    assert NN.maybe_send(lambda t: got.append(t) or 7, p) == 1 and len(got) == 1


def test_runner_cannot_flip_a_retired_book_back(tmp_path):
    import registry
    reg = registry.Registry(str(tmp_path)) if hasattr(registry, 'Registry') else None
    if reg is None:
        return
    import pytest
    reg._entries.append(dict(id='x1', status='retired'))
    with pytest.raises(registry.RegistryError):
        reg.set_status('x1', 'suspended', by='runner')
