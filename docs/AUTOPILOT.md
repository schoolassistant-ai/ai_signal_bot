# AUTOPILOT: what runs alone, what still needs Ahmed (target about 2026-12-12, review 2026-12-20)
2026-12-07, after Ahmed approved the scope cut: reach "autopilot" by about 12-20; corrected the same day: target about 12-12, review on 12-20. Remaining research moves to the automatic "brain" (Lane B).
- "Autopilot" means the system trades, protects itself, checks itself and reports, without anyone watching. Ahmed spends about 10 minutes a week and 10 minutes a month, plus the decisions only he may take.
- Nothing in this file changes a risk setting.

## 1. What runs alone
| What | When | Where it reports | State today |
|---|---|---|---|
| Hourly cycle: scan, signals, live entries with the SL placed on the exchange | every hour at :00 | Telegram | ON |
| Live SL watchdog: every live position keeps a closing STOP on the exchange; it restores the stop if it is missing | every few seconds | Telegram (loud) | ON |
| Risk limits: daily loss limit 3R (blocks new entries until 00:00 UTC), equity stop, rolling-100 R < −0.10 → MANUAL | every entry / every cycle | Telegram (loud) | ON (values unchanged) |
| Dead-man heartbeat (healthchecks.io): a missed cycle pages | hourly | healthchecks e-mail/app | ON |
| Read-only verifier (`WATCHDOG_ENABLED`): every position has a closing stop, the loops are alive | 5 min | its own healthchecks check | per Railway variable |
| Daily backup and daily report | daily | Telegram | ON |
| Shadow runner: champion and challengers scored in shadow, signal-rate drift monitor | hourly | /shadow, daily line | ON (`SHADOW_ENABLED`) |
| Seed committee shadow books C1/C2 (A65; counts only until the prereg's Stage 1) | hourly | /shadow, dashboard Models table | ON since 12-14 (`SHADOW_COMMITTEE`); the live filter `LIVE_COMMITTEE_C1` stays OFF |
| futrec (futures data recorder, its own Railway service) | continuous | its own healthchecks check | ON since 2026-12-07 07:02 UTC |
| Monthly trainer job: retrain, walk-forward evidence, package publish (never live without /promote) | day 2 03:20 UTC; dead-man check day 3 03:20 | Telegram package + verdict | ON |
| Reconciler (A32): exchange vs bot, read-only | daily 00:30 UTC + /reconcile | Telegram (loud on crit) | ON since 2026-12-07 (/reconcile: all matched) |
| Dashboard export (A35): signed snapshot to the private page | 5 min | the page | on master since 12-07, flag OFF; go-live 12-09 (`docs/DASHBOARD_GOLIVE.md`). Brain panels from the trainer bucket: A41, `STATUS_EXPORT_BRAIN` OFF |
| Drift detector: live/shadow decay + feature drift (warnings quiet, confirmed decay loud; it recommends, Ahmed decides; no automatic action) | daily 00:40 UTC + /drift | Telegram + Drift panel | A37 books part on master (12-07); A39 feature part in train 20261208; `DRIFT_ENABLED` OFF. The feature PSI finding stays QUIET until Lane B's calibration passes (Ahmed 12-08) |
| Brain (Lane B): runs the research queue, writes results, verdicts and proposals | monthly trainer stage (`MONTHLY_BRAIN`, off) | `research/brain/` in the trainer bucket → dashboard | v1 in train 20261208, off |
| Spot feed (A33): the hourly cycle's candles from the spot websocket feed | hourly | `/spotfeed`, `/s` | `SPOT_FEED=on` since 2026-12-08 07:1x UTC |
| "Ready for /promote" notice (A40): one quiet message when a challenger passes every model gate | daily 01:xx UTC | Telegram (quiet) | in train 20261208, `PROMOTE_READY_NOTICE` OFF (needs `SHADOW_ENABLED`) |

## 2. What still needs Ahmed (never automatic)
- **Master pushes:** the ONE push command per train, between :10 and :50, never on days 2–5 of every month between 03:00 and 06:00 UTC (trainer cron `20 3 2,3,4,5 * *`, Ahmed 2026-12-08).
- **Any Railway Variable:** turning a flag on or off, keys, the dashboard secrets.
- **Risk settings:** RISK_PCT, MAX_OPEN_LIVE, leverage, loss limits, equity stop. No one else changes them.
- **Model changes:** `/promote` or `/rollback` of a model. Any live use of a brain result is a HIGH-tier change behind a flag.
  - **Refit policy (Ahmed 2026-12-08: option (a)):** every monthly refit runs in shadow as a challenger; it goes live only when Ahmed runs `/promote <id>` after the gate table passes. Nothing promotes itself. `MODEL_PROMOTION` stays off until Ahmed decides; gate 7 (walk-forward +0.02R, ≥2 SE in ≥4/5 half-years) stays strict.
  - **Model choice (2026-12-08):** fut1 (futures-trained) is dropped as a candidate: it is worse than the champion in shadow. The 12-01 spot refit stays in shadow until it has about 14 days (near 12-16) and 60 scored trades.
- **Brain proposals** marked `needs_ahmed = yes`: accept or reject.
- **Money:** deposits, withdrawals, `/reset_baseline`.
- **Answering a loud alert:** an SL problem, the equity stop, a reconciler crit, a drift alert, or a service down.

## 3. Weekly checklist (about 10 minutes, for example Sunday)
1. Open the dashboard. The banner is green and the snapshot is less than 15 minutes old.
2. **Positions:** every row shows SL on exchange = yes; nothing is older than 48 h.
3. **P&L:** this week's R; rolling-100 R above −0.10 with margin; equity distance to the floor above 5 %.
4. **Services:** bot cycle < 75 min, SL tick < 2 min, every healthchecks check "up", reconciler: no crit in the last 7 days.
5. **Models / Drift:** no drift flag. If the D1 warn shows, read it; nothing to do unless it becomes an alert.
6. **Brain:** any row with `needs_ahmed = yes` → decide or note "next week".
7. **Calendar:** nothing red (overdue).
8. **Flags:** the ON set is the one you expect (compare with section 5 below).
9. Telegram: scroll the week once for ⛔ or 🚨 lines you have not answered.

## 4. Monthly checklist (about 10 minutes, on day 3 or 4 of the month)
1. **Trainer:** the monthly package arrived on day 2 and the verdict is in the Models panel. The day-3 dead-man did NOT page.
2. **Promote?** Only if the verdict is pass AND the shadow comparison over its own window agrees. Otherwise do nothing; the champion stays.
3. **Cost:** read the Railway Usage page and add one row per service to `docs/costs.csv` (Lane A commits it with the next train). Cloudflare should still be $0.
4. **Keys:** Binance API key still IP-restricted; read-only keys still read-only (`/flags` and the startup line show it); nothing new in the Railway Variables you did not add.
5. **Backups:** one backup from this month opens (the restore dry run, `tools/restore_backup.py --list`).
6. **Research:** read the verdicts that changed this month (Research panel); close or park what is stale.
7. **Calendar:** add next month's dated items.

## 5. Dated items to 12-20 (proposed: Ahmed confirms or moves them; mirrored in `docs/calendar.csv`)
Each flag date assumes the previous step was clean. Ahmed 2026-12-08: every remaining flag moves to 12-08/12-09 so building ends 12-09 and 12-10/12-11 are QA (`docs/QA_PLAN.md`). So on 12-09 there is ONE flag per hourly window (:10–:50), in the order below, each checked on the next cycle before the next one.
| Date | Item | Owner |
|---|---|---|
| 12-07 | DONE: `RECONCILER_ENABLED` and `LIVE_RISK_RECONSTRUCT` ON (`/flags` verified, `/reconcile` all matched) | Ahmed |
| 12-07 | DONE: push `rm/train-20261207c` (Lane B exit-i001 + lab design) | Ahmed |
| 12-07 | DONE: fetch timing decided from `/weight`: :01:15, retried at :07 on a 418/429; the weight probe stays on | Ahmed |
| 12-07 | DONE: push `rm/train-20261207d` (A35 dashboard, A36 docs, A37 drift, A38 fetch timing, Lane B feature_ref + lab decisions). Missed window: 12-08, first window | Ahmed |
| 12-07 | DONE: Cloudflare side of the dashboard (page, Access, TEAM_DOMAIN, ACCESS_AUD); the logged-out check is blocked | Ahmed + Lane A |
| 12-08 | DONE: `SPOT_FEED=on` (07:1x UTC); check `/spotfeed` and `/s` after the 08:00 cycle. Rollback: `SPOT_FEED=audit` + Deploy | Ahmed |
| 12-08 | DONE: decisions: refit policy (a) shadow + `/promote`; fut1 dropped; drift PSI stays quiet until calibrated; gate 7 strict | Ahmed |
| 12-08 | `TELEGRAM_ASYNC_LIVE=true` at 08:10 UTC if the 08:00 cycle is clean (watch one redeploy) | Ahmed |
| 12-08 | Push `rm/train-20261208` 09:10–09:50 UTC (A39 drift features, A40 promote notice, Lane B brain v1 + lab docs) | Ahmed |
| 12-08 | Push `rm/train-20261208b` 10:10–10:50 UTC (A41 brain reader, this file, Lane B 7676287) | Ahmed |
| 12-09 08:10 | `LIVE_DAILY_PROVISIONAL_R=true` | Ahmed |
| 12-08 | DONE: `WEIGHT_PROBE=false` (the 08:00 418 was the probe's ping into an already-banned shared IP; the cycle ran on feed data at 08:05); `FETCH_TIMING=early` dropped | Ahmed |
| 12-09 09:10 | `FETCH_TIMING=feed` once A45 is on master (the cycle at :01 with no spot REST when the feed covers everything, else the normal :03–:05 window; QA_PLAN section 10) | Ahmed |
| 12-09 10:10 | `DRIFT_ENABLED=true` (A39 on master after train 20261208; PSI findings stay quiet) | Ahmed |
| 12-09 11:10 | `PROMOTE_READY_NOTICE=true` (needs `SHADOW_ENABLED`, which is on) | Ahmed |
| 12-09 12:10 | Dashboard go-live: R2 token, HMAC secret, healthchecks read-only key, Railway variables, `STATUS_EXPORT_ENABLED=true`, logged-out check (`docs/DASHBOARD_GOLIVE.md`) | Ahmed (+ Lane A redeploys the page) |
| 12-09 13:10 | `WEEKLY_SUMMARY=true` (A43, if on master) | Ahmed |
| 12-09 14:10 | `STATUS_EXPORT_BRAIN=true` ONLY after Ahmed's key decision (go-live doc, options a/b/c); otherwise it waits with a reason | Ahmed |
| 12-09 | Brain-winner shadow book flag: only if built, reviewed and gated on 12-09; otherwise after QA | Ahmed |
| 12-09 | A47 build: friends' channel target / SL messages near real time from the futures kline stream's running high/low; the candle-close check stays the fallback; never the same event twice. Ahmed 12-08: the channel shows the real-time order of events (e.g. target 1, then SL in the same hour); the tracker's stats stay as they are. Flag off | Lane A |
| 12-07 | DONE: A35 dashboard safety review fixes + full matrix; A37 drift build + review | Lane A |
| 12-10 | DONE: `feature_ref.json` in the trainer package | Lane B |
| 12-10 | Brain v1 on master (train 20261208); its first run writes `research/brain/latest.json` + rows | Lane B |
| open | Drift PSI calibration (`docs/DRIFT_PSI_CALIBRATION.md`, trainer stage `MONTHLY_DRIFT_CALIB`); then Ahmed decides `PSI_LOUD` | Lane B → Ahmed |
| ~12-16 | Spot refit decision: 14 days + 60 scored trades in shadow, then `/promote` table | Ahmed |
| 12-10 – 12-11 | Full-project QA (`docs/QA_PLAN.md`); no building, fixes only | Ahmed + Lane A + Lane B |
| 12-12 | AUTOPILOT: QA handover done (QA_PLAN section 12); from here only the checklists and decisions | Ahmed |
| 12-20 | Autopilot review: the first full week on the dashboard; fix list | Ahmed + Lane A |
| 2027-01-02 | Monthly trainer run, 03:20 UTC (no master push 03:00–06:00 UTC on days 2–5). Lane Q's no-lookahead notes, measured at this refit and decided then: **L1** the count of coins dropped for NaN features (from the drift counters, `/drift`); **L2** the `windowed_2500` parity check on the refit's data | trainer + Lane Q |
| 2027-01-04 | First automatic brain month, 03:20 UTC (`MONTHLY_BRAIN_AUTO`; day 5 = brain dead-man) | trainer |
| 2027-01-03 | Monthly checklist | Ahmed |

## 5b. Expected `/flags` on 2026-12-09 (building complete, master ab83e3a)
Compare with the live `/flags`; any difference is a QA issue. The code defaults are in `config.FEATURE_FLAGS`; the Railway-set values below were decided by Ahmed (calendar above). Lane A could not read the live `/flags` or Railway, so the "ON" column is from the decisions and must be confirmed by the live output.
| Flag | Expected value | Source |
|---|---|---|
| SPOT_FEED | on | env (12-08) |
| RECONCILER_ENABLED, LIVE_RISK_RECONSTRUCT | true | env (12-07) |
| LIVE_DAILY_PROVISIONAL_R | true | env (12-09 08:10) |
| FETCH_TIMING | feed | env (12-09 09:10) |
| DRIFT_ENABLED | true | env |
| PROMOTE_READY_NOTICE | true | env |
| WEEKLY_SUMMARY | true | env |
| STATUS_EXPORT_ENABLED | true (interval 60 s) | env |
| NEEDS_AHMED_NOTICE | true | env |
| TELEGRAM_RISK_CONTROLS | true | env |
| BROADCAST_REALTIME | true | env (BROADCAST_ENABLED must be true for it to do anything) |
| TELEGRAM_ASYNC_LIVE | true if set on 12-08, else default false | confirm live |
| DRIFT_REF_MEAN_R / DRIFT_REF_STRESSED_R | 0.0995 / 0.0827 (shown by `/drift`) | env |
| STATUS_EXPORT_BRAIN | false (waits for Ahmed's key decision) | default |
| SL_ALGO_SWEEP, SL_ALGO_STREAM, MARGIN_CAP_REAL_LEVERAGE, MODE_SWITCH_SAFETY_GATES, STARTUP_LIVE_RECONCILE | false until the QA fix train is deployed, then switched on one per hour window (Ahmed) | default |
| STATUS_EXPORT_BTC, STATUS_EXPORT_DOLLARS, BRAIN_SHADOW | confirm live (default false) | - |
| WEIGHT_PROBE | false | env (12-08) |
| SHADOW_COMMITTEE | true (the seed-committee shadow books C1/C2, paper only) | env (12-14) |
| LIVE_COMMITTEE_C1 | **false** (default; never set before Ahmed's decision at the early-January review: a true here is a QA issue) | default |
| BAN_ALERT_QUIET | default false until Ahmed sets it (A67); true = quiet spot bans | default |
| RISK_PCT / LEVERAGE / MAX_OPEN_LIVE | 0.35 / 10 / 5 (source env, no override) | env |
Every other flag: its code default (`config.FEATURE_FLAGS`). No line may say "env value ignored".

## 6. If something goes wrong on autopilot
- **Loud SL message:** the watchdog has already tried to restore the stop. Check `/status` and `/orders`. `/stop_all` is always available.
- **Equity stop or rolling limit tripped:** the bot is already in MANUAL. Nothing restarts it alone. Decide after reading the week.
- **Service down (healthchecks):** open Railway for that service; a redeploy is a restart, not a code change.
- **Dashboard STALE:** the bot keeps trading. The export is the only thing that stopped. Check the bot's logs for `status export failed`.
