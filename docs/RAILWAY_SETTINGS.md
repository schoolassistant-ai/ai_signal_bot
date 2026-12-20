# Railway settings (dashboard is the source of truth)

Railway config-as-code is deprecated on 2026-12-01. From T0.8 on, every build/deploy setting lives in the
Railway dashboard (Service -> Settings), not in a file in this repo. This file records the values so a service can be
rebuilt or audited. If the dashboard and this file disagree, fix whichever is wrong on purpose; do not guess.

Checked by Ahmed on screenshots, 2026-11-23 (phase 1 of T0.8).

## ai_signal_bot (the live bot)

| Setting | Value |
|---|---|
| Builder | Dockerfile |
| Dockerfile path | `Dockerfile` |
| Custom start command | none (the Dockerfile `CMD ["python","bot.py"]` runs) |
| Restart policy | Always (no max retries) |
| Replicas | 1 (never more: one process owns the volume and the exchange account) |
| Region | EU West |
| Static outbound IPs | ON (the Binance API key is IP-restricted to them) |
| Draining seconds | 120 (variable `RAILWAY_DEPLOYMENT_DRAINING_SECONDS=120`) |
| Volume | `ai_signal_bot-volume` mounted at `/data` |
| Healthcheck path / timeout, cron, pre-deploy, watch paths | none |

## futures-trainer (research job)

