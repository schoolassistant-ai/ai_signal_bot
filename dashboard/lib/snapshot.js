// A35/A70: reads status.json from the private R2 bucket, checks its HMAC and staleness. Used by /api/status and /api/widget, each after its own Access check.
import { verifyHmac } from './auth.js';

const STALE_S = 5 * 60;

export async function readSnapshot(env) {
  const obj = await env.DASH.get('status.json');
  if (!obj) return { error: 'no snapshot yet', status: 404 };
  let body;
  try {
    body = JSON.parse(await obj.text());
  } catch (e) {
    return { error: 'snapshot unreadable', status: 502 };
  }
  if (!(await verifyHmac(body.payload, body.sig, env.STATUS_EXPORT_HMAC_SECRET))) return { error: 'bad signature', status: 502 };
  let snap;
  try {
    snap = JSON.parse(body.payload);
  } catch (e) {
    return { error: 'snapshot unreadable', status: 502 };
  }
  const gen = Date.parse(snap.generated_at);
  const age = Number.isFinite(gen) ? Math.round((Date.now() - gen) / 1000) : null;
  const iv = Number.isFinite(snap.interval_s) ? Math.min(Math.max(snap.interval_s, 0), 3600) : 0;
  const limit = Math.max(STALE_S, 2 * iv);
  return { age_s: age, stale: age === null || age > limit || age < -300, snap };   // a snapshot from the future (> 5 min clock skew) is not trusted either
}
