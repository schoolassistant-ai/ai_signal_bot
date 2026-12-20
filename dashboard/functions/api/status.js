// A35 dashboard: GET /api/status (Cloudflare Pages Function). Read-only.
// 1) Cloudflare Access JWT (Cf-Access-Jwt-Assertion): RS256 signature against the team's certs, aud = ACCESS_AUD, iss = TEAM_DOMAIN, exp/nbf.
// 2) Reads status.json from the private R2 bucket through the binding DASH (never public).
// 3) HMAC-SHA256 over the payload TEXT with STATUS_EXPORT_HMAC_SECRET; a bad signature is rejected, a snapshot older than max(5 minutes, 2 x its own interval_s) is marked stale (QA #17).
// Environment (Pages project -> Settings): binding DASH (R2), variables TEAM_DOMAIN (https://<team>.cloudflareaccess.com), ACCESS_AUD,
// secret STATUS_EXPORT_HMAC_SECRET. Nothing else; no Binance, bot, Telegram or Railway access exists here.

import { verifyAccess } from '../../lib/auth.js';
import { readSnapshot } from '../../lib/snapshot.js';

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
  const r = await readSnapshot(env);
  if (r.error) return json({ error: r.error }, r.status);
  return json({ age_s: r.age_s, stale: r.stale, snap: r.snap });
}
