// A70: the /api/widget gate and body. No network: fetch is replaced; keys are made here. Run: node dashboard/tests/widget.test.mjs
import { webcrypto as wc, createHmac } from 'crypto';
import { onRequestGet } from '../functions/api/widget.js';

const team = 'https://t.cloudflareaccess.com';
const kp = await wc.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['sign', 'verify']);
const jwk = { ...(await wc.subtle.exportKey('jwk', kp.publicKey)), kid: 'k1' };
globalThis.fetch = async () => ({ ok: true, json: async () => ({ keys: [jwk] }) });
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString('base64url');
const now = Math.floor(Date.now() / 1000);
async function jwt(aud) {
  const h = b64({ alg: 'RS256', kid: 'k1' });
  const c = b64({ aud: [aud], iss: team, exp: now + 600 });
  const sig = await wc.subtle.sign('RSASSA-PKCS1-v1_5', kp.privateKey, new TextEncoder().encode(h + '.' + c));
  return h + '.' + c + '.' + Buffer.from(sig).toString('base64url');
}
const testHmac = 'k123';
const signed = (snap) => {
  const payload = JSON.stringify(snap);
  return JSON.stringify({ v: 1, payload, sig: createHmac('sha256', testHmac).update(payload).digest('hex') });
};
const at = new Date(Date.now() - 60_000).toISOString().slice(0, 19) + 'Z';
const env = (snap, extra = {}) => ({
  TEAM_DOMAIN: team, ACCESS_AUD: 'browser', ACCESS_AUD_WIDGET: 'widget', STATUS_EXPORT_HMAC_SECRET: testHmac,
  DASH: { get: async () => ({ text: async () => signed(snap) }) }, ...extra,
});
const call = async (jwtText, e) => {
  const headers = jwtText ? { 'Cf-Access-Jwt-Assertion': jwtText } : {};
  const r = await onRequestGet({ request: new Request('https://x/api/widget', { headers }), env: e });
  return [r.status, await r.json()];
};

const full = { generated_at: at, account: { mode: 'AUTO' }, positions: [1], widget: { balance: 5 } };
const fails = [];
const check = (name, ok) => { if (!ok) fails.push(name); };
check('no token', (await call(null, env(full)))[0] === 401);
check('browser login refused', (await call(await jwt('browser'), env(full)))[0] === 401);
check('no widget aud configured', (await call(await jwt('widget'), env(full, { ACCESS_AUD_WIDGET: undefined })))[0] === 401);
check('flag off', (await call(await jwt('widget'), env({ generated_at: at })))[0] === 404);
const [status, body] = await call(await jwt('widget'), env(full));
check('good', status === 200 && body.widget.balance === 5 && body.stale === false);
check('only the widget block', Object.keys(body).sort().join() === 'age_s,generated_at,stale,widget');
if (fails.length) { console.error('FAIL', fails); process.exit(1); }
console.log('widget function: 6 checks OK');
