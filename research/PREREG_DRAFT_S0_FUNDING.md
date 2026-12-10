# PREREG DRAFT - S0 + per-coin funding (I-013, Q-022)

**STATUS: DRAFT 2026-12-10. NOT frozen, nothing built, nothing run. Ahmed decides.**

## Question
Does knowing each coin's own funding rate make S0 better? One trial.

## Columns (4, all coin-specific; none is market-wide)
| column | definition, using only settlements with time <= close of the hour |
|---|---|
| fund_last | last settled rate, converted to an 8 h equivalent by the settlement interval |
| fund_sum24 | sum of the rates settled in the last 24 h |
| fund_z30 | (fund_last - mean) / std of the coin's own settlements of the last 30 days (needs >= 30 settlements) |
| xs_rank_fund | percentile rank of fund_last among the coins scored that hour |
No perpetual or no history = NaN (LightGBM handles it); the NaN share is printed per half-year.

## Data availability (checked 2026-12-10)
* Public archive `data.binance.vision/data/futures/um/monthly/fundingRate/`: 1025 symbols; all 64 coins the bot currently scores and all 25 pairs that ended inside the PIT window have files (examples: BTC 2020-01 .. 2026-11, MATIC 2020-10 .. 2026-11, LOOM 2023-10 .. 2025-06, GRAM only 2026-07 on: renamed pair). Not checked: coverage per hour for all PIT members.
* Monthly files only: the current month needs the REST endpoint (live use, not this study).
* futarchive.py already has the downloader and checksum for these files; whether the trainer volume holds a complete cache is not checked.

## Frame (same as the G-PANEL prereg, nothing relaxed)
* Control = the S0 recipe refitted in the same window and seed. Same rows, folds, thresholds (train_q95), costs.
* Pinned: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS=1796169600000, 8 refit windows (3-day steps), seeds 7 / 11 / 13 in all windows, stress 0.03 R.
* Primary, base AND stress arm, paired difference arm - control in mean R per trade (window 0 / seed 7, full walk-forward span): (i) >= +0.02 R; (ii) lb95 > 0 (7-day block bootstrap, 2000 draws, seed 20261205); (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) positive in all but one half-year; (v) not negative on longs and on shorts; (vi) trades per month not down by > 30 %; (vii) beats the control in >= 6 of 8 windows; seeds 11 / 13 keep seed 7's sign.
* PASS needs base and stress; base only = FRAGILE; diff <= -0.02 R with t <= -2 = WORSE.
* R-0: three refits on shuffled targets must not beat the control by more than max(0.08, 3 SE) (guards the evaluation path only; leaks are guarded by truncation tests + the no-lookahead review before the freeze).
* Printed next to the verdict, not a criterion: the arm's and the control's own stressed lb95 of mean R; long / short mix; per half-year.

## Limits
* Overlaps group G-FUND of PREREG_DRAFT_S7_FUTURES_DATA (this is a smaller version without premium / basis). If this runs, S7 G-FUND counts it as an earlier trial.
* The label and the study R do not charge funding. Report only: mean funding paid or received per trade, arm and control.
* The idea was prompted by the December live shorts (AUTOPSY_SHORTS_20261210.md). Those trades are after the pinned END_MS, so the study does not use them.
* A pass is a screen: shadow challenger first; the live bot would need a funding input (HIGH tier, flag off).

## Questions for Ahmed
1. These 4 columns, or only fund_last + fund_z30?
2. One job with the ablation (Q-023), shared control (about 2 h instead of 2 x 75-95 min)? Each keeps its own verdict; with two trials read each lb95 with that in mind, or apply Holm over the two (stricter; proposed: Holm).