| Setting | Value |
|---|---|
| Builder | Dockerfile |
| Dockerfile path | `Dockerfile` |
| Custom start command | `python train_futures.py --mode full` (without it the Dockerfile CMD would start the BOT) |
| Cron schedule | `20 3 2,3,4,5 * *` (UTC: day 2 03:20 = the monthly run; day 3 03:20 = the DEAD-MAN check, it never trains; day 4 03:20 = the automatic brain month (`MONTHLY_BRAIN_AUTO`); day 5 03:20 = the brain DEAD-MAN) - was `20 3 2,3,4,5 * *` until the brain auto month (a cron without days 4 and 5 silently switches the brain off); Ahmed changes it in the dashboard |
| Restart policy | Never |
| Replicas | 1 |
| Region | EU West |
| Static outbound IPs | OFF (public data only, no keys) |
| Volume | its own volume at `DATA_DIR` (never the bot's volume) |
| Healthcheck, pre-deploy, watch paths | none |
| Config-as-code file | none: the service's "Railway Config File" field was always empty, so `railway.job.json` was never used; the file was deleted in T0.8 step 20 |

Variable VALUES are never written here (they hold secrets); only the NAMES are listed, in the next section. The trainer must never carry the bot's exchange keys or bot token.

## Variable names (no values; read 2026-11-25; the defaults of everything not listed live in `config.py`)

Rule: a variable that is not listed here is not set, so the code default applies. A name marked **secret** must never be pasted into chat, code, a log or a commit.

### ai_signal_bot (32 set by us + Railway's own)
| Name | What it controls | |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | the bot's Telegram token | secret |
| `TELEGRAM_CHAT_ID` | the owner's chat id (the only chat the bot answers) | |
| `BACKUP_CHAT_ID` | chat that receives the daily backup file | |
| `BINANCE_API_KEY`, `BINANCE_API_SECRET` | read-only account key (balance, positions, income) | secret |
| `BINANCE_LIVE_TRADE_API_KEY`, `BINANCE_LIVE_TRADE_API_SECRET` | the key that places live orders (IP-restricted to the static IPs) | secret |
| `BINANCE_TESTNET_API_KEY`, `BINANCE_TESTNET_API_SECRET` | testnet engine key | secret |
| `LIVE_TRADING_ENABLED` | master switch of the live engine | |
| `EXECUTION_MODE` | testnet engine on/off (`testnet`) | |
| `RISK_PCT` | % of the balance risked per trade (never changed without Ahmed) | risk |
| `MAX_OPEN`, `MAX_PENDING` | signal-layer caps | |
| `MAX_OPEN_LIVE` | live positions cap (bot + manual), hard-enforced | risk |
| `LEVERAGE` | leverage used for sizing/margin | risk |
| `MAX_NOTIONAL_PER_TRADE`, `MAX_TOTAL_MARGIN` | entry notional / total margin caps (both engines) | risk |
| `ACCOUNT_BALANCE` | fallback balance when the exchange balance cannot be read | |
| `ENTRY_WINDOW_HOURS` | how long a signal stays enterable | |
| `MIN_VOLUME_USD` | universe liquidity floor | |
| `FUTURES_ONLY` | restrict the universe to futures-listed coins | |
| `TIMEZONE` | display timezone of messages | |
| `FLAT_CHECK` | 60 s 'position flat?' check per engine | flag |
| `SAME_DIR_HALF_SIZE` | half risk when >= 3 same-direction positions are open | flag |
| `LIVE_STARTUP_ORPHAN_RECOVERY` | adopt/protect an 'entering' signal after a restart | flag |
| `LIVE_USER_STREAM` | live user-data stream (reconcile on every order event) | flag |
| `FUTFEED_ENABLED` | futures kline feed | flag |
| `SHADOW_ENABLED` | shadow (challenger) comparison | flag |
| `SHADOW_COMMITTEE` | A65: the seed-committee shadow books C1/C2 (one registry entry, 3 members; needs SHADOW_ENABLED and the registered entry); never trades; default off | flag |
| `LIVE_COMMITTEE_C1` | A65 (HIGH): a champion signal is kept only if the other committee members agree; a filter, never adds a trade; any problem = unfiltered + one alert; default off, NOT to be switched on before Ahmed's decision | flag |
| `BAN_ALERT_QUIET` | A67 (LOW): a spot 418/429 ban that ends before :57 of its hour is logged and counted in the daily report instead of a Telegram alert; longer bans alert as before; default off | flag |
| `STATUS_EXPORT_WIDGET` | A70 (LOW): a `widget` block in status.json for the iPhone widget ($ balance / equity / baseline, today R, open positions); read by GET /api/widget; default off | flag |
| `SPOT_FEED` | spot kline WebSocket feed (`off` / `audit` / `on`) | flag |
| `HEALTHCHECK_URL` | external heartbeat ping URL (the hourly check) | secret |
| `WATCHDOG_ENABLED` | the 5-minute read-only verifier (default off) | flag |
| `WATCHDOG_URL` | ping URL of the SECOND healthchecks.io check (period 5 min, grace 5 min, e-mail alert only) | secret |
| `WATCHDOG_INTERVAL_S` | seconds between verifier passes (default 300, minimum 60) | |
| `WATCHDOG_IGNORE_SYMBOLS` | comma-separated symbols whose positions may have no stop (default: empty) | |
| `RUN_NOW` | run a cycle at start-up instead of waiting for the hour | |
| `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` | 120 (Railway's own variable that we set) | |

Not set today (code default): `FINALIZE_DOUBLE_FLAT`, `PANIC_EXTENDED`, `CLOSE_LIVE_COMMAND` (default `refuse`), the daily-loss, equity-stop and rolling-average limits, `TESTNET_NOTIFY`, `LIVE_DUST_SWEEP`, `AUTO_TRACKER_MESSAGES`. The effective flags are shown by `/flags`.

### futures-trainer (14)
| Name | What it controls | |
|---|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | bucket credentials (the bucket `smartbot-models`) | secret |
| `AWS_ENDPOINT_URL`, `AWS_S3_BUCKET_NAME`, `AWS_DEFAULT_REGION`, `S3_ADDRESSING` | where the bucket is | |
| `DATA_DIR` | the trainer's own volume (never the bot's) | |
| `JOB_ENABLED`, `JOB_MODE` | whether the job runs and which job (`full`, ...) | |
| `MAX_RSS_MB` | the trainer's own memory guard | |
| `NUM_THREADS` | CPU threads | |
| `YEARS` | years of history | |
| `RESEARCH_TG_TOKEN` | the research bot's Telegram token (a different bot from the live one) | secret |
| `RESEARCH_CHAT_ID` | chat of the research messages | |

Rules that must not change by accident:
- Trainer cron stays `20 3 2,3,4,5 * *` (QA 2026-12-09: the old `20 3 2,3 * *` would switch the automatic brain off), restart policy stays Never. With restart Always a finished job would be restarted in a loop.
- Do not deploy the trainer on days 2-5 between 03:00 and 06:00 UTC (the guard window): a deploy there can start the monthly run.
- The bot keeps its static IPs and its volume; a new service or a changed region loses both.

## What a trainer deploy does now that it is a cron service

With a cron schedule set, a deploy does NOT run the job: it builds and then waits for the next scheduled time, so the
deploy log stays empty. To see the start-up guard lines (`monthly: start ...`, `monthly: schedule decision = ...`,
`monthly: not scheduled, exit (...)`) the job has to actually run.

## Dead-man alert (day 3)

The monthly job cannot tell you it did not run. The cron therefore also fires on day 3 (03:20 UTC): that start never trains (`schedule_check` is day 2 only), it looks at `last_run.json` and sends ONE Telegram message to the research chat when
(a) no finished run is recorded for the month (killed by the OS / OOM, never started, crashed without a marker; a failed run is NOT retried automatically), or (b) the month's run finished as a DRY RUN (MONTHLY_PUBLISH not true, nothing uploaded).
A day-2 start AFTER the 06:00 window with no run recorded alerts at once ("late start"). At most one alert per month and kind (`deadman.json` on the trainer volume). It needs JOB_ENABLED=true and the research-chat variables like the monthly run itself.
Container memory: every `[G5]` line also prints the container (cgroup) memory now / peak / limit next to the process RSS, so the number a dashboard shows can be compared with the job's own.

## Running the trainer by hand

Preferred: the CLI "run now". Railway docs (`railway cron run`, alias `trigger`) trigger an off-schedule run of a
service that has a cron schedule; the run shows up in `railway cron list` (it can take a few minutes).

1. In the trainer service Variables set `MONTHLY_FORCE_RUN=true` (skips the day/time/once-per-month guard) and, for a
   report that publishes nothing, `MONTHLY_REPORT_ONLY=true`. Add any other flag the task needs
   (for example `MONTHLY_STABILITY_WINDOWS=4`). Saving variables stages a redeploy: apply it; it will not run, it waits for the cron.
2. From the repo folder, linked to the trainer service:
   `railway link` (pick the project, environment and the futures-trainer service), then
   `railway cron run --yes` (without `--yes` it asks to confirm).
3. Watch it: `railway cron list` (status RUNNING / EXITED / CRASHED / SKIPPED), and the deploy logs of the new run.
   A run is SKIPPED if the previous one is still running; wait for it to exit.
4. When it has finished REMOVE `MONTHLY_FORCE_RUN` and `MONTHLY_REPORT_ONLY` (and any other one-off flag) and apply.
   If `MONTHLY_FORCE_RUN` stays set, the next cron fire on day 2 would run even when it had already run that month.

Fallbacks, if "run now" does not work (the dashboard button has a mixed record in community reports, and docs do not describe it):
- Temporarily set the cron schedule to a time a few minutes ahead (UTC, at least 5 minutes between runs), with `MONTHLY_FORCE_RUN=true`,
  wait for it to fire, then restore the cron to exactly `20 3 2,3,4,5 * *` and remove the flags.
- Or clear the cron schedule, deploy (a service without a schedule runs on deploy, restart policy Never), then restore the cron.
  Check the restored value character by character afterwards.

Always finish by re-checking in Settings: cron `20 3 2,3,4,5 * *`, restart Never, start command as above, no leftover `MONTHLY_*` one-off variables.

## Bot service: Variables as of 2026-12-09 (QA)
The values decided by Ahmed (details and dates: `docs/AUTOPILOT.md` section 5b; compare with the bot's `/flags`). A flag not listed keeps its code default. Secrets are never written here.
| Variable | Value |
|---|---|
| `RISK_PCT` / `LEVERAGE` / `MAX_OPEN_LIVE` | 0.35 / 10 / 5 (`/reset_risk` always returns to these Railway values, never the code defaults) |
| `TELEGRAM_RISK_CONTROLS` | true (`/set_risk` 0.10-1.00, `/set_leverage` 2-10, `/set_max_trades` 1-10; a raise needs a second confirm that states the worst case in % and $) |
| `SPOT_FEED` / `FETCH_TIMING` | on / feed |
| `LIVE_DAILY_PROVISIONAL_R`, `RECONCILER_ENABLED`, `LIVE_RISK_RECONSTRUCT`, `DRIFT_ENABLED`, `PROMOTE_READY_NOTICE`, `WEEKLY_SUMMARY`, `NEEDS_AHMED_NOTICE`, `BROADCAST_REALTIME` | true |
| `STATUS_EXPORT_ENABLED` / `STATUS_EXPORT_INTERVAL_S` | true / 60 (the page is stale after max(5 min, 2 x the interval)) |
| `DRIFT_REF_MEAN_R` / `DRIFT_REF_STRESSED_R` | 0.0995 / 0.0827 |
| `STATUS_EXPORT_BRAIN` | false until Ahmed's key decision |
| QA fix train flags (all default off; switch on one per hour window, in this order, each checked on the next cycle): `SL_ALGO_SWEEP, SL_ALGO_STREAM`, `MARGIN_CAP_REAL_LEVERAGE`, `MODE_SWITCH_SAFETY_GATES`, `STARTUP_LIVE_RECONCILE` | not set yet |

Sizing display (QA Q9): the numbers on a signal card (size, margin, liquidation) are for manual followers. The engine sizes from the balance it reads at entry and stores the risk % it really used (`risk_pct_at_entry`); since the QA train the card shows the SL-safe leverage `min(LEVERAGE, max_lev)` the engine uses, and labels the TP hit rates as in-sample.

Sources: Railway docs, [cron jobs](https://docs.railway.com/cron-jobs) and [`railway cron`](https://docs.railway.com/cli/cron).
