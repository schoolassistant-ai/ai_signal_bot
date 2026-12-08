"""A41: the status export reads the brain's monthly files from the trainer bucket (STATUS_EXPORT_BRAIN, default off). GET only, keys under
research/brain/ only, sha256 + size checked, hourly cache, cooldown after a failure, the repo copies stay the fallback. No network."""
import hashlib
import json

import pytest

import config
import status_export as SE

STUDIES = b'id,title,family,status,verdict,opened,decided,prereg,results,next_step,log\nS-1,R-model v3,F-R,open,,2026-12-08,,research/PREREG.md,,run,x\n'
QUEUE = (b'id,kind,title,priority,status,created,eta,needs_ahmed,note\n'
         b'Q-1,study,Funding regime https://evil.example/x?k=1,1,queued,2026-12-08,2026-12-20,no,research/autopilot/2026-12/A.md\n')


def _latest(files, **over):
    d = dict(schema=1, kind='brain-month', month='2026-12', created_at='2026-12-08T10:00:00Z',
             files={n: dict(key=f'research/brain/2026-12/{n}', sha256=hashlib.sha256(b).hexdigest(), size=len(b)) for n, b in files.items()})
    d.update(over)
    return json.dumps(d).encode()


class _C:
    def __init__(self, objs, fail=None):
        self.objs, self.fail, self.calls, self.caps = objs, fail, [], []

    def get_capped(self, key, max_bytes, deadline_s):
        self.calls.append(('GET', key))
        if self.fail:
            raise self.fail
        self.caps.append(max_bytes)
        return self.objs.get(key)                      # returns everything: the reader's own length check must still refuse it

    def get(self, key):
        raise AssertionError('the brain reader only uses the capped GET')

    def put(self, *a):
        raise AssertionError('the brain reader never writes')

    delete = head = put


def _bucket(**over):
    files = {'studies_rows.csv': STUDIES, 'brain_queue_rows.csv': QUEUE}
    objs = {f'research/brain/2026-12/{n}': b for n, b in files.items()}
    objs['research/brain/latest.json'] = _latest(files, **over)
    return objs


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(SE, '_BRAIN', {'at': 0.0, 'until': 0.0, 'files': None, 'error': None})


def test_reads_verifies_and_keeps_only_the_allowed_columns():
    c = _C(_bucket())
    out, err = SE.read_brain(c, now_s=1000.0)
    assert err is None
    assert c.calls == [('GET', 'research/brain/latest.json'), ('GET', 'research/brain/2026-12/studies_rows.csv'),
                       ('GET', 'research/brain/2026-12/brain_queue_rows.csv')]
    rows, e = out['brain']
    assert e is None and set(rows[0]) == set(SE.FILES['brain'][1]) and 'note' not in rows[0]
    assert rows[0]['title'] == 'Funding regime [redacted]'                       # URLs never leave
    assert set(out['studies'][0][0]) == set(SE.FILES['studies'][1]) and out['studies'][0][0]['id'] == 'S-1'


def test_hourly_cache_and_cooldown_after_a_failure():
    c = _C(_bucket())
    SE.read_brain(c, now_s=1000.0)
    SE.read_brain(c, now_s=1000.0 + SE.BRAIN_REFRESH_S - 1)
    assert len(c.calls) == 3                                                    # cached
    bad = _C({}, fail=RuntimeError('net'))
    out, err = SE.read_brain(bad, now_s=1000.0 + SE.BRAIN_REFRESH_S + 1)
    assert err == 'RuntimeError' and out['brain'][0][0]['id'] == 'Q-1'          # the last good rows are kept
    out, err = SE.read_brain(bad, now_s=1000.0 + SE.BRAIN_REFRESH_S + 60)
    assert err == 'RuntimeError' and len(bad.calls) == 1                        # nothing requested during the cooldown


@pytest.mark.parametrize('objs,err', [
    ({}, 'no_latest'),
    ({'research/brain/latest.json': b'x' * (SE.BRAIN_MAX_LATEST + 1)}, 'too_big'),
    ({'research/brain/latest.json': json.dumps({'schema': 2, 'kind': 'brain-month', 'files': {}}).encode()}, 'latest_schema'),
    ({'research/brain/latest.json': b'not json'}, 'JSONDecodeError'),
])
def test_bad_latest(objs, err):
    assert SE.read_brain(_C(objs), now_s=1.0) == (None, err)


def test_keys_outside_the_prefix_tampered_or_resized_files_are_refused():
    objs = _bucket()
    lat = json.loads(objs['research/brain/latest.json'])
    for key in ('spot/latest.json', 'research/brain/../spot/x', 'research/brain//x', 'research/brain/latest.json', 7, None):
        lat2 = json.loads(json.dumps(lat))
        lat2['files']['studies_rows.csv']['key'] = key
        objs2 = dict(objs, **{'research/brain/latest.json': json.dumps(lat2).encode()})
        SE._BRAIN.update(until=0.0)
        c = _C(objs2)
        assert SE.read_brain(c, now_s=1.0)[1] == 'bad_entry_studies' and all(k.startswith('research/brain/') for _, k in c.calls)
    SE._BRAIN.update(until=0.0)
    tampered = dict(objs, **{'research/brain/2026-12/brain_queue_rows.csv': QUEUE.replace(b'queued', b'paused')})
    assert SE.read_brain(_C(tampered), now_s=1.0)[1] == 'integrity_brain'
    SE._BRAIN.update(until=0.0)
    lat['files']['brain_queue_rows.csv']['size'] = SE.BRAIN_MAX_FILE + 1
    assert SE.read_brain(_C(dict(objs, **{'research/brain/latest.json': json.dumps(lat).encode()})), now_s=1.0)[1] == 'bad_size_brain'


