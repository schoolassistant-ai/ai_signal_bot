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
| futrec (futures data recorder, its own Railway service) | continuous | its own healthchecks check | ON since 2026-12-07 07:02 UTC |
| Monthly trainer job: retrain, walk-forward evidence, package publish (never live without /promote) | day 2 03:20 UTC; dead-man check day 3 03:20 | Telegram package + verdict | ON |
| Reconciler (A32): exchange vs bot, read-only | daily 00:30 UTC + /reconcile | Telegram (loud on crit) | ON since 2026-12-07 (/reconcile: all matched) |
| Dashboard export (A35): signed snapshot to the private page | 5 min | the page | built on rm/A35, flag OFF |
| Drift detector: live/shadow decay + feature drift (warnings quiet, confirmed decay loud; it recommends, Ahmed decides; no automatic action) | daily 00:40 UTC + /drift | Telegram + Drift panel | being built (rm/A37), flag OFF |
| Brain (Lane B): runs the research queue, writes results, verdicts and proposals | continuous / per study | `research/lab/*.csv` → dashboard | being set up by Lane B |

## 2. What still needs Ahmed (never automatic)
- **Master pushes:** the ONE push command per train, between :10 and :50, never on the 2nd of the month 03:00–06:00 UTC.
- **Any Railway Variable:** turning a flag on or off, keys, the dashboard secrets.
- **Risk settings:** RISK_PCT, MAX_OPEN_LIVE, leverage, loss limits, equity stop. No one else changes them.
- **Model changes:** `/promote` or `/rollback` of a model. Any live use of a brain result is a HIGH-tier change behind a flag.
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
Each flag date assumes the previous step was clean. One flag a day at most, switched between :10 and :50.
| Date | Item | Owner |
|---|---|---|
| 12-07 | DONE: `RECONCILER_ENABLED` and `LIVE_RISK_RECONSTRUCT` ON (`/flags` verified, `/reconcile` all matched) | Ahmed |
| 12-07 | DONE: push `rm/train-20261207c` (Lane B exit-i001 + lab design) | Ahmed |
| 12-07 | DONE: fetch timing decided from `/weight`: :01:15, retried at :07 on a 418/429; the weight probe stays on | Ahmed |
| 12-07 | Push `rm/train-20261207d` (A35 dashboard, A36 docs, A37 drift, A38 fetch timing, Lane B feature_ref + lab decisions). Missed window: 12-08, first window | Ahmed |
| 12-07 | Cloudflare side of the dashboard (steps A–C); the R2 token, secrets and Railway variables after the train is on master | Ahmed |
| 12-08 | `FETCH_TIMING=early` (after the A38 train is on master); watch the `/weight` timing line for a day | Ahmed |
| 12-08 | `TELEGRAM_ASYNC_LIVE=true` (watch one redeploy) | Ahmed |
| 12-09 | `LIVE_DAILY_PROVISIONAL_R=true` | Ahmed |
| 12-07 | DONE: A35 dashboard safety review fixes + full matrix; A37 drift build + review | Lane A |
| 12-10 | `STATUS_EXPORT_ENABLED=true` after the A35 deploy and the Cloudflare setup; open the page logged out to confirm Access blocks it | Ahmed |
| 12-10 | `feature_ref.json` in the trainer package; brain v1 writes `studies.csv` and `brain_queue.csv` | Lane B |
| 12-11 | `DRIFT_ENABLED=true` (after its build is on master) | Ahmed |
| 12-12 | AUTOPILOT target: all monitors on; from here only the checklists and decisions | Ahmed |
| 12-20 | Autopilot review: the first full week on the dashboard; fix list | Ahmed + Lane A |
| 2027-01-02 | Monthly trainer run, 03:20 UTC (no master push 03:00–06:00) | trainer |
| 2027-01-03 | Monthly checklist | Ahmed |

## 6. If something goes wrong on autopilot
- **Loud SL message:** the watchdog has already tried to restore the stop. Check `/status` and `/orders`. `/stop_all` is always available.
- **Equity stop or rolling limit tripped:** the bot is already in MANUAL. Nothing restarts it alone. Decide after reading the week.
- **Service down (healthchecks):** open Railway for that service; a redeploy is a restart, not a code change.
- **Dashboard STALE:** the bot keeps trading. The export is the only thing that stopped. Check the bot's logs for `status export failed`.
