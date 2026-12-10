# PREREG (FROZEN v1) - S0 + per-coin funding (I-013, Q-022)

**STATUS: FROZEN 2026-12-10 (dated commit; Ahmed: all 4 columns, one job with the ablation, shared control, Holm across the two). Nothing had been built or run at the freeze.**

## Question
Does knowing each coin's own funding rate make S0 better? One trial.

## Columns (4, coin-specific)
A row is (coin, hour h). T = the CLOSE time of hour h. Only settlements with calc_time <= T are used (a settlement stamped even 1 ms after T belongs to the next row).
The contract is the USDT perpetual of the same base asset (the existing futures_mapping: plain first, then 1000x etc.); at each row the first contract in that order that has a settlement in (T - 24 h, T] is used.
f8 = rate x 8 / funding_interval_hours of that settlement (the interval is read per settlement, so a coin whose interval changes is handled).
| column | definition |
|---|---|
| fund_last | f8 of the last settlement <= T |
| fund_sum24 | sum of the raw rates of the settlements in (T - 24 h, T] |
| fund_z30 | (fund_last - mean) / std (population) of the f8 values of the settlements in (T - 30 d, T]; NaN with fewer than 30 settlements or std = 0 |
| xs_rank_fund | percentile rank (average rank / count) of fund_last among the coins that are PIT members at h, have a spot candle at h and a fund_last; NaN when fund_last is NaN or fewer than 10 coins qualify |
No settlement in (T - 24 h, T] (no perpetual, delisted, gap) = all 4 NaN. The NaN share of each column is printed per half-year.

## Data
Public archive, monthly fundingRate files with their checksums, from 40 days before the data start. A checksum failure after one refetch STOPS the study. A missing month inside a coin's history stays missing (never interpolated) and is counted in the report.

## Shared frame (one job, flag MONTHLY_S0FEAT, default off, report only)
* Control = the S0 recipe refitted in the same window and seed; ONE control is shared by both studies. Same rows, folds, thresholds (train_q95), costs.
* Pinned: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS=1796169600000, 8 refit windows (3-day steps), seeds 7 / 11 / 13 in all windows, stress 0.03 R.
* Primary, base AND stress arm, paired difference arm - control in mean R per trade (window 0 / seed 7, full walk-forward span): (i) >= +0.02 R; (ii) lb95 > 0 (7-day block bootstrap, 2000 draws, seed 20261205) AND Holm across the two studies (below); (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) positive in all but one half-year; (v) not negative on longs and on shorts; (vi) trades per month not down by > 30 %; (vii) beats the control in >= 6 of 8 windows; seeds 11 / 13 keep seed 7's sign.
* Holm across the two (funding, ablation): each study's p = the share of the bootstrap differences <= 0, taken as the larger of its base and stress arm (one-sided). Holm step-down on the two p at family level 0.025 one-sided: the smaller needs p < 0.0125, the other then p < 0.025. A study that is not run or stops still counts as one of the two.
* PASS needs base and stress; base only = FRAGILE (not a pass); diff <= -0.02 R with t <= -2 (base) = WORSE (no Holm for WORSE); anything else = NO EVIDENCE. A pass is a screen: shadow challenger first, live only by Ahmed.
* Printed next to the verdict, not a criterion: the arm's and the control's own stressed lb95 of mean R; long / short mix; per half-year mean R.
* Any change after the freeze commit = a new version, never an edit.

## Guards
* R-0: three refits of the funding arm on shuffled targets (window 0 / seed 7, permutation seeds 20261210 + i) must not beat the control by more than max(0.08, 3 SE); a failure = STOP, no verdict. (This guards the evaluation path only.)
* Leak guards, before the run: truncation tests (every column up to the cut identical with and without later settlements and candles), a settlement stamped just after T, a coin whose interval changes; no-lookahead review.

## Report only
Mean funding paid or received per trade in R, arm and control: -side x (sum of raw rates settled after entry up to the exit) / (2 x ATR % at the signal); full size to the final exit assumed. The label and the study R do not charge funding.

## Limits
* Overlaps group G-FUND of PREREG_DRAFT_S7_FUTURES_DATA; that group counts this as an earlier trial.
* The idea was prompted by live shorts of December 2026, which lie after the pinned END_MS and are not in the study.
