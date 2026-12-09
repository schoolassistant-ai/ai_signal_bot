// A35: tests of the dashboard Function's only gates (Access JWT, HMAC, staleness). No network: fetch is replaced; keys are made here.
// Run: node dashboard/tests/function.test.mjs [signed-body.json]   (tests/test_dashboard_function.py runs it under pytest)
import fs from 'fs';
import { webcrypto as wc, createHmac } from 'crypto';
import { onRequestGet } from '../functions/api/status.js';
import { verifyHmac, resetCertCache, _ageCertCacheForTest } from '../lib/auth.js';

const team = 'https://t.cloudflareaccess.com';
const kp = await wc.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['sign', 'verify']);
const other = await wc.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['sign', 'verify']);
let published = [{ ...(await wc.subtle.exportKey('jwk', kp.publicKey)), kid: 'k1' }];
let certFetches = 0;
globalThis.fetch = async () => { certFetches++; return { ok: true, json: async () => ({ keys: published }) }; };

const b64 = (o) => Buffer.from(typeof o === 'string' ? o : JSON.stringify(o)).toString('base64url');
async function jwt(claims, { kid = 'k1', alg = 'RS256', key = kp.privateKey } = {}) {
  const h = b64({ alg, kid }), c = b64(claims);
  const sig = await wc.subtle.sign('RSASSA-PKCS1-v1_5', key, new TextEncoder().encode(h + '.' + c));
  return h + '.' + c + '.' + Buffer.from(sig).toString('base64url');
}
const now = Math.floor(Date.now() / 1000);
const SECRET = 'k123';
function signed(snap) {
  const payload = JSON.stringify(snap);
  return JSON.stringify({ v: 1, payload, sig: createHmac('sha256', SECRET).update(payload).digest('hex') });
}
const fresh = signed({ schema: 1, generated_at: new Date(Date.now() - 60_000).toISOString().slice(0, 19) + 'Z', account: { mode: 'AUTO' } });
const old = signed({ schema: 1, generated_at: '2026-01-01T00:00:00Z' });
const future = signed({ schema: 1, generated_at: new Date(Date.now() + 3600_000).toISOString().slice(0, 19) + 'Z' });
const env = (body, sec = SECRET) => ({ TEAM_DOMAIN: team, ACCESS_AUD: 'aud1', STATUS_EXPORT_HMAC_SECRET: sec, DASH: { get: async () => (body === null ? null : { text: async () => body }) } });
const req = (t) => new Request('https://x/api/status', { headers: t ? { 'Cf-Access-Jwt-Assertion': t } : {} });
const good = await jwt({ aud: ['aud1'], iss: team, exp: now + 600 });
const call = async (t, e) => { const r = await onRequestGet({ request: req(t), env: e }); return { status: r.status, body: await r.json() }; };

const cases = [];
const check = (name, got, want) => cases.push([name, JSON.stringify(got), JSON.stringify(want)]);

