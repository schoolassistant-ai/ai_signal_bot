# Live change log (rule from 2026-12-26: one live change per 24 h, logged before and after)

## 2026-12-27 08:20 UTC - master e32c7a8 (train 20261227a: A75 + A76 + rm/B-brain-alpha c183d5d)
- Before: master 738eabd (train 20261226a). Flags: PROMOTE_REFIT_EVIDENCE did not exist, MODEL_PROMOTION=false.
- Change: A75 live_vs_sim price_scale fix (tool only); A76 /promote check 7 reads a refit's own walk-forward evidence behind PROMOTE_REFIT_EVIDENCE (default off) plus four additive keys in monthly_job.evidence_block; Lane B stoprules.py (report-only, MONTHLY_STOPRULES off).
- After (bot logs 08:20-08:21): clean start, no error/traceback lines, state open=5 closed=293, startup recovery 0 entries, user data streams connected, equity stop on (equity ~321.7 USD), cycle 07:00 ran (24 coins, 0 candidates, peak RSS 377 MB), PROMOTE_REFIT_EVIDENCE=false (default), MODEL_PROMOTION=false (default).
- Live behaviour change expected: none (flag off). The trainer picks up the new evidence_block keys at the next refit (2027-01-02).

## 2026-12-27 11:13 UTC - master cf5e07c (train 20261228a: A77 + A78 + A79 + rm/B-queue-gate-passed)
- Before: master e32c7a8 (08:20 UTC the same day, only 3 h earlier: Ahmed relaxed the 24 h rule once because these are alert-only changes).
- Change: A78 blanks signature= in Binance request error text (logsafe.scrub) and ignores dashboard/.wrangler/; A79 adds repeated order-error codes to the health block and two alert-only Telegram messages (STALE_CYCLE_ALERT_H=3, STALE_BACKUP_ALERT_H=26, 0 = off) plus a backup_ok health event; A77 docs; B brain_queue.csv.
- After (bot logs 11:13-11:14): clean start, no error/traceback line, state open=5 closed=293, startup recovery 0 entries, watchdog started, equity stop on (equity ~321.7 USD), PROMOTE_REFIT_EVIDENCE=false and MODEL_PROMOTION=false (defaults).
- Seen afterwards: the 12:00 UTC cycle ran at 12:01 and the 13:00 and 14:00 UTC ones too, no stale alert in the first 3 h, no errors, no further restart; first backup_ok event 2026-12-28 00:01:34 UTC (one event, no backup alert).

## 2026-12-28 - master e938c2d (train 20261228b: rm/B-funding-sim-r1 + rm/B-derivs-join-r1 + rm/B-preregs-1227-r1 + A80)
- Before: master cf5e07c (2026-12-27 11:13 UTC).
- Change: research/trainer side only: spot_report funding simulation (default off), new derivs.py (not imported by the bot) and one default-off option MONTHLY_FUTARCHIVE_METRICS in monthly_job, frozen preregs I-020..I-022, brain_queue/ledger rows, docs. No bot, execution, state or risk code.
- Live behaviour change expected: none. (Push time not logged at the time; the bot logs were not re-read after this push.)

## 2026-12-29 13:07 UTC - master 53a11b4 (train 20261229a: rm/B-combined-wiring + rm/B-chat-send-diag + rm/B-stoprules-equity)
- Before: master e938c2d.
- Change: research/trainer side only, all report-only and default off: posfilter.py and edgestrata.py wired into monthly_job (MONTHLY_POSFILTER, MONTHLY_EDGESTRATA), chat-send diagnostics in monthly_job, stoprules equity variant. No bot, execution, state or risk code. Held until Lane B's trainer download finished (a master push restarts the trainer).
- After (bot logs 13:07-13:08): clean start (one Starting Container), no error/traceback line, state open=0 closed=299, startup recovery 0 entries, watchdog started, equity stop on (wallet 317.56 USD), cycle 12:00 ran (34 coins, 1 candidate, 0 sent by the cap, peak RSS 362 MB), PROMOTE_REFIT_EVIDENCE=false and MODEL_PROMOTION=false.
- Live behaviour change expected: none.

## 2026-12-30 ~05:19 UTC - Railway variable (no code push): SAME_DIR_HALF_SIZE testnet -> both
- Before: SAME_DIR_HALF_SIZE=testnet (env); master 53a11b4.
- Change: Ahmed set SAME_DIR_HALF_SIZE=both on the bot service (Railway Variables). The second and later same-direction entries now get half size on the live account too, not only on testnet. No code change.
- After (bot logs 05:19): one container start, no error/traceback line, startup recovery 0 entries, watchdog started, equity stop on (wallet 317.56 USD), cycle 04:00 ran (36 coins, 0 candidates, open 0), feature flags line shows SAME_DIR_HALF_SIZE=both (env).
- Still to see: the first live entry that is not the first of its direction (half size, SL placed as usual).

