# QA plan: full-project check on 2026-12-10 and 2026-12-11, then autopilot
Written 2026-12-08 by Lane A; the research part (sections 5, 6 and the R items) is agreed with Lane B.
**Goal (Ahmed):** all building finishes by the end of 12-09. On 12-10 and 12-11 nothing new is built: we only check, fix what QA finds (each fix is a small branch with its own gate), and close the project on autopilot.

**Rules for QA:**
- **Nothing here places, moves or cancels an order.** Drills only restart services, cut a data feed or silence a heartbeat.
- **Risk settings stay as they are.**
- **Every check gets a result line** in the table at the end: PASS, FAIL (with a fix branch) or WAIVED (Ahmed's decision, with a reason).
- **Keys and secrets:** no key or secret is pasted into chat. A check that needs one is done by Ahmed on the provider's own page.

Who: **A** = Ahmed (Telegram, Railway, Cloudflare, Binance pages), **LA** = Lane A, **LB** = Lane B.

---

## Day 1 (12-10): the bot, the dashboard, the drills

### 1. Telegram commands, flags, broadcast channel (A runs the commands, LA reads the answers)
**1a. Every command once, in the owner chat.** Expected: an answer, no Python error text, Arabic shown correctly.
| Group | Commands | Pass when |
|---|---|---|
| Status | `/s` `/status` `/account` `/orders` `/trades` `/stats` `/health` `/mode` `/model` `/plan` `/data` `/more` `/help` `/start` | numbers match Binance (positions, SL prices, balance within 0.5 %) |
| Monitors | `/flags` `/weight` `/spotfeed` `/shadow` `/drift` `/reconcile` `/research` `/promote` (no id: the table only) | each answers; `/reconcile` = all matched |
| Files | `/backup` `/export_trades` `/export_research` `/sendlog` `/dump` | each file arrives |
| Read-only debug | `/exec_debug` `/chatid` | answers, no secret shown |
| **Not run on live** | `/close` `/panic` `/panic_live` `/stop_all` `/pause` `/resume` `/reset_baseline` `/restore` `/import_model` `/rollback_model` `/repair_costs` `/repair_user_r` `/testsignal` | **not run.** Instead LA checks that each one is on the owner gate and covered by tests (section 4). `/pause` + `/resume` only if Ahmed wants it, with no position open. |

**1b. Owner-only.** A friend's account (or a second account of Ahmed's) sends `/s` and `/flags` to the bot. Pass: silence (`_sender_is_owner` checks the sender id, not only the chat).

**1c. Flags.** `/flags` lists every flag with its value and source (`default` / `env`). LA compares it with the "expected ON set" table in `docs/AUTOPILOT.md` section 5, after the 12-08/12-09 switches (calendar). Pass: every flag is exactly as expected and none shows "env value ignored".

**1d. Friends broadcast channel (`BROADCAST_ENABLED`).** Pass when, for the next new signal and its next target or SL hit:
- a card arrives in the channel;
- it has no size, no balance, no order id and no owner chat id in it;
- the broadcast bot is a separate bot from the owner bot.

If `BROADCAST_ENABLED` is off, mark the check WAIVED.

### 2. Dashboard, reconciler, drift against live data (A opens, LA compares)
| Panel | Compare with | Pass when |
|---|---|---|
| Banner | the time now | green, snapshot < 15 min old |
| Positions | `/s` + Binance app | same symbols and sides; **SL on exchange = yes** on every row |
| P&L / limits | `/stats`, `/account` | same R, equity distance to the floor within 0.5 % |
| Flags | `/flags` | identical |
| Services | healthchecks.io | same up/down state |
| Models / books | `/shadow`, `/model` | same live version and books |
| Research / brain / calendar / costs | the repo CSVs (or the brain bucket after `STATUS_EXPORT_BRAIN`) | rows match; no URL, no e-mail, no key anywhere on the page |
| Logged out | private window on the page and on `/api/status` | Cloudflare Access login, no data |

