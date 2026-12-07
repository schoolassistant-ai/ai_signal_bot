# DESIGN NOTE: drift detector (read-only, flag off). 2026-12-07
Goal: find out early, without Ahmed looking, that a model has stopped working (performance decay) or that its inputs no longer look like the data it was trained on (feature drift).

**Scope:** report only, on Telegram and on the dashboard Drift panel.
- **Flag:** `DRIFT_ENABLED`, default OFF.
- **Never** changes a model, a threshold, a size, an SL or a mode. It never promotes, demotes or suspends anything.
- **Exception:** the shadow runner's EXISTING suspend-after-N-failures rule stays as it is. That rule is about crashes, not drift.
- **What an alert means:** "look at this". Any automatic action (for example "drop to MANUAL when live decay is confirmed") is a separate HIGH-tier decision for Ahmed later, behind its own flag. This note does not propose one.

## 1. What already exists (reused, not rebuilt)
- **shadow.py signal-rate monitor:** a 7-day rolling share of candidate hours, compared with the band from the model's training. It produces `drift_text` and the registry `flags.drift`. This is the "the model fires too often or too rarely" alarm, and it stays as it is.
- **Live risk limits:** the rolling-100 average R below −0.10 forces MANUAL. That is the last line of defence and is unchanged. The drift detector is meant to warn well BEFORE it trips.
- **WF evidence:** every model package has `wf.json` with `summary.mean_R`, `se_R`, `trades_per_month` and `by_half`. That is the expected performance the detector compares against.
- **Shadow books:** every challenger already has a `state.json` with closed hypothetical trades (net_R). The champion book is the live model scored in shadow.

## 2. Performance decay (live and shadow)
Each book is treated separately: live, champion-shadow, and each challenger.

| Check | How | Fires when |
|---|---|---|
| D1 mean-R shortfall | over the last N closed trades (N = 30, then 60 and 100 as they exist): mean net R and its SE; z = (mean − wf.mean_R) / SE | z < −2.0 at N ≥ 30 (warn), z < −2.5 at N ≥ 60 (alert) |
| D2 CUSUM | one-sided CUSUM on (R_i − wf.mean_R + k), with k = 0.5 × wf.se_R × sqrt(n_wf) per trade, h = 5 trade-SDs; reset after an alert | S_t > h (alert); this catches a slow bleed sooner than D1 |
| D3 live vs shadow gap | live R minus the champion-shadow R on the SAME signals (paired by signal id), rolling 30 | mean gap < −0.15 R with \|t\| > 2: execution is worse than the model (slippage, fills, exits), not the model itself |
| D4 trade rate | trades per 30 days vs `wf.trades_per_month` | outside [0.4×, 2.5×] for 14 days (this complements the hourly signal-rate monitor) |
| D5 win-rate / payoff split | win % and average win / average loss vs the WF values | reported with D1/D2 only, so the alert says WHICH part moved |

- **Thresholds:** fixed in this note, NOT tuned on live data.
- **Expected false-alarm rate:** D1 at z < −2 over a rolling window gives roughly one false warn per ~40 independent windows. That is why a warn is only a quiet message, and an alert needs D1 at −2.5 or D2.
- **Not enough trades (N < 30):** the panel shows "not enough trades (n)" and makes no claim.

## 3. Feature drift
- **Reference distribution:** per feature, the decile edges and the share of rows per decile from the model's TRAINING data.
  - The trainer writes this at train time as `feature_ref.json`. It is a new member of the model package, so `spot_pack.FILES`, the allow-list and the job change. That is Lane B's part, and it is LOW for the trainer.
  - The bot only reads `feature_ref.json`, and only when it is present.
  - Until a package carries it, the bot uses a self-reference: the first 30 days of live feature rows after the model went live, frozen once.
- **Live sample:** the feature matrix X the bot already computes every hour for the scan universe (no extra data, no network). It is accumulated per day as decile counts against the reference edges: an O(features × 10) integer table, so no raw rows are stored.
- **Statistic:** PSI per feature over 7 days vs the reference. 0.1–0.25 = moderate, > 0.25 = large. Also the share of NaN or out-of-range values per feature (a broken feed shows up here first).
- **Alert:** at least 3 of the model's top-10 features (by gain, from the model file) have PSI > 0.25 for 3 days in a row, OR any feature has NaN > 5 % for a day. The top 5 PSI values are always on the dashboard.
- **Cost:** about 50 features × 10 deciles × 365 days of int counts is under 1 MB a year. The CPU cost is one `np.searchsorted` per hour per feature.

## 4. Where it runs, and safety
- **Module and flag:** a new module, `drift.py`, behind the `DRIFT_ENABLED` flag (default off).
- **Two inputs, both read-only:**
  - **Hourly feature counts:** at the end of the hourly cycle it gets a COPY of X (the same pattern as `_run_shadow_hour`) and updates the counts in a worker thread.
  - **Daily check (00:40 UTC):** it reads the closed live trades under `trades.LOCK` with a bounded wait (the same pattern as the reconciler and the status export), reads the shadow books from disk, and computes D1–D5 and PSI. It then sends ONE quiet summary, or a loud message when an alert fires, and stores `drift_state.json` in `DATA_DIR`.
- **No network**, no order module import (pinned by a structural test like the reconciler's), and no state write. Every failure is logged by class, and none can reach trading.
- **Commands:** `/drift` gives the current table on demand. The dashboard Drift panel reads the same result through `status_export` (new allow-listed keys: book, n, z, cusum, verdict, top PSI).
- **Tier:** HIGH-adjacent, because it runs in the bot process and reads the candle and feature input. It needs the flag off, unchanged G2 fingerprints (the feature path is only copied), a safety review, one full matrix, and the no-lookahead reviewer for the reference and PSI code.

## 5. Build order (after the dashboard v1)
1. Lane B: `feature_ref.json` in the trainer package (and the pack allow-list), plus the trainer test.
2. Lane A: `drift.py` with D1, D2 and D4 on live and shadow, the `/drift` command and the dashboard keys. D3 needs the paired signal ids, which shadow already has. Then PSI with the self-reference, then the package reference.
3. Turn-on: the same pattern as `FLAG_TURN_ON_PLAN.md`. One flag, watch a week of quiet summaries, then rely on it.

## 6. Decided by Ahmed (2026-12-07)
- **Loudness:** warnings (the D1 warn, moderate PSI) are QUIET. A confirmed decay (a D1 alert at N >= 60, a D2 CUSUM alert, D3) and a feature alert are LOUD.
- **No automatic action.** The rolling-100 guard stays the ONLY automatic pause. A drift alert RECOMMENDS ("look at X; consider /rollback or MANUAL"), and Ahmed decides.
- **Next step:** build now on `rm/A37-drift`, with `DRIFT_ENABLED` off.