## 2026-12-30 ~05:53 UTC - Railway variable (no code push): PERF_GUARD_THRESHOLD = -9 (bridge) + /resume 05:54 UTC
- Before: the performance guard (a1) had paused new signals (state paused=True, reason guard): the last 50 closed signals averaged -0.235 R, below PERF_GUARD_THRESHOLD -0.15. The last signal sent was 2026-12-28 00:00 UTC; no new signals after that. /resume alone would have re-paused at the next cycle (the guard has no 'since resume' window).
- Change: Ahmed set PERF_GUARD_THRESHOLD=-9 on the bot service (redeploy ~05:53 UTC) and sent /resume at 05:54 UTC; /mode shows AUTO. Decision: a1 is alert-only (A82, not live yet).
- After (logs 05:53-06:03): one container start, no error/traceback, state paused=False, mode AUTO; the 05:00-candle cycle (logged 06:02) found 14 candidates and sent 5 (open 5, cap reached, 9 not sent), so trading is back.
- NOTE: remove PERF_GUARD_THRESHOLD (back to the default -0.15) when A82 is live and GUARDS_ALERT_ONLY is on; otherwise the a1 alert never fires.
- Also still in force: a2 (live last-100 average < -0.10 forces MANUAL) until A82 is live with the flag on; the equity stop and the daily loss limit always.

## 2026-12-30 ~11:08 UTC - master ae78829 (train 20261231a: A82 GUARDS_ALERT_ONLY + A81 docs)
- Before: master 53a11b4 (12-29 13:07 UTC); Railway variables PERF_GUARD_THRESHOLD=-9 and SAME_DIR_HALF_SIZE=both since the morning.
- Change: new flag GUARDS_ALERT_ONLY (default OFF). When on: a1 PERF_GUARD and a2 (live rolling-R) only send one Telegram alert per 24 h instead of pausing new signals / forcing MANUAL; the /mode switch and both resumes do not refuse on a bad rolling average; the /promote safety check still counts it; equity stop and daily loss limit unchanged. Flag off = behaviour unchanged. Local gate PASS, full GitHub matrix (run 52692429967) all green, two safety reviews: no blockers.
- After (bot logs 11:08): one container start, no error/traceback, state open=5 closed=299, startup recovery 0 entries, watchdog started, equity stop on (wallet 317.44 USD), paused=False, mode AUTO, GUARDS_ALERT_ONLY=false (default), PROMOTE_REFIT_EVIDENCE=false, MODEL_PROMOTION=false.
- Timing note: the push landed at about 11:07-11:08 UTC, 2-3 minutes before the :10 window start (nothing was running then; the trainer cron days are 2-5).
- Live behaviour change expected: none (flag off). To use it: set GUARDS_ALERT_ONLY=true AND remove PERF_GUARD_THRESHOLD (back to the default -0.15), otherwise the a1 alert never fires.

## 2026-12-31 ~04:16 UTC - Railway variables (no code push): GUARDS_ALERT_ONLY=true, PERF_GUARD_THRESHOLD removed
- Before: master ae78829 with GUARDS_ALERT_ONLY=false (default) and PERF_GUARD_THRESHOLD=-9 (the bridge of 12-30); SAME_DIR_HALF_SIZE=both.
- Change: Ahmed set GUARDS_ALERT_ONLY=true and removed PERF_GUARD_THRESHOLD on the bot service (redeploy ~04:16 UTC). Effect: a1 PERF_GUARD (last 50 bot-layer signals, threshold back to the default -0.15) and a2 (live last-100 average, -0.10) now only send one Telegram alert per 24 h; they no longer pause new signals or force MANUAL. The /mode switch and both resumes no longer refuse on a bad rolling average; the /promote safety check still counts it. Equity stop and daily loss limit unchanged.
- After (bot logs 04:16-04:17): one container start, no error/traceback, state open=5 closed=304, startup recovery 0 entries, watchdog started, paused=False, mode AUTO, GUARDS_ALERT_ONLY=true (env), PERF_GUARD_THRESHOLD no longer set, PROMOTE_REFIT_EVIDENCE=false, MODEL_PROMOTION=false; cycle 03:00 candle ran (47 coins, 5 candidates, none sent: cap 5 open).
- Expected: the last-50 mean is still below -0.15, so ONE a1 alert is due at the next check (then at most once per 24 h while it lasts); that is the alert-only behaviour, not a pause.

## Open follow-ups for A76 (before PROMOTE_REFIT_EVIDENCE is ever turned on; from the reviewer's second read)
1. Check a real wf.json (the December package): how many by_half keys? If 4, _wf_check_refit (ht >= 5) can never pass; align with recipe_ok (need = 4 if len >= 5 else len - 1).
2. Recipe fingerprint guard: use the refit path only if the package's recipe / feature set / params (or code commit) match the champion's; otherwise the strict path.
3. Wording: dd_not_worse comes from mtm_maxdd_vs_reference (the recipe reference), not the champion's drawdown; say so in the /promote text.
