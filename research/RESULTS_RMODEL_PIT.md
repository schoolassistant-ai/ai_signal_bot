# RESULTS - R-model (explicit 48 h market-direction model) on PIT - 2026-12-07

Pre-registered: research/PREREG_DRAFT_R_MODEL_REGIME.md v2 FROZEN 2026-12-06 (+ addendum 93b9319). Report-only Railway run, code a487100b (train 20261207, rm/B-rmodel db95332), started 2026-12-07 06:50:37 UTC, finished ~09:37 UTC. Pinned inputs: MONTHLY_PIT_UNIVERSE=true, MONTHLY_END_MS=1796169600000, 8 stability windows, STRESS 0.03 R. Input hash 293bc454b710af4d, 1,786,750 rows, 193 coins, 8 folds. Log excerpt: research/logs/rmodel_pit_20261207.txt.

## Verdict
| Test | Result |
|---|---|
| Stage F-R (skill gate, 2 trials) | **NOT PASSED** - AUC 0.5247 < 0.53, t +1.34 < 2; and q does not beat the best baseline (S0's own stance) |
| R1 filter (IMPROVEMENT) | NOT READ (gate not passed) |
| R2 size input (RISK REDUCTION / IMPROVEMENT) | NOT READ (gate not passed) |
`RMODEL VERDICTS: Stage F-R NOT PASSED | R1 NOT READ | R2 NOT READ`. Per the prereg this is the answer: an explicit market-direction model built from the 7 market-level columns S0 already has does not show skill at the 48 h horizon, and adds nothing over S0's own aggregated stance.

## Integrity (all OK)
 * R-0a: the control reproduces F0 (n 2278, mean R +0.1172).
 * R-0b: the R-model's folds are S0's (8 folds, same boundaries).
 * R-0c: 3 shuffled-train-label refits, out-of-sample AUC 0.5210 / 0.5021 / 0.5011, mean 0.5081, block SE 0.0155, tolerance +-0.08 -> OK (no leak signature).
 * R-0d: every chosen column is constant across the coins of an hour on all hours (worst share 0.0000).

## Stage F-R in numbers
 * Inputs: 7 market-level columns (hour, dow, btc_ret24, btc_ret168, btc_d_ema200, xs_breadth_ema200, xs_mkt_ret24); 28,084 hours with a 48 h target (median 58 tier coins), P(up) 0.503; 17,464 out-of-sample hours.
 * F-R1: AUC 0.5247 (7-day-block SE 0.0184, t +1.34); rank IC vs M48 +0.044; half-years with AUC > 0.5: 4/5 (2024H2 0.542, 2025H1 0.555, 2025H2 0.539, **2026H1 0.461**, 2026H2 0.539).
 * F-R2 baselines: train prior 0.5000; btc_d_ema200 (trend) 0.4700; **S0 stance (long - short signals) 0.5267 = best**; q - best = -0.0020, paired t -0.14.
 * AUC per refit window: 0.5247, 0.5216, 0.5229, 0.5244, 0.5254, 0.5236, 0.5190, 0.5115 (stable, all below the gate).
 * Multi-seed (window 0, report): seed 7 0.5247, seed 11 0.5254, seed 13 0.5220 - the seeds agree; the result is not seed noise.
 * Report-only: calibration by decile of q is flat (mean q 0.38 -> 0.47 up ... 0.72 -> 0.50 up; only the 9th decile 0.61 -> 0.56 stands out); corr(q, S0 stance) +0.555; BTC-48h AUC 0.5237; the share of out-of-sample hours above the train median ranges 0.27-0.57 by fold (fold 5 0.27: a regime shift between train and test).
 * Window-level descriptive (not read as a verdict): R1 mean R below N0 in 6 of 8 windows; R2 vs K0 maxDD mixed (better in 3, worse in 5).

## Reading
 * The market-timing edge measured in RESULTS_S1RM1_PIT (market part 156 % of F0's mean R) is real in S0's ENTRIES, but the hour-level direction it implies is weak: neither an explicit model (0.5247) nor S0's own stance (0.5267) reaches AUC 0.53 on the 48 h equal-weight direction. S0's edge looks like timing at the level of its trade selection (which coins, which side, which hours it fires) rather than a forecastable market direction that a separate filter or size input could add.
 * Consequences (Ahmed's standing decisions): R1 / R2 closed; **I-002 (direction-only) is PARKED after its report-only D0 check** (decided 2026-12-07: park if F-R fails). A new market-level feature group (funding / OI / premium, NOTE_FUTREC_SERIES) would be a NEW trial (R-model v3) with its own prereg, not a re-read of this one.

## Runtime (an issue, fixed for the next run)
The stage took 8,873 s (~2.5 h; each refit ~700 s) vs ~88 s per refit in the S1RM1 run. Likely cause: the R-model's own LightGBM fits ran with LightGBM's default thread count (every host core) in a CPU-limited container while every other fit uses 2 threads; not reproducible on the laptop (all parts profile at 1-3 s). Fixed in rm/B-exit-i001 (5cc7089: fits pinned to the job's threads; per-part timing printed on every window line). Peak RSS 3411 MB, no OOM.
