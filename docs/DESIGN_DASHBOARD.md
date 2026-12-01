# DESIGN NOTE (no code): read-only monitoring website (dashboard)
Phase 0, 2026-12-01 (renamed from DESIGN_STATUS_SITE.md; hosting options now compared in a table). Goal: Ahmed (and nobody else) can see the bot's health in one page on a phone. NO controls, NO secrets.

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

## 3. Hosting options compared (prices are approximate list prices as I know them - verify the current plan limits before choosing)
| | A. Cloudflare Pages + Cloudflare Access | B. Vercel static site + Vercel Authentication | C. A small web service on Railway (Basic auth / login page) |
|---|---|---|---|
| What runs | static files + a read-only Worker/Function that fetches `status.json` from the private bucket | static files (+ one Function reading the bucket) | a Python/Node process that reads the bucket and renders pages |
| Cost | 0 $ (Pages free; Access free for up to 50 users) | 0 $ on Hobby for the site itself; protecting a PRODUCTION deployment behind SSO may need a paid plan - check | about 5 $/month (a service) + its own volume/egress |
| Auth | Access in front of the whole site: one-time PIN to Ahmed's e-mail or Google login restricted to one address, JWT checked at the edge; no password to leak | Vercel Authentication (Vercel account SSO) or a password via the paid protection; a custom password page would be self-made | self-made: password hash + session cookie + rate limiting + HTTPS handled by us - the weakest of the three unless done carefully |
| Attack surface | smallest: no server of ours, GET-only Worker, no bot credentials anywhere | small: same, plus a Vercel account that is already in use here | largest: a running process on the same platform as the bot (own container, but a code bug is ours to fix) |
| Where the secret lives | bucket READ key in the Worker secret only; the exporter holds the WRITE key | same | both keys near a web process |
| Failure mode | site down = nothing else affected | same | a crash/OOM here could, on a shared plan, compete for resources with the bot |
| Effort | lowest (static files + 1 Worker) | low (Ahmed already uses Vercel) | highest |
**Recommendation: A** (cheapest and the smallest attack surface); B if Ahmed prefers staying inside the Vercel account he already has and the plan covers protecting production; C only if neither is acceptable. Every option: HTTPS only, `noindex`, no third-party scripts, strict CSP, GET only, no cookie except the auth one.
**Zero-hosting fallback:** the exporter renders one HTML file and the bot's existing Telegram sender posts it as a document every hour/day: no public endpoint at all, no live view.
**Threat check:** the worst case if the site is compromised is that someone reads positions and R/% (no keys, no controls) - which is why the export allow-list and "no dollars by default" matter more than the choice of host.

## 4. Build sketch
Exporter (LOW tier, new file, read-only access to state under the lock-free snapshot the backups already use) -> bucket -> static HTML + a little JS + one chart library (uPlot, local copy, ~40 KB). About 2 files of code + tests for the allow-list and for "stale data is shown as stale (red banner after 15 min)".

## 5. Open questions for Ahmed
- R/% only, or dollars too?
- Option A, B or C above? (A needs a free Cloudflare account; B reuses the Vercel account.)
- Should the page also expose a "last 50 Telegram messages" view (from telegram_sent.jsonl)? Useful for M-CLOSE but it contains trade text.
