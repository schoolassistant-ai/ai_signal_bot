"""tools/bucket_selftest.py against an in-memory fake bucket (no network)."""
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import bucket_selftest as B  # noqa: E402


class Fake:
    def __init__(self, corrupt=False, keep=False, etag_bad=False):
        self.d, self.corrupt, self.keep, self.etag_bad, self.log = {}, corrupt, keep, etag_bad, []

    def put(self, key, data):
        self.log.append(('put', key))
        self.d[key] = data
        return hashlib.sha256(data).hexdigest()

    def head(self, key):
        self.log.append(('head', key))
        if key not in self.d:
            return None
        return {'Content-Length': str(len(self.d[key])), 'ETag': '"' + ('0' * 32 if self.etag_bad else hashlib.md5(self.d[key]).hexdigest()) + '"'}

    def get(self, key):
        self.log.append(('get', key))
        v = self.d.get(key)
        return v + b'x' if (v is not None and self.corrupt) else v

    def delete(self, key):
        self.log.append(('delete', key))
        if not self.keep:
            self.d.pop(key, None)
        return True


def test_a_healthy_bucket_passes_leaves_nothing_behind_and_only_touches_selftest():
    f, out = Fake(), []
    assert B.run(f, out.append, now=1_700_000_000, pid=7) is True
    assert out[-1] == 'BUCKET SELFTEST: PASS' and f.d == {}
    keys = {k for _, k in f.log}
    assert keys == {'selftest/20231114T221320Z-7.txt'} and all(k.startswith('selftest/') and not k.startswith('spot/') for k in keys)
    assert [op for op, _ in f.log][:3] == ['put', 'head', 'get'] and f.log[3][0] == 'delete'


def test_corrupt_readback_bad_etag_and_a_stuck_object_fail_and_the_object_is_still_deleted_when_possible():
    out = []
    f = Fake(corrupt=True)
    assert B.run(f, out.append) is False and f.d == {} and out[-1].startswith('BUCKET SELFTEST: FAIL') and any('differ' in x for x in out)
    out = []
    assert B.run(Fake(etag_bad=True), out.append) is False and any('ETag differs' in x for x in out)
    out = []
    g = Fake(keep=True)
    assert B.run(g, out.append) is False and any('still there' in x and 'FAILED' in x for x in out) and any('by hand' in x for x in out)


def test_put_failure_stops_before_any_delete_and_missing_variables_fail_without_printing_values():
    class Boom(Fake):
        def put(self, key, data):
            raise RuntimeError('HTTP 403')
    out, b = [], Boom()
    assert B.run(b, out.append) is False and ('delete' not in [op for op, _ in b.log]) and any('HTTP 403' in x for x in out)
    out = []
    assert B.main(env={'AWS_ENDPOINT_URL': 'https://e.example'}, say=out.append) == 1 and 'missing variables' in out[-1] and 'https://e.example' not in out[-1]
    src = open(B.__file__, encoding='utf-8').read()
    assert "'spot/" not in src and '"spot/' not in src and 'import bot' not in src and 'import execution' not in src
