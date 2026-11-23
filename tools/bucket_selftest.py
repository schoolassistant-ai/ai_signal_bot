"""Bucket self-test: write one tiny object, read it back, compare, delete it, confirm it is gone. Nothing else.

    railway run -s futures-trainer python tools/bucket_selftest.py

Uses the bucket variables of the environment it runs in (AWS_ENDPOINT_URL, AWS_S3_BUCKET_NAME, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_DEFAULT_REGION, S3_ADDRESSING).
Only keys under `selftest/` are ever touched (never `spot/`, never anything of the bot); the object is deleted at the end, also after a failed check. No secret value is printed.
Exit code 0 = every step passed (last line `BUCKET SELFTEST: PASS`), 1 = a step failed (last line `BUCKET SELFTEST: FAIL ...`).
"""
import hashlib
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
PREFIX = 'selftest/'
NEEDED = ('AWS_ENDPOINT_URL', 'AWS_S3_BUCKET_NAME', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_' + 'KEY')


def run(client, say=print, now=None, pid=None):
    """Returns True when every step passed. `client` needs put/get/head/delete (s3sigv4.S3Client)."""
    t = time.gmtime(time.time() if now is None else now)
    key = f'{PREFIX}{time.strftime("%Y%m%dT%H%M%SZ", t)}-{os.getpid() if pid is None else pid}.txt'
    assert key.startswith(PREFIX) and '..' not in key
    body = f'bucket selftest {key}\n'.encode()
    sha, md5 = hashlib.sha256(body).hexdigest(), hashlib.md5(body).hexdigest()
    ok, wrote = True, False
    try:
        say(f'1 put     {key} ({len(body)} bytes, sha256 {sha[:12]})')
        client.put(key, body)                                    # also checks the ETag against the md5 when the store returns one
        wrote = True
        say('  OK')
        say('2 head    object exists, size and ETag as sent')
        h = client.head(key)
        if h is None:
            raise AssertionError('HEAD says the object does not exist right after the PUT')
        low = {str(k).lower(): v for k, v in h.items()}
        if int(low.get('content-length', len(body))) != len(body):
            raise AssertionError(f'size differs: store {low.get("content-length")} vs sent {len(body)}')
        etag = str(low.get('etag', '')).strip('"')
        if len(etag) == 32 and etag.lower() != md5:
            raise AssertionError('ETag differs from the md5 of what was sent')
        say(f'  OK (etag {"matches md5" if len(etag) == 32 else "not a plain md5: size check only"})')
        say('3 get     read back, sha256 compared')
        got = client.get(key)
        if got is None or hashlib.sha256(got).hexdigest() != sha:
            raise AssertionError('the bytes read back differ from the bytes sent' if got is not None else 'GET says the object does not exist')
        say('  OK')
    except Exception as e:  # noqa: BLE001
        ok = False
        say(f'  FAILED: {e.__class__.__name__}: {e}')
    if wrote:
        try:
            say('4 delete  remove the test object')
            client.delete(key)
            if client.head(key) is not None or client.get(key) is not None:
                raise AssertionError('the object is still there after DELETE')
            say('  OK (gone)')
        except Exception as e:  # noqa: BLE001
            ok = False
            say(f'  FAILED: {e.__class__.__name__}: {e}  -> remove {key} by hand if it exists (bucket Files view)')
    say('BUCKET SELFTEST: PASS' if ok else 'BUCKET SELFTEST: FAIL (see the first FAILED line above)')
    return ok


def main(argv=None, env=None, client=None, say=print):
    e = os.environ if env is None else env
    if client is None:
        missing = [k for k in NEEDED if not e.get(k)]
        if missing:
            say('BUCKET SELFTEST: FAIL (missing variables: ' + ', '.join(missing) + ')')
            return 1
        import s3sigv4
        client = s3sigv4.S3Client.from_env(e)
        host = e['AWS_ENDPOINT_URL'].split('://', 1)[-1]
        say(f'bucket {e["AWS_S3_BUCKET_NAME"]} at {host}, region {e.get("AWS_DEFAULT_REGION") or "auto"}, addressing {client.addressing}'
            + ('' if client.addressing == 'virtual' else '  (Railway buckets are normally S3_ADDRESSING=virtual)'))
    return 0 if run(client, say) else 1


if __name__ == '__main__':
    sys.exit(main())
