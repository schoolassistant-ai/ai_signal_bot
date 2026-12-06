# PREREG DRAFT - R-model: an explicit market-direction (regime) model, used as a filter / size input on the S0 signals (Lab Step 3 candidate; one new small model)

**STATUS: DRAFT v1 2026-12-06, on paper, for Ahmed's review. NOT FROZEN. Nothing has been run. Research only; any live use is HIGH (entry / sizing) and Ahmed's decision, behind a flag that defaults off.**
Why now (RESULTS_PSERIES_PIT section 4, Ahmed 2026-12-06): S0's edge is mostly a market-timing call (margin ranking beats random by +0.011 R, IC 0.028; ~65 % of the L-model gain is market-level / calendar features; shorts +0.169 R vs longs +0.041; the taken-coin sets overlap only 17-27 % across refits at similar R). Selection / ranking work is deprioritised; the next lever is to model the market direction explicitly instead of letting 193 coin-level models each re-learn it.

## 1. What the R-model predicts
 * Target `M48(t)` = the equal-weight forward return over the next 48 h of the PIT tier universe (eligible coins at hour t, vol24 >= 5 M$, same eligibility as S0), computed from the same bars as the S0 labels, excluding the hours of the signal itself (forward from the close of hour t). Classes: up = M48 > 0, down = M48 <= 0 (binary), plus the continuous M48 for the rank IC.
 * Why equal-weight universe and not BTC alone: S0 trades the alt universe; BTC alone is the wrong object when alts diverge. BTC-48h is a report-only second target.
 * One row per HOUR (not per coin): ~17 500 rows, strongly overlapping (48 h) -> the effective sample is ~360 independent windows. This is stated up front: power is low, so the skill gate (Stage F-R) is strict and a "no evidence" is the likely honest result.

## 2. Features and model (small, no look-ahead)
 * Only market-level features that S0 already builds at hour t: btc_d_ema200, btc_ret24 / 168, xs_breadth_ema200, xs_mkt_ret24, BTC realised vol, h4 / h12 trend state, hour, dow (the ~12 market-level columns of the 65). No coin-level column. No new data.
 * Model: the same LightGBM family, small (num_leaves 7, min_data_in_leaf 200, 150 rounds, seed 7), binary objective; the S0 quarterly walk-forward folds, train >= 365 days, purge >= 48 h between train end and test start; probabilities `q(t)` out of sample only. Thresholds are fixed from the TRAIN predictions of the fold (q05 / q95 style as S0), never from test.
 * Integrity R-0: the walk-forward reproduces the S0 fold boundaries; the target uses only bars after t; a shuffled-target control gives AUC 0.5 +- 0.02 (a leak check on the code path).

## 3. Stage F-R - skill gate (read the trading arms only if it passes)
Out-of-sample hours of the PIT window, day-block (7-day blocks) statistics:
 * F-R1 AUC of q vs sign(M48) and the rank IC of q vs M48; **pass needs AUC >= 0.53 with day-block t >= 2 AND the same direction in >= 4 of 5 half-years.**
 * F-R2 it must add to the cheap baselines (each reported, the gate is the best of them): (i) always-short / the train-fold prior, (ii) the sign of btc_d_ema200 (trend rule), (iii) S0's own implied stance: the share of S0 long minus short signals in the hour. **Pass needs AUC(q) above the best baseline by >= 0.01 with paired block t >= 1.65** (one-sided; this is the "explicit model adds something" test).
 * Fail = STOP (NEEDS DECISION), the trading arms are printed as "not read". F-R counts 2 trials in the ledger.

