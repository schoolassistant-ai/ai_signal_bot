// A70: GET /api/widget - the iPhone widget's JSON (Cloudflare Pages Function). Read-only: GET only, one R2 read, nothing to write to.
// Gate: a SEPARATE Cloudflare Access application on the path /api/widget whose only policy is "Service Auth" for one service token; its AUD is
// ACCESS_AUD_WIDGET. A browser login has the other AUD and is refused here, and the widget token cannot open the rest of the site.
// Returns only the snapshot's `widget` block (STATUS_EXPORT_WIDGET on the bot) plus its age.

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
    if (!(await verifyAccess(request, { TEAM_DOMAIN: env.TEAM_DOMAIN, ACCESS_AUD: env.ACCESS_AUD_WIDGET }))) return json({ error: 'unauthorized' }, 401);
  } catch (e) {
    return json({ error: 'unauthorized' }, 401);
  }
  const r = await readSnapshot(env);
  if (r.error) return json({ error: r.error }, r.status);
  if (!r.snap.widget) return json({ error: 'widget data is off (STATUS_EXPORT_WIDGET)' }, 404);
  return json({ age_s: r.age_s, stale: r.stale, generated_at: r.snap.generated_at, widget: r.snap.widget });
}
