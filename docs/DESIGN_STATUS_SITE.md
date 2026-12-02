# DESIGN NOTE (no code): read-only monitoring website
Phase 0, 2026-12-01. Goal: Ahmed (and nobody else) can see the bot's health in one page on a phone. NO controls, NO secrets.

## 1. What it shows
1. Live status: mode, open positions (symbol, side, entry, SL, qty, unrealised R), today's closed R vs the daily limit (e.g. -1.2R of -3R), count open vs MAX_OPEN_LIVE, last hourly cycle time, SL watchdog tick age.
2. Equity vs floor: wallet/equity line, baseline, floor (baseline x 0.85), rolling-100 average R vs -0.10 threshold, B3 balance-fail streak. One chart: equity and floor over time.
3. Models: the live champion (name, thresholds, since when), the shadow challengers (up to 3) with their hypothetical R, signal rate vs band, gaps.
4. Research/tournament: status of the monthly job (last run, verdict, published or not), tournament standings once that exists.
5. Monitors (DESIGN_RECONCILIATION_MONITORS.md): each invariant green/red with last-checked time.
6. Reconciliation: last daily result, the differences table, a trend of "live R minus replay R".

## 2. Data path (the site never talks to Binance and never touches the bot)
The bot (or a small exporter process) writes ONE static file per refresh, `status.json`, containing only the fields above - an explicit allow-list built in one function, with a unit test that fails when a new key appears (same idea as broadcast `_view`). It is pushed one-way to object storage (the Railway Bucket the monthly job already uses, or a Cloudflare R2 / S3 bucket) every 5 minutes by the exporter. The site is a static page that reads `status.json` plus a few history files (`equity.csv`, `monitors.json`, `recon/YYYY-MM-DD.json`). No server code runs on the trading host. Write credentials for the bucket live only on the exporter; the site holds none.
Never exported: API keys, tokens, chat ids, the watchdog URL, client ids with secrets, account id, exact wallet addresses. Whether to show absolute dollars or only R and percentages is Ahmed's choice (default proposal: R and % only; dollars behind a toggle that is off).

## 3. Auth and hosting (cheapest safe)
- Recommended: static page on Cloudflare Pages (free) behind Cloudflare Access (free for <= 50 users: one-time e-mail PIN or Google login limited to Ahmed's address). The bucket is private; the page fetches through a Pages Function / Worker that checks the Access JWT. Cost 0 $.
- Alternative: Vercel static site + Vercel Authentication (SSO), or a single password with a signed cookie (weaker; rate limit needed). Alternative 2: no hosting at all - a daily/hourly rendered HTML sent as a Telegram document (zero attack surface, no live view).
- Always: HTTPS only, `noindex`, no cookies except the auth one, strict CSP, no third-party scripts, no write endpoints at all (the Worker answers GET only).
- Threat check: the worst case if the site is compromised is that someone reads positions and R (no keys, no controls). That is why the export allow-list and "no dollars by default" matter.

## 4. Build sketch
Exporter (LOW tier, new file, read-only access to state under the lock-free snapshot the backups already use) -> bucket -> static HTML + a little JS + one chart library (uPlot, local copy, ~40 KB). About 2 files of code + tests for the allow-list and for "stale data is shown as stale (red banner after 15 min)".

## 5. Open questions for Ahmed
- R/% only, or dollars too?
- Cloudflare Access (new account) vs Vercel auth (already in use here)?
- Should the page also expose a "last 50 Telegram messages" view (from telegram_sent.jsonl)? Useful for M-CLOSE but it contains trade text.
