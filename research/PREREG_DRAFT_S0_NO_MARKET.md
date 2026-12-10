# PREREG DRAFT - S0 without the market-wide columns (ablation; I-014, Q-023)

**STATUS: DRAFT 2026-12-10. NOT frozen, nothing built, nothing run. Ahmed decides.**

## Question
Is S0 at least as good without the columns that have the same value for every coin in an hour? One trial.

## Removed (7 of 65; arm keeps 58)
btc_ret24, btc_ret168, btc_d_ema200, xs_breadth_ema200, xs_mkt_ret24, hour, dow.
In the live champion these 7 hold 58 % (long) and 56 % (short) of the total gain (dow alone about 11 %). rs24 and the xs_rank_* columns are coin-specific and stay.

## Why, and what it does not show
G-PANEL added 12 market-wide columns; they took 53 / 51 % of the gain and the paired difference was -0.116 R. That shows that ADDING them did not help. It does not show that removing the existing ones helps: they may carry the long / short switch. Gain share is not usefulness.

## Frame (same as the G-PANEL prereg, nothing relaxed)
* Control = the S0 recipe refitted in the same window and seed. Same rows, folds, thresholds (train_q95), costs.
* Pinned: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS=1796169600000, 8 refit windows (3-day steps), seeds 7 / 11 / 13 in all windows, stress 0.03 R.
* Primary, base AND stress arm, paired difference arm - control in mean R per trade (window 0 / seed 7, full walk-forward span): (i) >= +0.02 R; (ii) lb95 > 0 (7-day block bootstrap, 2000 draws, seed 20261205); (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) positive in all but one half-year; (v) not negative on longs and on shorts; (vi) trades per month not down by > 30 %; (vii) beats the control in >= 6 of 8 windows; seeds 11 / 13 keep seed 7's sign.
* PASS needs base and stress; base only = FRAGILE; diff <= -0.02 R with t <= -2 = WORSE.
* R-0: three refits on shuffled targets must not beat the control by more than max(0.08, 3 SE) (guards the evaluation path only; leaks are guarded by truncation tests + the no-lookahead review before the freeze).
* Printed next to the verdict, not a criterion: the arm's and the control's own stressed lb95 of mean R; long / short mix; per half-year.

## Reading (proposed)
Same improvement gate as above. A result that is not worse but not better does not change the champion. Report only: the arm without the 5 BTC / breadth columns only and without hour + dow only are NOT run (they would be extra trials).

## Cost
Same data, no extra columns; about 75-95 min alone.

## Questions for Ahmed
1. Remove all 7 (proposed), or only the 5 market columns and keep hour / dow?
2. Improvement gate (proposed), or a non-inferiority gate (a simpler model that is not worse)? The second needs its own margin fixed before the freeze.
