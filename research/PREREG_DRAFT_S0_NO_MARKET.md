# PREREG (FROZEN v1) - S0 without the market-wide columns (ablation; I-014, Q-023)

**STATUS: FROZEN 2026-12-10 (dated commit; Ahmed: remove all 7, one job with the funding study, shared control, Holm across the two). Nothing had been built or run at the freeze.**

## Question
Is S0 better without the columns that have the same value for every coin in an hour? One trial.

## Removed (7 of 65; the arm keeps 58)
btc_ret24, btc_ret168, btc_d_ema200, xs_breadth_ema200, xs_mkt_ret24, hour, dow. rs24 and the xs_rank_* columns are coin-specific and stay.
The arm is the same recipe fitted on the 58 columns (column subset of the control's matrix; with all columns the subset path must give the control's signals exactly, tested).

## Why, and what it does not show
G-PANEL ADDED 12 market-wide columns; they took 53 / 51 % of the gain and the paired difference was -0.116 R. That does not show that REMOVING the existing 7 (58 / 56 % of the champion's gain) helps: they may carry the long / short switch. Gain share is not usefulness.

## Shared frame (one job, flag MONTHLY_S0FEAT, default off, report only)
* Control = the S0 recipe refitted in the same window and seed; ONE control is shared by both studies. Same rows, folds, thresholds (train_q95), costs.
* Pinned: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS=1796169600000, 8 refit windows (3-day steps), seeds 7 / 11 / 13 in all windows, stress 0.03 R.
* Primary, base AND stress arm, paired difference arm - control in mean R per trade (window 0 / seed 7, full walk-forward span): (i) >= +0.02 R; (ii) lb95 > 0 (7-day block bootstrap, 2000 draws, seed 20261205) AND Holm across the two studies (below); (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) positive in all but one half-year; (v) not negative on longs and on shorts; (vi) trades per month not down by > 30 %; (vii) beats the control in >= 6 of 8 windows; seeds 11 / 13 keep seed 7's sign.
* Holm across the two (funding, ablation): each study's p = the share of the bootstrap differences <= 0, taken as the larger of its base and stress arm (one-sided). Holm step-down on the two p at family level 0.025 one-sided: the smaller needs p < 0.0125, the other then p < 0.025. A study that is not run or stops still counts as one of the two.
* PASS needs base and stress; base only = FRAGILE (not a pass); diff <= -0.02 R with t <= -2 (base) = WORSE (no Holm for WORSE); anything else = NO EVIDENCE. A pass is a screen: shadow challenger first, live only by Ahmed.
* Printed next to the verdict, not a criterion: the arm's and the control's own stressed lb95 of mean R; long / short mix; per half-year mean R.
* Any change after the freeze commit = a new version, never an edit.

## Reading
The IMPROVEMENT gate. A result that is neither better nor worse does not change the champion (no non-inferiority claim is made).
No shuffled-target refits for this arm (it adds no data; the evaluation path is the one the funding arm's R-0 checks). No partial ablations are run (they would be extra trials).
