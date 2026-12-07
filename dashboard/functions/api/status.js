// A35 dashboard: GET /api/status (Cloudflare Pages Function). Read-only.
// 1) Cloudflare Access JWT (Cf-Access-Jwt-Assertion): RS256 signature against the team's certs, aud = ACCESS_AUD, iss = TEAM_DOMAIN, exp/nbf.
// 2) Reads status.json from the private R2 bucket through the binding DASH (never public).
// 3) HMAC-SHA256 over the payload TEXT with STATUS_EXPORT_HMAC_SECRET; a bad signature is rejected, a snapshot older than 15 minutes is marked stale.
// Environment (Pages project -> Settings): binding DASH (R2), variables TEAM_DOMAIN (https://<team>.cloudflareaccess.com), ACCESS_AUD,
// secret STATUS_EXPORT_HMAC_SECRET. Nothing else; no Binance, bot, Telegram or Railway access exists here.

const STALE_S = 15 * 60;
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

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', 'x-content-type-options': 'nosniff' },
  });
}

async function accessKeys(team) {
  const now = Date.now();
  if (certCache.keys && now - certCache.at < 3600_000) return certCache.keys;
  const r = await fetch(`${team}/cdn-cgi/access/certs`);
  if (!r.ok) throw new Error('certs');
  const body = await r.json();
  certCache = { at: now, keys: body.keys || [] };
  return certCache.keys;
}

async function verifyAccess(request, env) {
  const token = request.headers.get('Cf-Access-Jwt-Assertion');
  if (!token || !env.TEAM_DOMAIN || !env.ACCESS_AUD) return false;
  const parts = token.split('.');
  if (parts.length !== 3) return false;
  const header = JSON.parse(new TextDecoder().decode(b64urlToBytes(parts[0])));
  const claims = JSON.parse(new TextDecoder().decode(b64urlToBytes(parts[1])));
  if (header.alg !== 'RS256') return false;
  const jwk = (await accessKeys(env.TEAM_DOMAIN)).find((k) => k.kid === header.kid);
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

async function verifyHmac(payload, sigHex, secret) {
  if (!secret || typeof sigHex !== 'string' || !/^[0-9a-f]{64}$/.test(sigHex)) return false;
  const key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['verify']);
  const sig = new Uint8Array(sigHex.match(/../g).map((h) => parseInt(h, 16)));
  return crypto.subtle.verify('HMAC', key, sig, enc.encode(payload));   // constant-time compare inside Web Crypto
}

export async function onRequestGet({ request, env }) {
  try {
    if (!(await verifyAccess(request, env))) return json({ error: 'unauthorized' }, 401);
  } catch (e) {
    return json({ error: 'unauthorized' }, 401);
  }
  const obj = await env.DASH.get('status.json');
  if (!obj) return json({ error: 'no snapshot yet' }, 404);
  let body;
  try {
    body = JSON.parse(await obj.text());
  } catch (e) {
    return json({ error: 'snapshot unreadable' }, 502);
  }
  if (!(await verifyHmac(body.payload, body.sig, env.STATUS_EXPORT_HMAC_SECRET))) return json({ error: 'bad signature' }, 502);
  const snap = JSON.parse(body.payload);
  const gen = Date.parse(snap.generated_at);
  const age = Number.isFinite(gen) ? Math.round((Date.now() - gen) / 1000) : null;
  return json({ age_s: age, stale: age === null || age > STALE_S || age < -300, snap });   // a snapshot from the future (> 5 min clock skew) is not trusted either
}
