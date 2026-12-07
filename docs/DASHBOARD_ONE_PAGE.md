# Read-only project dashboard: one page
2026-12-07 (v2: "everything in one place", Ahmed's main ask). The short version of `docs/DESIGN_DASHBOARD.md`, which keeps the full data path, the verified Cloudflare limits and the security reasoning. Option A (Cloudflare Pages + Access + private R2) was decided by Ahmed on 2026-12-01. v1 is built on `rm/A35-dashboard` with `STATUS_EXPORT_ENABLED` default OFF.

## Principle: ONE data path, no keys in the page
- The bot builds ONE snapshot every 5 minutes, `status.json`, from a fixed allow-list. A test pins every key. The bot then signs it with HMAC and PUTs it to a PRIVATE R2 bucket, using a credential scoped to that one bucket (R2 has no write-only permission, so it is Object Read & Write on that bucket only).
- The page is a static Cloudflare Pages site with one Function. The Function reads the object through an R2 binding, checks the HMAC and the age, and serves it.
- The whole site sits behind Cloudflare Access: a one-time PIN to Ahmed's e-mail only.
- The page never talks to Binance, the bot, the trainer, Telegram or Railway. It holds no key and has no buttons.
- **Research, brain, calendar and cost data come from files committed to the repo.** The bot container is built from master, so it already has these files on disk. The exporter reads them and puts them in the same snapshot. A master push therefore updates the research panels within 5 minutes, and no second data path is needed.

## Panels and their data source
Legend for the source column:
- **S** = bot snapshot (copied from the bot state under `trades.LOCK`, no network).
- **X** = a read-only exchange GET on the export thread, with the READ-ONLY account key (`binance_account`), ONE try per request:
  - `/fapi/v3/balance` (weight 5), `/fapi/v2/positionRisk` (weight 5), and `/fapi/v1/openAlgoOrders` per open bot symbol (weight 1 each). That is about 15 weight per 5 minutes.
  - No request at all while the bot's Binance ban backoff is running.
  - After any failed read, no request for 30 minutes, so the export can never make a ban longer.
- **H** = healthchecks.io read-only API key (`HC_READONLY_API_KEY`), one GET per export.
- **R** = repo files on the bot's disk (see the format below).

| # | Panel | Shows | Source |
|---|---|---|---|
| 1 | **Account** | mode (MANUAL/CONFIRM/AUTO); equity vs baseline and floor as % (dollars only with `STATUS_EXPORT_DOLLARS`, default off); balance-read failure streak | S + X |
| 2 | **Positions + SL state** | per open live trade: symbol, side, age, SL distance % from entry, open count vs MAX_OPEN_LIVE. **SL on exchange** is "yes" ONLY when an open closing STOP is seen on the exchange in this export. It is "no" when the exchange shows none, or the bot marked the SL missing, or the last reconciler run reported SL_NONE. Otherwise it is "unknown". Unrealised R = position uPnL / `live_risk_usd`, shown only when the exchange position is exactly that one bot trade | S + X |
| 3 | **P&L and R** | today's R vs DAILY_LOSS_LIMIT_R (the same number as `/s`), trades today, last 10 closed live trades (symbol, side, R, exit reason), rolling-100 R vs its threshold, R by week (last 8 weeks) | S |
| 4 | **Limits** | daily-limit blocked yes/no, equity stop distance (% to floor), MAX_OPEN_LIVE, RISK_PCT, leverage cap: read-only display of the config values, never changeable from the page | S |
| 5 | **Flags** | every entry of `config.effective_flags()`: name, value, env/default | S |
| 6 | **Services health** | bot: last hourly cycle age, SL-watchdog tick age, degraded flag. trainer, futrec, bot heartbeat, watchdog: healthchecks status (up/grace/down/paused) and last ping age per check, by check NAME only (no ping URLs). reconciler: last result (time, crit/warn/info counts, weight) | S + H |
| 7 | **Models** | live champion (version, since), shadow challengers with hypothetical R and n, signal rate vs band, last monthly-job verdict / published flag (from the registry the bot already loads) | S |
| 8 | **Drift** (after the drift detector is built) | per model: live/shadow decay status, feature drift (PSI) top 5, alert yes/no | S |
| 9 | **Research** | every study: id, title, status, verdict, prereg and results file names; trial ledger count (N_trials) and the ledger rows | R: `research/lab/studies.csv`, `research/lab/ledger.csv` |
| 10 | **Brain** | the brain's queue (what runs next, why, ETA) and proposals waiting for Ahmed | R: `research/lab/brain_queue.csv` |
| 11 | **Decisions + calendar** | dated items (from AUTOPILOT.md), with owner and status; overdue items in red | R: `docs/calendar.csv` |
| 12 | **Cost** | Railway cost per service per month (entered from the Railway Usage page during the monthly checklist; no Railway token anywhere), plus Cloudflare $0 | R: `docs/costs.csv` |
| 13 | **Feeds** | spot-feed check marks (`/spotfeed`), weight decision block (`/weight`) | S |

Every panel shows its own "as of" time. A snapshot older than 15 minutes turns the whole page red (STALE). A panel whose source failed shows "unavailable (reason class)" instead of old numbers.

## Research data format (proposed to Lane B; Ahmed relays)
All files are CSV, UTF-8, with a header row, committed under `research/lab/` (or `docs/`). Rows are appended or edited by commits, and the exporter reads only these columns. Any other column is ignored, so Lane B can add columns freely. A file that is missing or does not parse shows "unavailable" on its panel and never breaks the export.

`research/lab/studies.csv`: one row per study or idea (the Lab, B-series, P-series, R-model, exit model, I-xxx…)
```
id,title,family,status,verdict,opened,decided,prereg,results,next_step
R-MODEL,R-model regime (PIT),S2,DONE,NOT PASSED (Stage F-R),2026-12-05,2026-12-07,research/PREREG_DRAFT_R_MODEL_REGIME.md,research/RESULTS_RMODEL_PIT.md,-
```
- `status` is one of IDEA | DRAFT | FROZEN | RUNNING | DONE | PARKED | DROPPED.
- `verdict` is free text, at most 80 characters.
- Dates are YYYY-MM-DD.

`research/lab/ledger.csv`: unchanged (it already exists). The page shows the row count as N_trials, plus id, family, date, status.

`research/lab/brain_queue.csv`: the brain's work list and its proposals
```
id,kind,title,priority,status,created,eta,needs_ahmed
Q-001,run,Exit model X1 seeds 7/11/13,1,RUNNING,2026-12-07,2026-12-09,no
```
- `kind` is run | proposal.
- `status` is QUEUED | RUNNING | DONE | WAITING_AHMED | REJECTED.
- `needs_ahmed` is yes | no.

`docs/calendar.csv` (Lane A keeps it, from AUTOPILOT.md)
```
date,item,owner,status
2026-12-08,WEIGHT_PROBE decision from /weight,Ahmed,OPEN
```

`docs/costs.csv` (Ahmed's monthly checklist)
```
month,service,usd,source
2026-11,ai_signal_bot,4.10,Railway usage page
```

Size cap: the exporter takes at most 300 rows per file and 200 characters per cell.
- It replaces with "[redacted]" every URL, e-mail address, UUID, Telegram bot token, and 32+ character key-like run.
- URLs are never exported, because a healthchecks ping URL IS a secret. So there is no link column; put a file path such as `research/RESULTS_X.md` in a text column instead.

## Where it runs
- **Bot:** the `status_export` thread (`STATUS_EXPORT_ENABLED`, default off). Every `STATUS_EXPORT_INTERVAL_S` (300 s), it does the following:
  1. Copies the fields under `trades.LOCK` (bounded 5 s wait).
  2. Reads the exchange and healthchecks with no lock held.
  3. Builds `status.json` from the allow-list.
  4. Signs it with HMAC-SHA256 (`STATUS_EXPORT_HMAC_SECRET`).
  5. PUTs it with its own R2 credential (`DASH_R2_ENDPOINT`, `DASH_R2_BUCKET`, `DASH_R2_ACCESS_KEY_ID`, `DASH_R2_SECRET_ACCESS_KEY`). That credential is different from the trainer's bucket credential.

  A failure is logged by class only and retried at the next tick. It never touches trading.
- **Cloudflare:** `dashboard/` in the repo holds `public/index.html` (static, no external scripts) and `functions/api/status.js`. The Function does four things:
  1. Validates the Access JWT (RS256 against the team certs, `aud`, `iss`, `exp`).
  2. Reads `status.json` through the R2 binding `DASH`.
  3. Checks the HMAC and the age.
  4. Returns the JSON with `Cache-Control: no-store`.

## Cost
$0, checked against the free tiers verified on 2026-12-01:
- Pages: 500 builds a month.
- Workers: 100k requests a day.
- R2: 10 GB and 1M writes a month. We use about 9k writes a month.

Two things are still to confirm when the account is set up: the Access free-plan user count (we need 1), and that the Function stays inside 10 ms of CPU.

## No keys exposed
- The snapshot never contains: qty, $ (unless the $ flag is on), order IDs, client IDs, chat IDs, account IDs, URLs, environment values, or healthchecks ping URLs. The allow-list test fails if a new key appears.
- The R2 credential works on the one bucket only. The HMAC secret exists only in Railway and in the Function's secrets.
- If the site is fully compromised, an attacker can read the allow-listed snapshot only. A fake snapshot is rejected without the HMAC secret, and nothing leads back to the bot.

## Build tier
- Step 1, the export thread: HIGH-adjacent because it runs in the bot process. Flag off, safety review, one full matrix.
- Step 2, the Cloudflare side: no trading code.

## Open for Ahmed
- R/% only, or dollars too behind the flag?
- Should the page include the last 50 Telegram messages? This is not in v1, because they contain trade text.
