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
- **Run:** one forced run of the NORMAL monthly path on the trainer service with all the new code (brain v1, `feature_ref.json`, the PIT exclusion), set up exactly as on 01-02 but with publish OFF.
  - Settings: `MONTHLY_FORCE_RUN=true`, `MONTHLY_PUBLISH=false`; the brain part runs as its own report-only run (`MONTHLY_BRAIN=true` + `MONTHLY_BRAIN_MONTH`). Lane B sends the exact variable set (pending).
  - Time it between :10 and :50, never on the 2nd of the month 03:00–06:00.
  - After the run: `MONTHLY_FORCE_RUN` back to false.
- **Pass when:**
  - it ends with its final Telegram verdict;
  - `feature_ref.json` is in the package and `spot_pack.check_feature_ref` accepts it;
  - the brain writes `research/brain/<month>/…` plus `latest.json`;
  - the run time and memory are within the trainer's plan;
  - nothing is published under `spot/`.
- **Failure alert:** the dead-man run on day 3 at 03:20 UTC checks the month's marker and pages if the day-2 run did not finish.
  - Test it once: start the trainer in dead-man mode with no marker for a test month (LB gives the exact setting). The page must arrive in Telegram and healthchecks.
  - If the trainer has no healthchecks check of its own yet, that is a FAIL to fix on 12-11.

### 6. The brain every month by itself (LB)
- **Variable that stays on permanently:** `MONTHLY_BRAIN_AUTO=true` on the trainer service (Lane B, being built; report-only, never publishes a model, never touches the bot). `MONTHLY_BRAIN=true` alone does nothing in the normal path.
  - **Ahmed's decisions:** set `MONTHLY_BRAIN_AUTO=true`, and change the trainer cron to `20 3 2,3,4,5 * *`. Day 4: the brain proposes, freezes (preregs uploaded before any number), runs and uploads. Day 5: the brain's dead-man check.
  - **Push rule that follows:** no master push 03:00–06:00 UTC on days 2, 3, 4 and 5 of each month.
  - `MONTHLY_FUTARCHIVE_FETCH` stays as Lane B recommends in its report.
  - `MONTHLY_DRIFT_CALIB` runs once for the calibration, then goes off.
- **Alert path:**
  - the monthly Telegram digest carries a `BRAIN:` line (OK / NOT RUN + reason / FAILED);
  - `BRAIN UPLOAD: FAILED` shows in the same message;
  - a whole-run failure is caught by the day-3 dead-man; a failed or missing brain month by the day-5 brain dead-man (research-channel alert).
- **On the dashboard:** the Brain panel shows the month (after `STATUS_EXPORT_BRAIN`), with `errors.brain_bucket` if the read failed.
- **Pass:** the dry run in section 5 shows the `BRAIN:` line, and the files are in the bucket.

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
- **Fix:** build A42 on 12-09:
  - a disk check every hour;
  - a quiet Telegram/healthchecks warning at 80 % and a loud one at 90 %;
  - pruning of days older than N after they are uploaded.
  
  If the upload is not built, keep the last N days that fit in 70 % of the volume, and only prune when the volume is past 70 %. The pruning rule is Ahmed's call: research data is lost if it is deleted before upload.

### 10. FETCH_TIMING with SPOT_FEED=on (LA)
- **How it works:** with `SPOT_FEED=on` the cycle still waits for the fetch window (`_wait_for_fetch_window`, before the universe refresh). Then the feed serves the candles from the websocket, and REST is used only for coins the feed is missing, or for everything if the feed fails.
  - So `FETCH_TIMING` now decides **when the cycle starts**: `early` = :01:15; `default` = :03–:05 plus jitter.
  - It hardly changes the REST weight any more.
- **Recommendation: `early`**, set on 12-08/12-09 after one clean day of `SPOT_FEED=on`:
  - entries come about 2–4 minutes earlier;
  - the ban risk is small, because few REST calls are left;
  - the :07 retry still covers a 418/429.
- **Check after switching:** `/weight` timing line; `/spotfeed` "missing" count at :01:15 (if the feed often lacks the closed candle that early, those coins go to REST, which is still fine). If missing is above 5 % of coins two cycles in a row, go back to `default`.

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
7. Next dated items: 12-16 spot refit decision; 12-20 autopilot review; 2027-01-02 monthly run; 2027-01-03 monthly checklist.
8. The backup arrives daily and the restore drill passed.
9. The Binance keys are checked (section 8) and the next key review is in your calendar (every 3 months).
10. Lane A and Lane B stop building. From here only fixes from alerts or checklists, each through the normal gate.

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
| 5 | monthly dry run + failure alert | | |
| 6 | brain monthly | | |
| 7 | backup + restore drill | | |
| 8 | security | | |
| 9 | futrec volume | | |
| 10 | FETCH_TIMING | | |
| 11 | cost | | |
| 12 | handover | | |
