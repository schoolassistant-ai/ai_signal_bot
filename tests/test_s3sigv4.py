"""SigV4 signing against the PUBLISHED AWS examples, plus the S3 client wiring (no network: an injected fake session). The credentials below are
the public example values from the AWS documentation, not real ones."""
import hashlib

import pytest

import s3sigv4 as S

AK = 'AKIAIOSFODNN7EXAMPLE'
SK = 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLE' + 'KEY'
EMPTY = hashlib.sha256(b'').hexdigest()
DATE = '20130524T000000Z'
HOST = 'examplebucket.s3.amazonaws.com'


def _sig(method, path, params, headers, payload_hash):
    return S.sign(method, path, params, headers, payload_hash, AK, SK, 'us-east-1', 's3', DATE)['signature']


def test_aws_docs_example_get_object_with_range():
    h = {'host': HOST, 'range': 'bytes=0-9', 'x-amz-content-sha256': EMPTY, 'x-amz-date': DATE}
    assert _sig('GET', '/test.txt', {}, h, EMPTY) == 'f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41'


def test_aws_docs_example_put_object_with_special_character_in_the_key():
    body = b'Welcome to Amazon S3.'
    ph = hashlib.sha256(body).hexdigest()
    assert ph == '44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072'
    h = {'date': 'Fri, 24 May 2013 00:00:00 GMT', 'host': HOST, 'x-amz-date': DATE, 'x-amz-storage-class': 'REDUCED_REDUNDANCY', 'x-amz-content-sha256': ph}
    assert _sig('PUT', '/test$file.text', {}, h, ph) == '98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd'


def test_aws_docs_example_get_bucket_lifecycle_sub_resource_query():
    h = {'host': HOST, 'x-amz-content-sha256': EMPTY, 'x-amz-date': DATE}
    assert _sig('GET', '/', {'lifecycle': ''}, h, EMPTY) == 'fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543'


def test_aws_docs_example_list_objects_with_two_query_parameters():
    h = {'host': HOST, 'x-amz-content-sha256': EMPTY, 'x-amz-date': DATE}
    assert _sig('GET', '/', {'max-keys': '2', 'prefix': 'J'}, h, EMPTY) == '34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7'


def test_aws_signature_v4_test_suite_get_vanilla():
    r = S.sign('GET', '/', {}, {'host': 'example.amazonaws.com', 'x-amz-date': '20150830T123600Z'}, EMPTY,
               'AKIDEXAMPLE', 'wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLE' + 'KEY', 'us-east-1', 'service', '20150830T123600Z')
    assert r['signature'] == '5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31'
    assert r['authorization'] == ('AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, SignedHeaders=host;x-amz-date, '
                                  'Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31')


class _Resp:
    def __init__(self, status=200, content=b'', headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}


class _Sess:
    def __init__(self, resp=None, boom=False):
        self.calls, self.resp, self.boom = [], resp or _Resp(), boom

    def request(self, method, url, data=None, headers=None, timeout=None):
        if self.boom:
            raise RuntimeError(f'connection failed for {headers}')
        self.calls.append((method, url, data, dict(headers)))
        return self.resp


def _client(sess, **kw):
    return S.S3Client('https://storage.example.com', 'bkt', AK, SK, region='auto', session=sess, clock=lambda: 1369353600, **kw)


def test_client_signs_path_and_virtual_style_requests_and_hides_the_secret():
    sess = _Sess()
    c = _client(sess)
    assert c.put('spot/v1/manifest.json', b'{}') == hashlib.sha256(b'{}').hexdigest()
    m, url, data, h = sess.calls[0]
    assert (m, url, data) == ('PUT', 'https://storage.example.com/bkt/spot/v1/manifest.json', b'{}')
    assert h['x-amz-date'] == '20130524T000000Z' and h['x-amz-content-sha256'] == hashlib.sha256(b'{}').hexdigest()
    assert h['Authorization'].startswith('AWS4-HMAC-SHA256 Credential=' + AK + '/20130524/auto/s3/aws4_request')
    assert SK not in h['Authorization'] and SK not in repr(c) and SK not in str(h)
    v = _client(_Sess(), addressing='virtual')
    v.get('a/b.txt')
    assert v.session.calls[0][1] == 'https://bkt.storage.example.com/a/b.txt'


def test_get_head_404_errors_and_secrets_never_leak_into_exceptions():
    assert _client(_Sess(_Resp(404))).get('x') is None and _client(_Sess(_Resp(404))).head('x') is None
    assert _client(_Sess(_Resp(200, b'abc'))).get('x') == b'abc'
    with pytest.raises(S.S3Error, match='HTTP 403'):
        _client(_Sess(_Resp(403))).put('x', b'1')
    with pytest.raises(S.S3Error) as ei:
        _client(_Sess(boom=True)).put('x', b'1')
    assert SK not in str(ei.value) and 'Authorization' not in str(ei.value) and 'RuntimeError' in str(ei.value)


def test_client_refuses_http_and_missing_credentials_and_from_env_reads_the_railway_names():
    with pytest.raises(S.S3Error):
        S.S3Client('http://x', 'b', AK, SK)
    with pytest.raises(S.S3Error):
        S.S3Client('https://x', 'b', '', SK)
    env = {S.ENV_ENDPOINT: 'https://e.example', S.ENV_BUCKET: 'b', S.ENV_ACCESS: AK, S.ENV_SECRET: SK, S.ENV_REGION: 'auto'}
    c = S.S3Client.from_env(env)
    assert c.bucket == 'b' and c.addressing == 'path'
    with pytest.raises(S.S3Error):
        S.S3Client.from_env({})


def test_delete_signs_a_delete_and_reports_deleted_gone_or_an_error():
    s = _Sess(_Resp(204))
    assert _client(s).delete('selftest/a.txt') is True
    m, url, data, h = s.calls[0]
    assert (m, url, data) == ('DELETE', 'https://storage.example.com/bkt/selftest/a.txt', None) and h['Authorization'].startswith('AWS4-HMAC-SHA256 Credential=' + AK)
    assert _client(_Sess(_Resp(200))).delete('x') is True and _client(_Sess(_Resp(404))).delete('x') is False
    with pytest.raises(S.S3Error, match='HTTP 403'):
        _client(_Sess(_Resp(403))).delete('x')
    with pytest.raises(S.S3Error) as ei:
        _client(_Sess(boom=True)).delete('x')
    assert SK not in str(ei.value)
