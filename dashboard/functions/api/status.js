// A35 dashboard: GET /api/status (Cloudflare Pages Function). Read-only.
// 1) Cloudflare Access JWT (Cf-Access-Jwt-Assertion): RS256 signature against the team's certs, aud = ACCESS_AUD, iss = TEAM_DOMAIN, exp/nbf.
// 2) Reads status.json from the private R2 bucket through the binding DASH (never public).
// 3) HMAC-SHA256 over the payload TEXT with STATUS_EXPORT_HMAC_SECRET; a bad signature is rejected, a snapshot older than max(5 minutes, 2 x its own interval_s) is marked stale (QA #17).
// Environment (Pages project -> Settings): binding DASH (R2), variables TEAM_DOMAIN (https://<team>.cloudflareaccess.com), ACCESS_AUD,
// secret STATUS_EXPORT_HMAC_SECRET. Nothing else; no Binance, bot, Telegram or Railway access exists here.

import { verifyAccess, verifyHmac } from '../../lib/auth.js';

const STALE_S = 5 * 60;

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', 'x-content-type-options': 'nosniff' },
  });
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
  let snap;
  try {
    snap = JSON.parse(body.payload);
  } catch (e) {
    return json({ error: 'snapshot unreadable' }, 502);
  }
  const gen = Date.parse(snap.generated_at);
  const age = Number.isFinite(gen) ? Math.round((Date.now() - gen) / 1000) : null;
  const iv = Number.isFinite(snap.interval_s) ? Math.min(Math.max(snap.interval_s, 0), 3600) : 0;
  const limit = Math.max(STALE_S, 2 * iv);
  return json({ age_s: age, stale: age === null || age > limit || age < -300, snap });   // a snapshot from the future (> 5 min clock skew) is not trusted either
}
