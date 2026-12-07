// A35 dashboard: Access JWT + HMAC verification (pure Web Crypto). Imported by functions/api/status.js; unit-tested by dashboard/tests/function.test.mjs.
const enc = new TextEncoder();
let certCache = { at: 0, keys: null };

function b64urlToBytes(s) {
  s = s.replace(/-/g, '+').replace(/_/g, '/');
  while (s.length % 4) s += '=';
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function accessKeys(team, force = false) {
  const now = Date.now();
  if (!force && certCache.keys && now - certCache.at < 3600_000) return certCache.keys;
  const r = await fetch(`${team}/cdn-cgi/access/certs`);
  if (!r.ok) throw new Error('certs');
  const body = await r.json();
  certCache = { at: now, keys: body.keys || [] };
  return certCache.keys;
}

export async function verifyAccess(request, env) {
  const token = request.headers.get('Cf-Access-Jwt-Assertion');
  if (!token || !env.TEAM_DOMAIN || !env.ACCESS_AUD) return false;
  const parts = token.split('.');
  if (parts.length !== 3) return false;
  const header = JSON.parse(new TextDecoder().decode(b64urlToBytes(parts[0])));
  const claims = JSON.parse(new TextDecoder().decode(b64urlToBytes(parts[1])));
  if (header.alg !== 'RS256') return false;
  let jwk = (await accessKeys(env.TEAM_DOMAIN)).find((k) => k.kid === header.kid);
  if (!jwk && Date.now() - certCache.at > 60_000) jwk = (await accessKeys(env.TEAM_DOMAIN, true)).find((k) => k.kid === header.kid);   // key rotation: refetch once (at most once a minute)
  if (!jwk) return false;
  const key = await crypto.subtle.importKey('jwk', jwk, { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['verify']);
  const ok = await crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, b64urlToBytes(parts[2]), enc.encode(parts[0] + '.' + parts[1]));
  if (!ok) return false;
  const now = Math.floor(Date.now() / 1000);
  const aud = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  if (!aud.includes(env.ACCESS_AUD)) return false;
  if (claims.iss !== env.TEAM_DOMAIN) return false;
  if (typeof claims.exp !== 'number' || claims.exp < now) return false;
  if (typeof claims.nbf === 'number' && claims.nbf > now + 60) return false;
  return true;
}

export async function verifyHmac(payload, sigHex, secret) {
  if (!secret || typeof sigHex !== 'string' || !/^[0-9a-f]{64}$/.test(sigHex)) return false;
  const key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['verify']);
  const sig = new Uint8Array(sigHex.match(/../g).map((h) => parseInt(h, 16)));
  return crypto.subtle.verify('HMAC', key, sig, enc.encode(payload));   // constant-time compare inside Web Crypto
}

export function _ageCertCacheForTest(ms) {
  certCache.at -= ms;
}

export function resetCertCache() {
  certCache = { at: 0, keys: null };
}
