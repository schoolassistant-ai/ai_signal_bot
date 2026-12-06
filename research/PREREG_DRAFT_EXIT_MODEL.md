# PREREG DRAFT - Exit model: an hourly review of the OPEN trades (model flip, BTC shock, stalled trade) - Lab Step 4 candidate

**STATUS: DRAFT v1.1 2026-12-06 (Ahmed's answers of 2026-12-06 incorporated, see the end). NOT FROZEN. Nothing has been run. Research only. Any live use is HIGH tier (closes) and Ahmed's decision, behind a flag that defaults off.**
**Hard rule for every arm: the stop-loss is never touched, never widened, never removed; an exit rule can only CLOSE a position EARLIER than the plan would (market close, reduceOnly), never hold it longer and never move the SL. The simulator enforces this (an arm can only replace the remaining plan by an immediate close).**

## 0. What is already known (so this is not a blind retry)
 * T2.0 (RESULTS_T2_0, old spot-era data): the ORACLE best-exit-hour uplift is +0.846 R/trade for CURRENT - an upper bound that uses the future; it says only that timing matters, not that it can be learned.
 * T2.1 (RESULTS_T2_1): every single hand-written exit rule was NO EVIDENCE and mostly NEGATIVE on CURRENT: a1 (opposite score over threshold) +0.001 R (fires on 1.9 %), a2 (own prediction < 0) -0.039 R (fires on 34 %, fired-diff -0.114), b1..b6 (BTC shock w 1 / 3 h, k 2 / 3 / 4 ATR) -0.001 .. -0.060 R, fired-diff negative in all. Reading: a stalled or contradicted trade very often still ends at the plan's TP; the extra taker side and the forgone recoveries cost more than the exits save. Only the exposure rule c2 passed (that is RM1 / S1 territory, not this study).
 * P-series (RESULTS_PSERIES_PIT): the edge is mostly market timing; the live book is short-heavy. A reviewer that reacts to the MARKET state of the trade (not the coin's own prediction) is the part not yet tested.
 So the prior for "a flip / shock / stall rule helps" is LOW. This prereg therefore (a) tests ONE learned reviewer trained to predict the value of continuing, against its own hand-rule baselines, (b) keeps the rules as pre-specified single trials, (c) applies a strict skill gate before any trading arm is read, and (d) accepts "no evidence" as the likely answer.

## 1. Control and data
 * Control = F0, the futures-listed S0 book on PIT (CURRENT plan, cap 5, one per coin, c2 off, the live ranking rule, decision risk 0.35 %): n ~2278, mean R ~+0.117, stressed lb95 ~+0.004 (the controls of the P-series / S1 / RM1). All arms keep the same ENTRIES; only the remaining life of the trade changes. Same end date 1796169600000, PIT universe, 8 paired refit windows (STAB_STEP_H 72 h) AND seeds 7 (verdict), 11, 13 (window 0, report only) - the standing multi-seed rule.
 * Every row base AND STRESS (0.03 R per stop-loss exit; an early exit pays the label cost plus ONE extra taker side 0.0004 as in T2.1, and is NOT counted as a stop exit); lb95 = mean - 1.96 day-block SE; paired 7-day-block bootstrap (2000, seed 20261205).

## 2. The hourly review - state at each hour m of an open trade (all known at the close of that hour)
Features (no look-ahead; every one is computed from bars <= the review hour):
 * trade state: hours open m, MTM in R (close vs entry, over the plan's ORIGINAL risk), max favourable excursion so far (R), distance to SL and to the next TP in R, whether TP1 has already been banked (the plan's remaining size).
 * model state: the S0 own-side prediction now (p_own, minus the fold threshold), the opposite-side prediction now (p_opp minus its threshold), the change in p_own since entry (the "flip" features; NaN = no row that hour = no decision).
 * market state: BTC move against the position over 1 h / 3 h / 12 h in BTC ATR14 units (the b-rules' quantity), the equal-weight universe return since entry (own side), the BTC and universe 24 h returns, the S0 market-level columns at that hour.
 * stall state: hours since the last new high (in the trade's favour), |MTM| over the last 12 h in R.

## 3. The learned reviewer X1 (the one new model)
 * Target per (trade, hour m): `V(m)` = the R the plan would still realise from here (final plan R minus the MTM already banked / marked at m, same R units, costs of the plan included) - i.e. the value of CONTINUING. Exit-now value is 0 by definition of the mark minus the exit cost `c_x` (one extra taker side 0.0004 / risk, per trade, in R). The reviewer fires (closes at the NEXT bar's open, as the simulator's exit rule) when the predicted `V(m)` < `-c_x - margin`.
 * Model: LightGBM regression, small (num_leaves 7, min_data_in_leaf 500, 150 rounds, learning rate 0.03, seed 7), trained per walk-forward fold ONLY on the (trade, hour) rows of trades that had CLOSED before the fold's train end (purge: the trade's whole life, all of its review rows, lies before the train end; trades of the CONTROL plan from the earlier folds' own walk-forward - never the test fold's). Training rows are weighted so each trade counts once (1 / its number of review hours).
 * margin = the fold's TRAIN-row quantile of the predicted V at which the fire rate on train is 10 % (fixed from train predictions, never from test). The fire rate on test is REPORTED.
 * Integrity E-0: (i) a never-firing reviewer reproduces the control book exactly (R, hold, ehold, path, every taken trade); (ii) an always-firing-at-the-first-review reviewer exits every trade after 1 bar at its mark minus costs; (iii) the target `V` of a trade is computed only from the trade's own plan outcome (a shuffled-target control gives out-of-sample rank IC 0 +- 0.02 and no better than coin flipping on the sign).
 
## 4. Stage F-E - the skill gate (trading arms are READ only if it passes)
Out-of-sample review rows, day-block (7-day blocks over the entry hour) statistics:
 * F-E1: the rank IC of predicted V vs realised V: IC >= 0.05 with day-block t >= 2 AND the same sign in >= 4 of 5 half-years.
 * F-E2: among the 10 % lowest predicted V (the would-fire set) the mean realised V is <= -0.05 R and below the mean realised V of the other 90 % by >= 0.05 R with paired block t >= 2 (the reviewer separates the trades that continue badly from the others; a reviewer that does not do this cannot save money after costs).
 * Fail = STOP (NEEDS DECISION); the trading arms are printed as "NOT READ". F-E counts 2 trials.

## 5. Arms (the trading comparison; each vs the control F0, paired, same entries)
 * **X1** the learned reviewer above.
 * **E1 model flip**: close when the opposite-side prediction is over its fold threshold AND the own-side prediction is below zero (the a1 AND a2 conjunction, which is stricter than a1 alone; a2 alone was the harmful one).
 * **E2 BTC shock**: close when BTC moves against the position by >= 3 ATR14 over 3 h (one pre-specified cell, b5; T2.1's best-powered cell with the least damage; no grid).
 * **E3 stalled**: close when the trade has been open >= 24 h, the MTM is within +-0.25 R and no new favourable high for 12 h (fixed numbers, not tuned).
 * Family: **X1 is the ONLY primary test** (Holm family of 1 = X1 IMPROVEMENT; the Stage F-E gate counts 2 trials). E1 / E2 / E3 are printed REPORT-ONLY (paired diffs, fire rates, fired-diffs; no verdict, no promotion path; T2.1 already rejected the hand rules). The RISK REDUCTION reading (RM1's rule) is reported for each arm but is not a promotion path for an exit.

## 6. Verdict
 * **IMPROVEMENT** = P-series section 0.5 (i)-(viii) incl. criterion 8 (the arm's mean R beats the control in >= 6 of the 8 paired windows, the reviewer refit per window on that window's earlier folds), stressed lb95 > 0 and not below the control's, the 13.0a refit-noise rule, mean diff >= +0.02 R/trade, not negative on longs or on shorts, the trade count unchanged (an exit never removes an entry), MTM maxDD not worse by > 1 point.
 * Reported: how often each arm fires (long / short), the R of the fired trades vs what the plan would have paid (the "fired-diff"), the share of fires that were later TPs ("regret"), the hours-open distribution, the stability of the fired set across the 8 windows (Jaccard; the relative rule (1 - rho) reduced by >= 30 %).
 * Edge reading: the diff is split into a market part (the equal-weight market return over the cut-off hours, own side) and a coin part, as in the P-series section 4, so an exit that is only "market timing again" is visible.

## 7. What a pass means / cost
A SCREEN on looked-at data; a shadow tournament first (150 trades AND 20 signal days after the freeze). Exits are HIGH tier (closes): flag default off, G2 unchanged at defaults, safety review of the reduceOnly / cancel-close-sweep path, and Ahmed's decision. The SL rule and the floors are never touched. Trainer (LOW) cost: the control's ~2300 trades x <= 48 review hours ~100 000 small rows per window x 8 windows + 2 seeds - minutes of fitting; the simulator re-runs the plan with a rule callback per arm (T2.1 did the same) - about the S1 / RM1 runtime or less. No new data.

## 8. Open points (for Ahmed)
 1. Is one learned reviewer (X1) plus three single hand rules the right shape, or should the study be the learned reviewer ONLY (fewer trials, higher power)? 2. The 10 % train fire rate for X1 is a proposal (a number I did not tune; 5 % / 20 % would be 2 more trials). 3. E2 / E3 numbers are single pre-specified cells (b5, 24 h / 0.25 R / 12 h); T2.1 showed the b-rules and a2 hurt, so E2 / E3 are expected to be NO EVIDENCE and are kept mainly as controls for X1. 4. Exits that CLOSE earlier reduce hold time and free the cap: the control cap-5 book then re-selects (the simulator keeps the same entries only; a freed slot is NOT refilled) - proposal: report both "same entries" (the verdict) and "slot refilled" (report only). 5. Order: runs after the S1 + RM1 and R-model reports; build can start while those are in flight.

## Ahmed's answers 2026-12-06 (the open points of section 8)
 1. X1 is the ONLY primary test; E1 / E2 / E3 report-only (section 5 amended). 2. 10 % train fire rate: OK (fixed, not tuned). 4. Freed slots: the verdict is 'same entries'; 'slot refilled' is report-only. 3 / 5: E2 / E3 numbers stay single pre-set cells (report only); the study runs after the S1 + RM1 and R-model reports. Still a DRAFT: frozen by a dated commit when its build is ready.