## 4. Stage T - using q on the S0 signals (control = F0, the futures-listed S0 book, as in the S1 / RM1 freeze)
All arms: CURRENT plan, cap 5, one per coin, c2 off, the live ranking rule, decision risk 0.35 %; same signals as the control, only the use of q differs.
 * **R1 filter**: take a LONG signal only if q >= its fold's train median of q on long-signal hours, a SHORT only if q <= its fold's train median on short-signal hours (the direction of the signal must not contradict the model); signals that fail are removed before the cap.
 * **R2 size input** (needs the RM1 machinery, equal realised mean risk, RM1's invariants and 0.714-1.429 range): multiplier `1 + a * (agreement)` where agreement = +1 for a trade whose side matches q's extreme tercile, -1 if it opposes it, 0 otherwise; a in {0, 0.15, 0.3} chosen on earlier folds exactly as RM1 (300 earlier trades or a = 0). Control = flat sizing at R2's realised mean risk.
 * Family: Holm over {R1 IMPROVEMENT, R2 RISK REDUCTION, R2 IMPROVEMENT}.

## 5. Verdicts (same families as the P-series / S1 / RM1)
 * **IMPROVEMENT** = P-series 0.5 (i)-(viii) incl. criterion 8 (the arm's mean R beats the control in >= 6 of the 8 paired refit windows; the R-model is refit per window on that window's own earlier folds), stressed lb95 and the 13.0a refit-noise rule.
 * **RISK REDUCTION** = RM1's rule (MTM maxDD better by >= 2 points, bootstrap median and 5 % quantile >= 0; return not lower by > 10 % of itself; Calmar higher; >= 4 of 5 half-years; maxDD better in >= 6 of 8 windows).
 * Reported: how often R1 removes a signal (and the R of the removed ones, long vs short), the share of hours q is in its extremes, the stability of q across the 8 windows (relative rule: (1 - rho) reduced by >= 30 %; Jaccard of the taken sets as the main measure), q's calibration by decile, the correlation of q with the S0 L / S margins.
 * Every row base and STRESS (0.03 R), lb95 unstressed and stressed, paired 7-day-block bootstrap (2000, seed 20261205).

## 6. What a pass means
A SCREEN on looked-at data, shadow tournament first (150 trades AND 20 signal days after the freeze). A filter on entries is HIGH tier (flag default off, G2 unchanged at defaults, safety review). Sizing use is a risk-setting change: Ahmed's decision alone. The R-model never changes the SL rule or the floors.

## 7. Cost and order
Trainer (LOW), no new data: ~17 500 small rows, 8 windows x 1 model ~ minutes; the trading arms reuse the S0 walk-forward and the RM1 sizing code. Runs AFTER the S1 + RM1 run, in its own report-only job (`MONTHLY_RMODEL=true`, default off, the default-on blocks explicitly false). Build can start while that run is in flight (separate branch).

## 8. Open points (for Ahmed)
 1. Target: equal-weight universe M48 (proposal) vs BTC 48 h. 2. Horizon 48 h (proposal; matches the S0 hold cap) vs also 24 h / 96 h (3x the trials). 3. Skill gate: AUC >= 0.53 AND beats the best baseline by 0.01 (proposal); it will be hard to pass with ~360 independent windows - accept a likely STOP, or relax to t >= 1.65 on AUC? 4. R1 threshold = the train median (proposal) vs a stricter tercile (fewer trades, higher bar). 5. R2 needs the RM1 code; if RM1 is not built first, drop R2 from this prereg.

## Ahmed's answers 2026-12-06 (the open points of section 8)
 1. Target = the 48 h equal-weight universe direction (it matches what the bot trades); the BTC 48 h direction is PRINTED ALONGSIDE as a reference (report only, no gate). 2. Horizon 48 h only. 3. The strict skill gate stays (AUC >= 0.53, t >= 2, 4 of 5 half-years, beats the best baseline by 0.01): if it stops the study, that is the answer. 4. R1 threshold = the train median (proposal kept). 5. R2 stays; it is run after RM1's code exists (the RM1 sizing code of s1rm1_research.py is reused).
 * **Multi-seed rule (Ahmed 2026-12-06):** the main comparisons (F-R skill and R1 / R2 vs the control) are also read at >= 3 seeds (7, 11, 13; seed 7 x 8 windows = the verdict, seeds 11 and 13 on window 0 report-only, as in S1 / RM1) - the small R-model is cheap enough to refit per seed.
 * Status: still a DRAFT (the prereg text is frozen only after the S1 + RM1 result, as decided).