check('no token', (await call(null, env(fresh))).status, 401);
check('garbage token', (await call('a.b', env(fresh))).status, 401);
check('alg none', (await call(b64({ alg: 'none', kid: 'k1' }) + '.' + b64({ aud: ['aud1'], iss: team, exp: now + 600 }) + '.', env(fresh))).status, 401);
check('alg HS256', (await call(await jwt({ aud: ['aud1'], iss: team, exp: now + 600 }, { alg: 'HS256' }), env(fresh))).status, 401);
check('signed by another key', (await call(await jwt({ aud: ['aud1'], iss: team, exp: now + 600 }, { key: other.privateKey }), env(fresh))).status, 401);
check('unknown kid', (await call(await jwt({ aud: ['aud1'], iss: team, exp: now + 600 }, { kid: 'zz' }), env(fresh))).status, 401);
check('wrong aud', (await call(await jwt({ aud: ['x'], iss: team, exp: now + 600 }), env(fresh))).status, 401);
check('wrong iss', (await call(await jwt({ aud: ['aud1'], iss: 'https://evil.cloudflareaccess.com', exp: now + 600 }), env(fresh))).status, 401);
check('expired', (await call(await jwt({ aud: ['aud1'], iss: team, exp: now - 5 }), env(fresh))).status, 401);
check('no exp', (await call(await jwt({ aud: ['aud1'], iss: team }), env(fresh))).status, 401);
check('nbf in the future', (await call(await jwt({ aud: ['aud1'], iss: team, exp: now + 600, nbf: now + 3600 }), env(fresh))).status, 401);
check('no snapshot', (await call(good, env(null))).status, 404);
check('wrong secret', (await call(good, env(fresh, 'other'))).status, 502);
const t = JSON.parse(fresh); t.payload = t.payload.replace('AUTO', 'MANUAL');
check('tampered payload', (await call(good, env(JSON.stringify(t)))).status, 502);
const nh = JSON.parse(fresh); nh.sig = 'zz' + nh.sig.slice(2);
check('non-hex sig', (await call(good, env(JSON.stringify(nh)))).status, 502);
check('unreadable object', (await call(good, env('{not json'))).status, 502);
const bad = { v: 1, payload: '{x', sig: createHmac('sha256', SECRET).update('{x').digest('hex') };
check('signed but unparsable payload', (await call(good, env(JSON.stringify(bad)))).status, 502);
const ok = await call(good, env(fresh));
check('good', [ok.status, ok.body.stale, ok.body.snap.account.mode], [200, false, 'AUTO']);
check('old snapshot is stale', (await call(good, env(old))).body.stale, true);
const six = signed({ schema: 1, generated_at: new Date(Date.now() - 6 * 60_000).toISOString().slice(0, 19) + 'Z', account: { mode: 'AUTO' } });
const four = signed({ schema: 1, generated_at: new Date(Date.now() - 4 * 60_000).toISOString().slice(0, 19) + 'Z', account: { mode: 'AUTO' } });
check('6 minutes old is stale (5 min limit)', (await call(good, env(six))).body.stale, true);
check('4 minutes old is fresh', (await call(good, env(four))).body.stale, false);
const slow = signed({ schema: 1, interval_s: 600, generated_at: new Date(Date.now() - 15 * 60_000).toISOString().slice(0, 19) + 'Z', account: { mode: 'AUTO' } });
const slowStale = signed({ schema: 1, interval_s: 600, generated_at: new Date(Date.now() - 21 * 60_000).toISOString().slice(0, 19) + 'Z', account: { mode: 'AUTO' } });
check('600 s interval: 15 minutes old is fresh (limit 2x interval)', (await call(good, env(slow))).body.stale, false);
check('600 s interval: 21 minutes old is stale', (await call(good, env(slowStale))).body.stale, true);
check('future snapshot is stale', (await call(good, env(future))).body.stale, true);
check('empty secret never verifies', await verifyHmac('{}', createHmac('sha256', '').update('{}').digest('hex'), ''), false);

// optional: a body signed by the Python exporter verifies here (the two sides agree on the format)
if (process.argv[2]) {
  const py = fs.readFileSync(process.argv[2], 'utf8');
  const r = await call(good, env(py));
  check('python-signed body', r.status, 200);
}

// key rotation through the refetch-on-unknown-kid branch (warm cache, > 60 s old): exactly one extra fetch, then accepted;
// a second unknown kid within 60 s triggers no further fetch
{
  resetCertCache();
  await call(good, env(fresh));                                  // warms the cache with k1
  const k3 = await wc.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['sign', 'verify']);
  published = [{ ...(await wc.subtle.exportKey('jwk', kp.publicKey)), kid: 'k1' }, { ...(await wc.subtle.exportKey('jwk', k3.publicKey)), kid: 'k3' }];
  _ageCertCacheForTest(120_000);
  const f0 = certFetches;
  check('refetch branch: rotated kid accepted', (await call(await jwt({ aud: ['aud1'], iss: team, exp: now + 600 }, { kid: 'k3', key: k3.privateKey }), env(fresh))).status, 200);
  check('refetch branch: one extra fetch', certFetches - f0, 1);
  const f1 = certFetches;
  check('refetch branch: unknown kid within 60 s', (await call(await jwt({ aud: ['aud1'], iss: team, exp: now + 600 }, { kid: 'nope' }), env(fresh))).status, 401);
  check('refetch branch: no further fetch within 60 s', certFetches - f1, 0);
}

// key rotation: the new kid is fetched once more, then accepted
const k2 = await wc.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['sign', 'verify']);
published = [{ ...(await wc.subtle.exportKey('jwk', k2.publicKey)), kid: 'k2' }];
resetCertCache();
const before = certFetches;
check('rotated key accepted', (await call(await jwt({ aud: ['aud1'], iss: team, exp: now + 600 }, { kid: 'k2', key: k2.privateKey }), env(fresh))).status, 200);
check('certs fetched once for it', certFetches - before, 1);

let fail = 0;
for (const [name, got, want] of cases) {
  const pass = got === want;
  if (!pass) fail++;
  console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${pass ? '' : ` got ${got} want ${want}`}`);
}
console.log(fail ? `FUNCTION TESTS: ${fail} FAILED` : `FUNCTION TESTS: ${cases.length} PASSED`);
process.exit(fail ? 1 : 0);
