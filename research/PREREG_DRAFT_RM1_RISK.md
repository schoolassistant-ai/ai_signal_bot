# PREREG DRAFT - RM1, ONE unified risk manager as a sizing overlay on the S0 walk-forward signals (Lab Step 4; no new model)

**STATUS: FROZEN v2 2026-12-06 (Ahmed: freeze S1 + RM1 on the current recipe; open points decided as proposed, see the FROZEN block at the end). Nothing has been run. Research only: RM1 changes the per-trade risk in a SIMULATION; any live use is a risk-setting change and therefore Ahmed's decision alone (CLAUDE.md), behind its own flag, default off.**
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

## FROZEN v2 2026-12-06 - ONE run with S1, on the recipe the P-series leaves (Ahmed 2026-12-06)
 * **Recipe (P7 = NO EVIDENCE):** the current single-seed S0 (seed 7), today's label, 65 features, absolute-margin ranking (P5 confirmed it). No bagging.
 * **Live-tradable baseline (Ahmed's check 3):** EVERY arm and EVERY control below is built on the futures-listed signals only (a signal on a coin with no futures contract at the signal hour is removed BEFORE the cap, exactly as P3's F0). The control N0 / K0 is therefore F0 (RESULTS_PSERIES_PIT: n 2278, +0.1172, lb95 +0.0214, stressed lb95 +0.0040). The unrestricted A0 is printed as a reference row only. Integrity: the control reproduces F0 (n 2278 +-1, mean R +0.1172 +-0.002) or the study stops.
 * **One run, one job flag `MONTHLY_S1RM1=true` (default off), one Holm per prereg, no shared alpha.** Variables: `MONTHLY_FORCE_RUN=true`, `MONTHLY_REPORT_ONLY=true`, `MONTHLY_END_MS=1796169600000`, `MONTHLY_PIT_UNIVERSE=true`, `MONTHLY_S1RM1=true`, `MONTHLY_STABILITY_WINDOWS=8`, `MONTHLY_STOP_SLIP_R=0.03`, `MAX_RSS_MB=5300`, with `MONTHLY_BATCH2=false`, `MONTHLY_S0L=false`, `MONTHLY_BATCH1_PIT=false`, `MONTHLY_PSERIES=false`, `MONTHLY_EQSTOP_STUDY=false`, `MONTHLY_ATTR_DUMP=false` set EXPLICITLY (lesson 2026-12-05).
 * **Report-only diagnostics in the same job (no verdict):** the no-futures signals breakdown (pre-first-contract / post-last-contract / never; side; stop-gap share; per-coin top 10) and the edge decomposition (market return over the hold vs coin-specific excess, beta 1 and rolling beta, in R units).
 * **Stability reporting rule (replaces the P7 absolute +0.05):** where a stability comparison is printed, the rule is the relative one: (1 - rho) reduced by >= 30 %, with the average pairwise Jaccard of the taken sets as the main measure.

### RM1 open points, decided (the drafts' proposals, Ahmed's instruction to freeze)
 1. Multiplier range [0.714, 1.429] (research only; any live range is Ahmed's). 2. ONE regime variable: BTC 30-day realised volatility. 3. Ablations report-only; the family is RM1's two tests. 4. 300 earlier out-of-sample trades before a fold uses fitted parameters; below that, flat sizing.
 * Because the control is F0, the 300-trade rule counts F0 trades (~96 / month).

## v2.1 ADDENDUM 2026-12-06 (before the run; Ahmed's answers: build now, include the 618 breakdown and the decomposition, >= 3 seeds rule)
 * **Multi-seed rule (Ahmed 2026-12-06):** every future prereg runs its main comparison over >= 3 seeds as well as 8 windows, or states why not. Here: the 8 windows are seed 7 (the recipe's seed) = the verdict; seeds 11 and 13 are refit on window 0 and the same stages are printed (REPORT ONLY, not gated; a verdict that depends on the seed is read as fragile). Reason for not gating: 3 seeds x 8 windows = 24 refits (~75 s each) on top of the arms; the seed noise (+0.111 vs +0.148 mean R from the seed alone) is shown instead.
 * **Report-only blocks in the same job:** the per-signal breakdown of the signals without a futures contract (never / before the first / after the last contract bar / inside the span; side; R; share with R <= -0.95 and R < -1.2; top coins; A0 taken trades without a contract) and the edge decomposition (the R-equivalent of the equal-weight universe's return over each taken trade's hold, beta 1 and the coin's rolling 30-day beta, long / short, correlation with R). Descriptive; they feed no arm and no verdict.
 * **Implementation choices that the text above leaves open (fixed here before any number exists):**
   - S1 stage F: a pair needs a long leg with s >= g and a short leg with s <= -g (sign-aware); the per-hour value is the mean NET R of its two legs; F2 passes for K if mean > 0, day-block t >= 2 and positive in >= 4 of 5 half-years. The R0-style 24 h excess-return IC (F1 second half) is not computed in this version (report only, no effect on the gate).
   - N2 / N3 pairs are ranked by s_long - s_short (strongest first); N3 = the top-2 and bottom-2 pairs as two atomic pairs. N1 is the live portfolio rule plus the net cap |longs - shorts| <= 1.
   - Verdict p-values: IMPROVEMENT = the paired block bootstrap p of the mean-R difference; RISK REDUCTION = the share of the 2000 paired block-bootstrap draws in which the maxDD (realised equity) is NOT shallower; Holm over the 6 p-values (S1) and over 2 (RM1), each separately for the base and the stressed row. The "5 % quantile >= 0" of the maxDD difference is the 5 % quantile of that bootstrap.
   - Criterion 8 in drawdown form uses the REALISED-equity maxDD of each window (the MTM curve is used for the main run's printed numbers and the 2-point test); in return form the compounded return of each window.
   - RM1: the drawdown state d uses the MTM equity at the signal hour (realised equity x (1 + risk x sum of the open trades' marks)); the fit for fold f uses only the trades that CLOSED before the fold starts (no trade whose outcome is unknown at the fold start); calibration c is computed on those trades from the static components (a, b, c) so that their mean clipped multiplier is 1, and d and the 1.75 % room are applied on top (so the REALISED mean risk, printed, can differ from 0.35 % - the control K0 is flat at that realised mean); the weights are derived on the unstressed book and applied to the stressed book (same taken set, asserted).
   - Equity-stop frequency per arm: the run's taken trades from each weekly start on (not re-selected per start), 6 months forward, MTM < 85 % of the start; an approximation, the same for every arm.
   - DIVERSIFIER: N0 + the arm each at half risk, realised-equity Calmar, vs N0 alone, in the main run and per window.
