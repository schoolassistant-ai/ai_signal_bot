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
- Still to see: the 12:00 cycle, the 00:00 UTC backup (a backup_ok event appears), and no false stale alert in the first 3 h.

## Open follow-ups for A76 (before PROMOTE_REFIT_EVIDENCE is ever turned on; from the reviewer's second read)
1. Check a real wf.json (the December package): how many by_half keys? If 4, _wf_check_refit (ht >= 5) can never pass; align with recipe_ok (need = 4 if len >= 5 else len - 1).
2. Recipe fingerprint guard: use the refit path only if the package's recipe / feature set / params (or code commit) match the champion's; otherwise the strict path.
3. Wording: dd_not_worse comes from mtm_maxdd_vs_reference (the recipe reference), not the champion's drawdown; say so in the /promote text.
