# Read-only monitoring dashboard: one page (design only)
2026-12-07. The short version of `docs/DESIGN_DASHBOARD.md`. That file holds the full data path, the verified Cloudflare limits and the build sketch. Option A was decided by Ahmed on 2026-12-01. Nothing is built.

**What it shows (one phone page, no buttons):**
1. **Now:** mode; open live positions (symbol, side, entry, SL, unrealised R); open count vs MAX_OPEN_LIVE; today's R vs the daily limit (the same number as `/s`); age of the last hourly cycle and of the last SL-watchdog tick.
2. **Equity:** equity vs baseline and floor (as %), rolling-100 average R vs its threshold, balance-read failure streak. One chart over time.
3. **Reconciler (A32, new):** the last `/reconcile` or daily result: time, crit/warn/info counts, the findings list, request weight. Green when there are no findings, red when there is a crit.
4. **Models:** the live champion, shadow challengers with hypothetical R, and the monthly-job status.
5. **Feeds:** the spot feed check marks (from `/spotfeed`), the weight decision block (from `/weight`), and the futrec healthcheck state (from healthchecks.io, as a link only).

**Where it runs:**
- **In the bot:** a read-only export thread (`STATUS_EXPORT_ENABLED`, default off). Every 5 minutes it copies the fields under `trades.LOCK`, builds `status.json` from a fixed allow-list (a test pins the key set), signs it with HMAC, and uploads it to a PRIVATE Cloudflare R2 bucket using a write-only key for that one bucket. Data flows one way: bot → bucket → page.
- **The page:** a static Cloudflare Pages site plus one Function. The Function reads the object through an R2 binding, checks the HMAC and the age (a snapshot older than 15 min shows a red STALE banner), and serves it to the page.
- **Login:** Cloudflare Access, with a one-time PIN sent to Ahmed's e-mail only. The Function also validates the Access token.

**Cost:** $0. Measured against the Cloudflare free tiers verified on 2026-12-01:
- Pages: 500 builds a month.
- Workers: 100k requests a day.
- R2: 10 GB and 1M writes a month. We use about 9k writes a month and a few hundred reads.

Still to confirm before building: the Access free-plan user count (we need 1), and the 10 ms CPU limit per request with the JWT and HMAC checks.

**No keys exposed:**
- The page never talks to Binance, the bot, the state file or Telegram.
- The snapshot contains no qty and no $ by default; no order IDs, client IDs, chat IDs, account IDs, URLs or environment values. The allow-list test fails if a new field appears.
- The R2 credential can only write to that one bucket. The HMAC secret exists only in Railway and in the Function's secrets.
- If the site is fully compromised, an attacker can read the allow-listed snapshot only. A fake snapshot is rejected without the HMAC secret, and nothing leads back to the bot.

**Build tier:**
- Step 1, the export thread: HIGH-adjacent because it runs in the bot process. Flag off, safety review, one full matrix.
- Step 2, Cloudflare side: no trading code.

**Open for Ahmed:**
- R/% only, or dollars too behind a flag?
- Should the page include the last 50 Telegram messages?
- Should the reconciler result be pushed right after each run, or only every 5 minutes?
