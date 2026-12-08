# Drift detector: PSI rule calibration (task for Lane B)
2026-12-08. Ahmed decided: the feature-drift PSI finding stays a QUIET warning (`drift_features.PSI_LOUD = False`) until this calibration is done. Lane B runs it (research files only); Lane A codes the result.

## Why
The no-lookahead review of A39 showed that comparing 7 live days with a 3-year training reference flags ordinary market regimes. Slow per-coin features (d_ema200, ret168, ema200_slope, h12_*) share a market factor, so their PSI can pass 0.25 in any trending week. The market-wide features (btc_*, hour, dow) are already left out of the rule. We do not know how often the current rule fires on data that has NO real drift.

## The rule to calibrate (as coded in `drift_features.py`, A39)
- **Bins:** per feature, the 9 decile edges and 10 shares of `feature_ref.json`. `feature_ref.bin_of`: searchsorted side='right'; NaN/inf are not binned. Values are cast through float32 (the trainer's matrix).
- **Rows:** the TRAIN coins, every hourly row of the day. Live counts every hour; the fit rows use stride 3, so the replay must use ALL hourly rows, not the fit stride.
- **One-day PSI:** live bin shares vs reference shares, EPS = 1e-4 floor on both. A day counts only with ≥ 20 hours and ≥ 300 binned values.
- **Rule (as coded, `sustained_feats`):** the SAME ≥ 3 top-gain per-coin features (gain_top L ∪ S, market-wide excluded) each have one-day PSI > 0.25 on ALL of the last 3 complete days. The looser "any 3 per day" is reported as a descriptive line only.
- **Counting (agreed with Lane B 2026-12-08):** one firing = one EPISODE (a run of consecutive days on which the rule is true; firing days also reported); rate = episodes / years of replayed complete days. Out-of-sample: the share of non-bad calendar months (walk-forward mean R ≥ 0, F0 trades of the published recipe, the 64 TRAIN coins) with ≥ 1 firing day. Out-of-sample reference = each fold's own train rows + the gain_top of a model fitted on them (no test-period information). Runs as the trainer's report-only stage MONTHLY_DRIFT_CALIB (default off).
- **Shown, not alerted:** the 7-day PSI (7 complete days pooled).

## What to run
1. **In-sample replay (no real drift by construction).** Take the published model's fit window: the same coins and dates as `monthly_job.fit_window_idx`, but every hour. Build the reference exactly as the trainer does (`feature_ref.build` on the fit rows). Then walk the window day by day and compute each day's per-feature one-day PSI and the 7-day PSI with the bot's code (`drift_features.psi`; copy the day logic or call `_window_psi` on a synthetic state).
2. **Out-of-sample replay.** The same for the walk-forward test periods (`wf.json` folds) and the months after the fit window up to `MONTHLY_END_MS`. These are honest live-like periods where the model's results are known.
3. **Report for each:**
   - **Per feature:** the distribution of the one-day PSI (median, p90, p99, max).
   - **Rule firings:** how many times the rule fires per year, and which features drive it.
   - **Market-wide features:** which features are market-wide, detected as a cross-sectional std of 0 in an hour. Check whether `MARKET_PREFIXES` / `MARKET_NAMES` (btc_*, hour, dow) misses any.
   - **Results link:** where the out-of-sample periods had a bad result (walk-forward fold mean R below 0), whether the rule fired before or during it. This shows whether the rule has any value as an early warning.

## Pass criteria (pre-registered here; do not tune them after seeing the results)
- **In-sample:** the rule fires at most once per year of replay.
- **If it fires more often:** propose ONE replacement, chosen on the in-sample replay only and checked once on the out-of-sample periods. In order of preference:
  - (a) a per-feature threshold = that feature's in-sample p99 one-day PSI (floor 0.25);
  - (b) PSI_ALERT_FEATURES = 4 or PSI_ALERT_DAYS = 5;
  - (c) a rolling reference: the last 90 days before the window instead of the full fit window.
- **The replacement passes when** it fires at most once a year in-sample, AND out-of-sample it fires in ≤ 25 % of non-bad months.

## Deliverable
- `research/RESULTS_DRIFT_PSI_CALIBRATION.md`: the tables above, plus the verdict PASS (keep the rule) or REPLACE (with the one replacement and its numbers).
- **If REPLACE:** a JSON block with the new constants (PSI_LARGE or a per-feature map, PSI_ALERT_FEATURES, PSI_ALERT_DAYS, the market list). Lane A codes it behind the existing flag, then asks Ahmed whether to set `PSI_LOUD = True`.
- The NaN rule is not part of this task. It stays loud: live NaN share more than 5 points above the reference `nan_share`, on the TRAIN coins, dropped coins included.

## Rules for Lane B
- Research and trainer files only, as always. Never edit bot.py, drift.py or drift_features.py; import them read-only for the PSI function.
- No live data and no bot state. Use the monthly job's public data path.
- Report the branch ready to Lane A with the G1 result (LOW tier).
