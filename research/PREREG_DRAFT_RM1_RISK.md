# PREREG DRAFT - RM1, ONE unified risk manager as a sizing overlay on the S0 walk-forward signals (Lab Step 4; no new model)

**STATUS: DRAFT v1 2026-12-05, on paper, for Ahmed's review. NOT FROZEN. Nothing has been run. Research only: RM1 changes the per-trade risk in a SIMULATION; any live use is a risk-setting change and therefore Ahmed's decision alone (CLAUDE.md), behind its own flag, default off.**
Frame: DESIGN_STRATEGY_LAB 13.3 Step 4 (replaces the separate S2 regime and S8 sizing families). Ahmed 2026-12-05: RM1 does not need a new model.

## 1. Question
At the SAME average risk per trade as today (0.35 %), does sizing each trade by a small, monotone function of what is known at the signal time lower the drawdown (and the equity-stop risk) without lowering the return? Primary expected verdict: RISK REDUCTION; IMPROVEMENT secondary.
Evidence it targets: the CURRENT book at 0.35 % has an MTM maxDD of -17.7 % (unstressed) / -19.7 % (stressed), and the 15 % stop fires from 1 / 5 of 78 six-month starts (RESULTS_S0L_BATCH1_PIT section 3); 3 or more open positions pointed one way in 8 720 of 9 907 hours (88 %, fut1 concentration dump, T1.7r section 1); B3 showed that capping concentration by ENTRY rules does not beat c2, so RM1 sizes instead of skipping.

## 2. The function (fixed form, <= 6 parameters)
risk(trade) = 0.35 % x m x c_fold, with m = clip(m_a x m_b x m_c x m_d, 0.714, 1.429) (so per-trade risk in [0.25 %, 0.5 %]) and c_fold the calibration of 4.
 * **(a) confidence**, param alpha: the signal's absolute margin (live ranking score) against the terciles of the margins of the TAKEN trades of the earlier out-of-sample folds: top tercile 1 + alpha, middle 1, bottom 1 - alpha.
 * **(b) book correlation / concentration**, param beta: rho = sum over the OPEN positions of their 30-day hourly-return correlation with the candidate, signed (+ same side, - opposite side: an opposite-side position hedges); m_b = 1 / (1 + beta x max(0, rho)).
 * **(c) regime**, param gamma: BTC 30-day realised volatility against the terciles of the earlier folds: high tercile 1 - gamma, middle 1, low 1 + gamma. One variable, fixed here (not chosen among several after looking; see open item 2).
 * **(d) drawdown state**, param delta: dd = the book's MTM drawdown from its equity peak at the signal time; m_d = 1 - delta x min(dd / 10 %, 1). Non-increasing in dd, so after a loss the next multiplier is never larger (no martingale); it recovers only as equity recovers toward the peak.
 * Parameters alpha, beta, gamma, delta each from the grid {0, 0.15, 0.3}: 81 combinations, all written in the ledger as trials.

## 3. Fit without look-ahead
For test fold f, the parameters are chosen on the OUT-OF-SAMPLE walk-forward trades of folds 1 .. f-1 (never on in-sample train predictions, never on fold f): the combination with the best Calmar at the calibrated average risk. Folds without at least 300 earlier out-of-sample trades use all parameters 0 (flat 0.35 %). Terciles and the correlation window use data before the signal hour only. The no-lookahead reviewer checks this on the code before the run.

## 4. Hard invariants (asserted by the evaluation code; a violation fails the run)
 * Total open risk (sum of the risk of the open positions) <= 5 x 0.35 % = 1.75 % at every hour: a trade that would exceed it is sized down to the remaining room (never skipped for that reason alone).
 * Per-trade risk within [0.25 %, 0.5 %].
 * No martingale: for every trade, m_d is <= its value at the previous trade whenever the drawdown is deeper.
 * Same taken set as the control: RM1 only sizes; the signals, cap, one-per-coin, SL rule, exit plan and the fixed floors (SL 2 ATR, daily 3R, equity 15 %, rolling guard) are untouched; the evaluation asserts identical entries and exits.
 * **Equal average risk (calibration c_fold):** c_fold scales fold f so that the mean multiplier over the earlier folds' trades is 1; the realised mean per-trade risk of each arm is printed, and the CONTROL of the verdict is flat sizing at that arm's REALISED mean risk (so a gain can never come from more average risk).

## 5. Arms and verdicts
 * **K0** = flat at the arm's realised mean risk (control; also flat 0.35 % printed). **RM1** = all four components (the primary test). Ablations (report only, not in the family): each of (a), (b), (c), (d) alone.
 * The comparison is per trade and exact (same trades, only the weights differ): paired day-block bootstrap of the daily equity changes (7-day blocks, 2000, seed 20261205).
 * **RISK REDUCTION (primary)**: MTM maxDD better by >= 2 points (bootstrap median, and its 5 % quantile >= 0); compounded return not lower by more than 10 % of itself; Calmar higher; return >= 0 in >= 4 of 5 half-years; criterion 8 in drawdown form: MTM maxDD better in >= 6 of the 8 paired refit windows (the S0 windows of 0.8 of the P-series, sized by RM1 refit on each window's own earlier folds).
 * **IMPROVEMENT (secondary)**: compounded return at equal realised mean risk higher by >= 10 % of the control's, MTM maxDD not worse by more than 1 point, >= 4 of 5 half-years, criterion 8 (return better in >= 6 of 8 windows).
 * Holm over RM1's two tests (alpha 0.05). Every row base and STRESS (0.03 R), lb95 (of the daily-change difference) unstressed and stressed, and the 13.0a refit spread.
 * Reported: the equity-stop frequency from the 78 weekly starts (the eq-stop study with per-trade weights) for K0 and RM1 at the same realised mean risk; worst equity vs start; the distribution of m; the parameters chosen per fold (stability of the fit); the share of trades sized down by the 1.75 % room.

## 6. What a pass means
A SCREEN on looked-at data. A pass makes RM1 an "S0 + overlay" entry in the shadow tournament (Lab 13.4), judged forward (150 trades AND 20 signal days). Going live would change the per-trade risk (sizing, HIGH) and is Ahmed's decision; it would ship behind a flag defaulting off, inside the existing limits (MAX_OPEN_LIVE, daily loss limit, equity stop unchanged). Lane A note for later: the daily 3R loss limit counts R, so with variable sizing its money meaning changes; to be designed by Lane A only after a pass.

## 7. Run and cost
Trainer, LOW, no new model and no new data beyond BTC bars already loaded. Runs on whichever S0 recipe the P-series leaves (single seed, or bagged if P7 passes); proposal: its own report-only run after the P-series (same pinned window and variables pattern, `MONTHLY_RM1=true` new, default off, default-on blocks set `=false` explicitly).

## 8. Open points (for Ahmed)
 1. The multiplier range [0.714, 1.429] (per-trade risk 0.25-0.5 %, Lab 13.3) - a research range only; any live range is yours.
 2. Regime variable (c): BTC 30-day realised vol (proposal) vs BTC trend (btc_d_ema200) vs breadth - ONE is fixed before the run; testing all three = 3 x the trials.
 3. Ablations report-only (proposal; family = RM1's two tests) vs each component in the Holm family (5 x 2 tests, less power).
 4. Minimum 300 earlier out-of-sample trades before a fold uses fitted parameters (proposal); with quarterly folds and ~96 trades/month this means flat sizing in the first ~1-2 test folds.
