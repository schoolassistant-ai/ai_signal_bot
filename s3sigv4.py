"""Minimal AWS Signature Version 4 + an S3 object client (PUT / GET / HEAD / DELETE) on the standard library + requests (already a dependency). No boto3.
Pure signing code (no clock, no network) is separated from the client so it can be tested against the published AWS test vectors.

Credentials are only ever held in the client object; they never appear in a repr, an exception message or a log line (tests assert it).
Variable names are the ones Railway Buckets provide: AWS_ENDPOINT_URL, AWS_S3_BUCKET_NAME, AWS_DEFAULT_REGION and the access-key pair.
"""
import hashlib
import hmac
import os
import time
from urllib.parse import quote

EMPTY_SHA256 = hashlib.sha256(b'').hexdigest()
ALGO = 'AWS4-HMAC-SHA256'
ENV_ENDPOINT, ENV_BUCKET, ENV_REGION = 'AWS_ENDPOINT_URL', 'AWS_S3_BUCKET_NAME', 'AWS_DEFAULT_REGION'
ENV_ACCESS, ENV_SECRET = 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_' + 'KEY'


def _hmac(key, msg):
    return hmac.new(key, msg.encode('utf-8'), hashlib.sha256).digest()


def signing_key(secret, date, region, service):
    return _hmac(_hmac(_hmac(_hmac(('AWS4' + secret).encode('utf-8'), date), region), service), 'aws4_request')


def canonical_uri(path):
    """S3 style: each path segment is percent-encoded exactly once (unreserved characters kept), '/' kept."""
    return quote(path or '/', safe='/~')


def canonical_query(params):
    items = sorted((quote(str(k), safe='~'), quote(str(v), safe='~')) for k, v in (params or {}).items())
    return '&'.join(f'{k}={v}' for k, v in items)


def sign(method, path, params, headers, payload_hash, access_key, secret_key, region, service, amz_date):
    """headers: every header that will be SIGNED (must include host and x-amz-date, and x-amz-content-sha256 for S3).
    Returns dict(authorization, signature, canonical_request, string_to_sign, signed_headers)."""
    h = {k.lower().strip(): ' '.join(str(v).strip().split()) for k, v in headers.items()}
    names = sorted(h)
    canon_headers = ''.join(f'{n}:{h[n]}\n' for n in names)
    signed = ';'.join(names)
    creq = '\n'.join([method.upper(), canonical_uri(path), canonical_query(params), canon_headers, signed, payload_hash])
    date = amz_date[:8]
    scope = f'{date}/{region}/{service}/aws4_request'
    sts = '\n'.join([ALGO, amz_date, scope, hashlib.sha256(creq.encode('utf-8')).hexdigest()])
    sig = hmac.new(signing_key(secret_key, date, region, service), sts.encode('utf-8'), hashlib.sha256).hexdigest()
    auth = f'{ALGO} Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={sig}'
    return dict(authorization=auth, signature=sig, canonical_request=creq, string_to_sign=sts, signed_headers=signed)


class S3Error(RuntimeError):
    pass


class S3TooBig(S3Error):
    """get_capped: the object is larger than the caller's cap, or the download took longer than its deadline (nothing more is read)."""