def test_run_once_is_off_by_default_and_uses_the_bucket_rows_when_on(monkeypatch, tmp_path):
    puts = []

    class _Up:
        def put(self, key, body):
            puts.append(json.loads(json.loads(body)['payload']))
    monkeypatch.setattr(SE, 'read_account', lambda syms: (None, 'skipped'))
    monkeypatch.setattr(SE, 'read_healthchecks', lambda s=None: (None, 'skipped'))
    monkeypatch.setenv('STATUS_EXPORT_HMAC_SECRET', 'k' * 32)
    c = _C(_bucket())
    assert config.STATUS_EXPORT_BRAIN is False
    SE.run_once(lambda: {}, client=_Up(), root=str(tmp_path), brain_client=c)
    assert c.calls == [] and 'brain_bucket' not in puts[-1]['errors'] and puts[-1]['errors'].get('brain') == 'missing'
    monkeypatch.setattr(config, 'STATUS_EXPORT_BRAIN', True)
    SE.run_once(lambda: {}, client=_Up(), root=str(tmp_path), brain_client=c)
    snap = puts[-1]
    assert snap['brain'][0]['id'] == 'Q-1' and snap['research']['studies'][0]['id'] == 'S-1'
    assert 'brain' not in snap['errors'] and 'brain_bucket' not in snap['errors'] and set(snap) == set(SE.TOP_KEYS)


def test_run_once_reports_a_missing_configuration(monkeypatch, tmp_path):
    puts = []

    class _Up:
        def put(self, key, body):
            puts.append(json.loads(json.loads(body)['payload']))
    monkeypatch.setattr(SE, 'read_account', lambda syms: (None, 'skipped'))
    monkeypatch.setattr(SE, 'read_healthchecks', lambda s=None: (None, 'skipped'))
    monkeypatch.setattr(config, 'STATUS_EXPORT_BRAIN', True)
    for k in SE.BRAIN_ENV:
        monkeypatch.delenv(k, raising=False)
    SE.run_once(lambda: {}, client=_Up(), root=str(tmp_path))
    assert puts[-1]['errors']['brain_bucket'] == 'not_configured'


def test_caps_are_passed_and_a_longer_body_than_declared_is_refused():
    c = _C(_bucket())
    SE.read_brain(c, now_s=1.0)
    assert c.caps == [SE.BRAIN_MAX_LATEST, len(STUDIES), len(QUEUE)]
    objs = _bucket()
    objs['research/brain/2026-12/studies_rows.csv'] = STUDIES + b'S-2,x,F,open,,,,,,,\n'     # more bytes than latest.json declares
    SE._BRAIN.update(until=0.0, files=None, at=0.0)
    assert SE.read_brain(_C(objs), now_s=1.0)[1] == 'too_big'


def test_capped_get_error_maps_to_too_big_and_bad_utf8_by_class():
    import s3sigv4
    SE._BRAIN.update(until=0.0)
    assert SE.read_brain(_C({}, fail=s3sigv4.S3TooBig('GET x: larger than the cap')), now_s=1.0)[1] == 'too_big'
    bad = b'id,kind\n\xff\xfe,x\n'
    files = {'studies_rows.csv': bad, 'brain_queue_rows.csv': QUEUE}
    objs = {f'research/brain/2026-12/{n}': b for n, b in files.items()}
    objs['research/brain/latest.json'] = _latest(files)
    SE._BRAIN.update(until=0.0)
    assert SE.read_brain(_C(objs), now_s=1.0)[1] == 'UnicodeDecodeError'


def test_a_latest_without_month_still_reads():
    objs = _bucket()
    lat = json.loads(objs['research/brain/latest.json'])
    del lat['month']
    objs['research/brain/latest.json'] = json.dumps(lat).encode()
    assert SE.read_brain(_C(objs), now_s=1.0)[1] is None


class _Resp:
    def __init__(self, body, status=200, cl=True):
        self.status_code, self.body, self.closed = status, body, False
        self.headers = {'Content-Length': str(len(body))} if cl else {}

    def iter_content(self, n):
        for i in range(0, len(self.body), 4):
            yield self.body[i:i + 4]

    def close(self):
        self.closed = True


class _Sess:
    def __init__(self, resp):
        self.resp, self.kw = resp, None

    def request(self, method, url, data=None, headers=None, timeout=None, stream=False):
        self.kw = dict(method=method, stream=stream)
        return self.resp


@pytest.mark.parametrize('cl', [True, False])
def test_s3_get_capped_stops_at_the_cap(cl):
    import s3sigv4
    r = _Resp(b'x' * 100, cl=cl)
    c = s3sigv4.S3Client('https://h', 'b', 'a', 's', session=_Sess(r), clock=lambda: 0)
    with pytest.raises(s3sigv4.S3TooBig):
        c.get_capped('k', 10)
    assert r.closed and c.session.kw == {'method': 'GET', 'stream': True}
    assert s3sigv4.S3Client('https://h', 'b', 'a', 's', session=_Sess(_Resp(b'abc')), clock=lambda: 0).get_capped('k', 10) == b'abc'
    assert s3sigv4.S3Client('https://h', 'b', 'a', 's', session=_Sess(_Resp(b'', 404)), clock=lambda: 0).get_capped('k', 10) is None