- **Reconciler:** `/reconcile` all matched. The 00:30 UTC daily line arrived on 12-10 and 12-11.
- **Drift:** `/drift` answers. The 00:40 UTC daily line arrived.
  - The feature part shows "building" or a quiet PSI line (PSI stays quiet until Lane B's calibration).
  - Pass: no loud alert without a reason LA can explain.

### 3. Failure drills that are safe on live (A acts, LA watches the logs and Telegram)
Each drill only when **no entry is in flight**: between :20 and :50, never in the hour's first 10 minutes.
| Drill | How | Pass when |
|---|---|---|
| D1 planned restart | Railway → ai_signal_bot → Restart | startup message; mode is the same as before (`RESUME_MODE_AFTER_PLANNED_RESTART`); every position still has its SL; the next :00 cycle runs |
| D2 spot feed falls back to REST | Railway: `SPOT_FEED=audit`, Deploy; after the next cycle back to `on`, Deploy | the cycle with REST scans the same coin count (±1); no ban; back on `on` the `/spotfeed` line is clean |
| D3 healthchecks alert | healthchecks.io → bot check → **Pause** for one period, or lower its grace for one cycle; then Resume | the e-mail/app alert arrives within the grace time; then back to "up" |
| D4 watchdog heartbeat | the same for the verifier check | alert arrives |
| D5 Telegram send failure (optional) | none on live; LA shows the test that covers it | the test exists and passes |

Never drilled on live: SL removal, a forced close, the equity stop, a ban. Those stay covered by tests and the G2 simulation.

### 4. Independent review of the money-critical code (LA starts it, a fresh reviewer runs it)
- **Who:** the safety-reviewer, with no other context, on the code as it stands on master at the end of 12-09. It reviews only the money paths:
  - SL placement and the watchdog restore;
  - sizing (`RISK_PCT`, `SIZE_AT_PRICE_NOW`, the same-direction half size);
  - limits (daily loss, equity stop, rolling-100, `MAX_OPEN_LIVE`, `LIVE_BALANCE_FAIL_BLOCK`);
  - every close path (TP, SL, manual `/close`, `/panic*`, `/stop_all`, finalize, dust sweep, orphan recovery).
- **A second reviewer** (no-lookahead-reviewer) checks the live feature path against the trainer for skew.
- **Pass:** no HIGH finding. Any MEDIUM gets a fix branch on 12-11 or is WAIVED by Ahmed in writing.

## Day 2 (12-11): trainer, brain, backups, security, costs, handover

### 5. Monthly refit dry run before 2027-01-02 (LB runs it, LA checks the alert path)
The brain never runs in the normal monthly path, so this section is TWO separate runs on the trainer service. Variable sets are from Lane B (2026-12-08). Run each between :10 and :50, never on days 2–5 between 03:00 and 06:00 UTC.

**5a. Normal monthly path, dry run (12-11)**
- **Variables:**
  - `MONTHLY_FORCE_RUN=true`
  - `MONTHLY_PUBLISH=false`
  - `MONTHLY_REPORT_ONLY=false`
  - `MONTHLY_PIT_UNIVERSE=false` (true is refused outside report-only)
  - `MONTHLY_BRAIN_AUTO=false` (or unset)
  - `MONTHLY_BRAIN=false`
  - `MONTHLY_FUTARCHIVE_FETCH=false`
  - `MAX_RSS_MB=3000`
  - `MONTHLY_END_MS` unset (= today)
  - every other `MONTHLY_*` study flag false or unset.
- **Afterwards:** remove `MONTHLY_FORCE_RUN` and set `MONTHLY_PUBLISH=true` again.
- **Pass when:**
  - the final Telegram message is "monthly retrain DRY RUN OK … nothing uploaded";
  - the log has "feature_ref.json: included and accepted by spot_pack.check_feature_ref (65 features, sha256 …)". This line exists only after `rm/B-brain-v11` is on master;
  - the package and `feature_ref.json` are kept on the trainer volume at `<DATA_DIR>/spot/out/<version>/`;
  - nothing is written to the bucket;
  - the run time and memory stay within the trainer's plan.
- **Not part of this run:** the PIT exclusion (E1–E3). The normal path never uses the PIT universe; the exclusion is research only.

**5b. The first brain month by itself (12-11; needs `rm/B-brain-v11` on master)**
- **Variables:**
  - `MONTHLY_BRAIN_AUTO=true`
  - `MONTHLY_BRAIN_AUTO_NOW=true`, set by hand; remove it after the run
  - `MONTHLY_FORCE_RUN` unset or false
  - optional `MONTHLY_BRAIN_MAX_RSS_MB=5300` (the default)
  
  The code forces the rest: report only, publish off, PIT plus the exclusion, the pinned END_MS, 8 windows, every other study off.
- **This is the real 2026-12 brain month,** not a test, and it takes about 1.5–3 h. Nothing in it reaches the bot: a winner only reaches the bot as a repo file through a gated train.
- **Pass when:**
  - "BRAIN FROZEN 2026-12" appears BEFORE any result;
  - the bucket gets `research/brain/2026-12/frozen/*`, then `summary.json`, `studies_rows.csv`, `brain_queue_rows.csv`, `ledger_rows.csv` and `RESULTS.txt`, then `latest.json`, then `index.json`;
  - nothing is written under `spot/`;
  - the trainer's memory held for the whole run. Lane B expects a peak of about 3.5 GB (the 12-05..12-07 research runs peaked at 3 411 MB). The trainer's container limit is 7629 MB (the job's own G5 line). So the default guard of 5300 MB stays below it, and `MONTHLY_BRAIN_MAX_RSS_MB` does not need to be set; the guard stops the job cleanly before the container could be killed;
  - after `STATUS_EXPORT_BRAIN`, the dashboard Brain panel shows 2026-12.
- **F-FILTER:** the template is FROZEN (Ahmed OK 2026-12-08, Lane B `rm/B-brain-v12`). Filter ideas take part once that branch is on master.

**5c. Failure alerts (Lane B builds both on 12-09, trainer only, LOW)**
- **`TRAINER_HEALTHCHECK_URL`** (default unset = no ping): the trainer's own healthchecks check.
  - Pings: `/start` at the start, the base URL after a finished run, `/fail` after a failed one.
  - **Ahmed creates the check:** schedule `20 3 2 * *`, grace 3 h. Then a run that never starts also pages.
- **`MONTHLY_DEADMAN_TEST=true`** (one-off): sends a page clearly marked TEST through the same Telegram path, plus healthchecks `/fail`, then exits. It does no training and no bucket write; remove the variable afterwards.
- **Pass when:** the TEST page arrives in Telegram AND healthchecks shows the check as failed; then a normal ping brings it back to up.
- **Why a test switch is needed:** the real dead-man only fires on day 3 (03:00–06:00) or on day 2 after 06:00, and `MONTHLY_FORCE_RUN` skips it.

**5d. `MONTHLY_BATCH2` (Lane B finding 2026-12-09, checked in monthly_job.py on master 3c23a3b)**
- The batch2 block (rolling starts, SL variants, funding, caps) sits inside `if cfg.get('report_only')`, which returns status `report_only` before the 'fit' stage.
  - The NORMAL monthly retrain (`MONTHLY_REPORT_ONLY` unset) never runs batch2, whatever `MONTHLY_BATCH2` says.
  - The brain auto month forces batch2 off.
  - Only a by-hand report-only run (`MONTHLY_REPORT_ONLY=true`) runs it, and today it does so by default (several extra stages).
- Today: default ON (`false` skips). After Lane B's next branch (LOW, trainer only; Ahmed confirms first): default OFF, `MONTHLY_BATCH2=true` turns it on.
- **Check:** a report-only run without the variable prints no batch2 stage in the G5 lines; with `=true` it does. The normal day-2 run is unaffected either way, so there is nothing to check on day 2.
### 6. The brain every month by itself (LB)
- **Stays on permanently:** `MONTHLY_BRAIN_AUTO=true`, with the trainer cron `20 3 2,3,4,5 * *`. Both are Ahmed's decisions. Day 4 is the brain month; day 5 is the brain's dead-man check.
  - **Push rule that follows:** no master push 03:00–06:00 UTC on days 2, 3, 4 and 5 of each month.
- **Stays OFF:**
  - `MONTHLY_BRAIN`: the by-hand mode for a month frozen in the repo.
  - `MONTHLY_FUTARCHIVE_FETCH`: it runs once for the R-model v3 download; a monthly top-up comes later.
  - `MONTHLY_DRIFT_CALIB`: built on 12-09, runs once, then off.
- **Alert path (auto mode):**
  - "🧠 BRAIN <month> FAILED / NOT COMPLETED" goes out at once for any stop, crash, upload failure or missing `index.json`;
  - day 5: "🧠 BRAIN DEAD-MAN" when no completed month is on the volume. It goes out once a month and also catches a run the OS killed;
  - the digest carries the BRAIN AUTO / BRAIN FROZEN / BRAIN VERDICTS / BRAIN UPLOAD / BRAIN WINNERS lines;
  - plus the trainer healthchecks check from 5c.
- **Retries:** a retry (`MONTHLY_BRAIN_AUTO_NOW=true` once) reuses the frozen month and never re-proposes. A completed month never reruns, even with the switch left on.
- **Dashboard:** the Brain panel shows the month (after `STATUS_EXPORT_BRAIN`), with `errors.brain_bucket` if the read failed.
- **Pass:** 5b passed and its alert lines are in the digest.

### 7. Backup and restore (A + LA)
- **Where the backups are:**
  - the daily backup file is sent to the `BACKUP_CHAT_ID` Telegram chat;
  - `/backup` sends one on demand;
  - the state lives on the bot's Railway volume (`DATA_DIR`).
- **Restore drill, never on the live account or the live volume:**
  1. On the laptop: `/backup` → download the file → `.venv\Scripts\python.exe tools\restore_backup.py <file> --dest <empty temp folder> --check`. Pass: it validates the archive and writes nothing.
  2. The same without `--check`, into the EMPTY temp folder (never the bot's data folder). Then LA opens the restored state read-only and compares the open positions with `/s`.
  3. `RESTORE_VIA_TELEGRAM` stays off; `/restore` is not run on live.

### 8. Security (A on the provider pages, LA on the code and logs)
| Check | Where | Pass when |
|---|---|---|
| Binance trading key | Binance → API Management | Futures only; **withdrawals OFF**; spot/margin trading OFF; **IP restricted** to Railway's egress IPs |
| Binance read-only key (dashboard, reconciler) | same | read only; IP restricted |
| Secrets not in logs | Railway logs, last 7 days: search `key`, `secret`, `token`, `signature=`, `hooks.slack`, `hc-ping` | no value shown, only names |
| Secrets not on the dashboard | LA: test pinning the key set + redaction (`tests/test_status_export*.py`); A: view-source of the page | nothing secret |
| Telegram owner-only | section 1b | silence for non-owners |
| Cloudflare | Access policy = Ahmed's e-mail only; R2 token scoped to `smartbot-dash` | yes |
| Railway | Variables list: nothing unknown; members = Ahmed only | yes |
| Repo | `git log -p` grep for secrets (G-gate secrets grep) | clean |

### 9. futrec volume (LA)
- **Today's state:** `futrec.py` writes gzip JSON lines and does NOT yet prune, upload to the bucket, or alert on disk space.
  - The design's estimate is 200–560 MB a month, depending on the coin count, so a 1 GB volume can fill in about 2–5 months.
- **Measure (A, Railway → futrec → Metrics → volume usage):**
  - usage on 12-10 and 12-11, against 12-07 07:02 (start);
  - growth per day × 30 = per month;
  - date the volume would be full = (1 GB − used) / growth per day.
- **A42 built 12-08 (rm/A42-futrec-disk):** after every hour futrec checks the volume and reports it through FUTREC_HEALTHCHECK_URL (futrec has no Telegram).
  - At >= 80 % (FUTREC_DISK_WARN_PCT) it sends a normal ping with 'futrec disk N% full' in the body. This is quiet: it only shows in the healthchecks log.
  - At >= 90 % (FUTREC_DISK_FAIL_PCT) it sends a /fail ping. This is loud: healthchecks alerts Ahmed.
  - Pruning stays OFF until Ahmed decides. Setting FUTREC_PRUNE_AT_PCT=70 (values below 50 count as off) would delete at most ONE oldest day per hour while the volume is above 70 %, never today or yesterday. That data is lost, because there is no upload.
  - QA check: FUTREC_HEALTHCHECK_URL is set on the futrec service.
- **Original plan (kept for reference):**
  - a disk check every hour;
  - a quiet Telegram/healthchecks warning at 80 % and a loud one at 90 %;
  - pruning of days older than N after they are uploaded.
  
  If the upload is not built, keep the last N days that fit in 70 % of the volume, and only prune when the volume is past 70 %. The pruning rule is Ahmed's call: research data is lost if it is deleted before upload.

### 10. FETCH_TIMING with SPOT_FEED=on (LA) - decided 2026-12-08
- **What 12-08 showed:** at 08:00 the shared IP was already banned (the 418 was on the WEIGHT_PROBE ping at 08:00:10: used weight 865, Retry-After 1310 s). The cycle still ran at 08:05 on feed data alone: scanned 41, 16 candidates, 0 sent because 5/5 positions were open. `SPOT_FEED=on` stays; `SPOTFEED_BUILD_GRACE_S` stays 45.
- **`early` is NOT used:** in on mode it starts the cycle at :01:15, but any coin the feed lacks is then fetched by REST next to the rush.
- **Decision (Ahmed 2026-12-08): `FETCH_TIMING=feed`** (A45, built 12-09: default off, HIGH tier, safety review, full matrix).
  - At :01:00 the cycle checks, without any request, that the feed's universe, its prices for the price check, and closed candles for >= 98 % of the coins plus BTC, every open position and every TRAIN coin are all there.
  - If so, it runs at once with NO spot REST call; the few missing coins have no frame that hour.
  - If not, it falls back to today's :03–:05 window and the normal on path.
- **`WEIGHT_PROBE=false`** since 2026-12-08 (Ahmed): the measurement is done, and pings at :00:10 / :00:30 went into an IP that may be over its limit.
- **Check after switching `feed` on:** `/weight` counts the hours run at :01 against the fallback hours. Pass: most hours at :01, no spot ban caused by the cycle, and the scanned count the same as on the :03–:05 hours (±1).

### 11. Monthly cost (A reads, LA records in `docs/costs.csv`)
- **Railway:** Usage page, per service: bot, trainer (cron, mostly idle), futrec, the bucket, the volumes. One row per service for 2026-11 and the 2026-12 estimate.
- **Cloudflare:** Pages, Access (free tier up to 50 users) and R2 (free tier 10 GB, 1 M writes a month). The export's 5-minute PUT = about 9 k writes a month, so this should be $0. Check R2 → Metrics.
- **Others:** healthchecks.io (free tier: check count ≤ 20), Telegram ($0).
- **Pass:** the total is known and written down, with no surprise service.

### 12. Final handover checklist for Ahmed (12-11 evening)
1. Every QA line below is PASS or WAIVED in writing.
2. `/flags` matches the expected ON set; the screenshot is saved.
3. The dashboard is green; the bookmark is saved; you can log in from the phone.
4. You know the 4 loud alerts and what to do (`docs/AUTOPILOT.md` section 6): SL problem, equity stop / rolling limit, reconciler crit, service down.
5. The weekly (10 min) and monthly (10 min) checklists are in your calendar.
6. The decisions only you take: master push, Railway variables, risk settings, `/promote`, money, brain proposals.
7. Your trainer settings: `MONTHLY_BRAIN_AUTO=true`, cron `20 3 2,3,4,5 * *`, the trainer healthchecks check (`TRAINER_HEALTHCHECK_URL`).
8. Next dated items: 12-16 spot refit decision; 12-20 autopilot review; 2027-01-02 monthly run; 2027-01-03 monthly checklist.
9. The backup arrives daily and the restore drill passed.
10. The Binance keys are checked (section 8) and the next key review is in your calendar (every 3 months).
11. Lane A and Lane B stop building. From here only fixes from alerts or checklists, each through the normal gate.

## Result table (filled on 12-10 / 12-11)
| # | Check | Result | Note / fix branch |
|---|---|---|---|
| 1a | commands | | |
| 1b | owner-only | | |
| 1c | flags | | |
| 1d | broadcast | | |
| 2 | dashboard / reconciler / drift | | |
| 3 | drills D1–D5 | | |
| 4 | money-code review | | |
| 5a | normal monthly dry run | | |
| 5b | first brain month | | |
| 5c | trainer healthchecks + dead-man TEST | | |
| 6 | brain monthly | | |
| 7 | backup + restore drill | | |
| 8 | security | | |
| 9 | futrec volume | | |
| 10 | FETCH_TIMING | | |
| 11 | cost | | |
| 12 | handover | | |