class S3Client:
    """endpoint: https://host[:port]; addressing 'path' (endpoint/bucket/key) or 'virtual' (bucket.host/key). session: a requests-like object (tests inject one)."""

    def __init__(self, endpoint, bucket, access_key, secret_key, region='auto', addressing='path', session=None, clock=None, service='s3', timeout=60):
        if not (endpoint and bucket and access_key and secret_key):
            raise S3Error('bucket endpoint, name and credentials are required')
        if not endpoint.startswith('https://'):
            raise S3Error('the bucket endpoint must be https')
        if addressing not in ('path', 'virtual'):
            raise S3Error("addressing must be 'path' or 'virtual'")
        self._access, self._secret = access_key, secret_key
        self.endpoint, self.bucket, self.region, self.addressing, self.service, self.timeout = endpoint.rstrip('/'), bucket, region, addressing, service, timeout
        self.session = session
        self.clock = clock or time.time

    def __repr__(self):
        return f'S3Client({self.endpoint!r}, bucket={self.bucket!r}, region={self.region!r}, addressing={self.addressing!r})'

    @classmethod
    def from_env(cls, env=None, session=None):
        e = os.environ if env is None else env
        return cls(e.get(ENV_ENDPOINT, ''), e.get(ENV_BUCKET, ''), e.get(ENV_ACCESS, ''), e.get(ENV_SECRET, ''),
                   region=e.get(ENV_REGION) or 'auto', addressing=e.get('S3_ADDRESSING') or 'path', session=session)

    def _target(self, key):
        key = key.lstrip('/')
        scheme, host = self.endpoint.split('://', 1)
        if self.addressing == 'virtual':
            return f'{scheme}://{self.bucket}.{host}/{quote(key, safe="/~")}', f'{self.bucket}.{host}', '/' + key
        return f'{scheme}://{host}/{self.bucket}/{quote(key, safe="/~")}', host, f'/{self.bucket}/{key}'

    def _request(self, method, key, body=b'', stream=False):
        sess = self.session
        if sess is None:
            import requests
            sess = self.session = requests.Session()
        url, host, path = self._target(key)
        payload_hash = hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256
        amz_date = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(self.clock()))
        hdr = {'host': host, 'x-amz-date': amz_date, 'x-amz-content-sha256': payload_hash}
        s = sign(method, path, {}, hdr, payload_hash, self._access, self._secret, self.region, self.service, amz_date)
        send = {k: v for k, v in hdr.items() if k != 'host'}
        send['Authorization'] = s['authorization']
        try:
            if stream:
                return sess.request(method, url, data=None, headers=send, timeout=self.timeout, stream=True)
            return sess.request(method, url, data=body if body else None, headers=send, timeout=self.timeout)
        except Exception as e:  # noqa: BLE001
            raise S3Error(f'{method} {key}: network error {e.__class__.__name__}') from None

    def put(self, key, data):
        r = self._request('PUT', key, data)
        if r.status_code not in (200, 201, 204):
            raise S3Error(f'PUT {key}: HTTP {r.status_code}')
        etag = str((getattr(r, 'headers', None) or {}).get('ETag', (getattr(r, 'headers', None) or {}).get('etag', ''))).strip('"')
        if len(etag) == 32 and all(c in '0123456789abcdefABCDEF' for c in etag) and etag.lower() != hashlib.md5(data).hexdigest():       # a single-part PUT's ETag is the md5 of the body
            raise S3Error(f'PUT {key}: the store acknowledged different bytes (ETag mismatch)')
        return hashlib.sha256(data).hexdigest()

    def get(self, key):
        r = self._request('GET', key)
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise S3Error(f'GET {key}: HTTP {r.status_code}')
        return r.content

    def get_capped(self, key, max_bytes, deadline_s=30.0):
        """GET that never holds more than max_bytes in memory and never runs longer than deadline_s: Content-Length is checked first, then the
        body is streamed and the read stops (S3TooBig) once it passes the cap or the deadline. None on 404."""
        r = self._request('GET', key, stream=True)
        try:
            if r.status_code == 404:
                return None
            if r.status_code != 200:
                raise S3Error(f'GET {key}: HTTP {r.status_code}')
            cl = str((getattr(r, 'headers', None) or {}).get('Content-Length', '')).strip()
            if cl.isdigit() and int(cl) > max_bytes:
                raise S3TooBig(f'GET {key}: larger than the cap')
            buf, t0 = bytearray(), time.monotonic()
            for chunk in r.iter_content(65536):
                buf += chunk
                if len(buf) > max_bytes:
                    raise S3TooBig(f'GET {key}: larger than the cap')
                if time.monotonic() - t0 > deadline_s:
                    raise S3TooBig(f'GET {key}: slower than the deadline')
            return bytes(buf)
        finally:
            close = getattr(r, 'close', None)
            if close:
                close()

    def head(self, key):
        r = self._request('HEAD', key)
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise S3Error(f'HEAD {key}: HTTP {r.status_code}')
        return dict(r.headers)

    def delete(self, key):
        """Delete one object. Returns True when it was deleted, False when it was already gone (404). S3 answers 204 (some stores 200)."""
        r = self._request('DELETE', key)
        if r.status_code == 404:
            return False
        if r.status_code not in (200, 202, 204):
            raise S3Error(f'DELETE {key}: HTTP {r.status_code}')
        return True
