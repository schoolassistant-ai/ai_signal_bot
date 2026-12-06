# PREREG DRAFT - S1 market-neutral book from the EXISTING S0 models (Lab Step 2; no new model)

**STATUS: FROZEN v2 2026-12-06 (Ahmed: freeze S1 + RM1 on the current recipe; open points of section 8 decided as proposed, see the FROZEN block at the end). Nothing has been run; no number below is a result except the references quoted from RESULTS files.**
Frame: DESIGN_STRATEGY_LAB 13.3 Step 2 and section 1 (S1 = rank coins per hour by the model's cross-sectional score, long top K / short bottom K, balanced exposure). Ahmed 2026-12-05: S1 does NOT need a new model.

## 1. What is already known (and why this is not T1.7r again)
 * T1.7r R0 (RESULTS_R0, 2026-11-19, a NEW relative-label model on fut1): hourly rank IC real but small (+0.059, t 13.9), NET decile spread -2.9 bp (t -0.2), positive in 2 of 5 half-years -> STOP; T1.7r parked; its top-1 / top-2 numbers were noted as not testable on that data.
 * S0's edge is largely a market-timing call: the top 4 gain features (btc_d_ema200, btc_ret168, xs_breadth_ema200, dow) carry ~53 % of the gain (S0L run); 86 % of the walk-forward signals fall in hours with > 25 % of the coins on one side (fut1 concentration dump, T1.7r section 1; on PIT spot 2322 of 17 472 hours are such burst hours, batch-1 B3); S0's PIT book is short-heavy (short +0.169 R, n 1249 vs long +0.041, n 1041; S0L run, A0).
 * So a balanced book built from S0 must give up part of the timing edge; the question is whether what is left (the within-hour ranking of S0's two models) plus the lower market exposure beats S0 on risk, or adds to it as a second book. This study answers that with S0's own scores, without training anything.

## 2. Data and models (no new model)
 * The PIT baseline (PREREG_GATE0_PIT), pinned window `MONTHLY_END_MS=1796169600000`, the S0 walk-forward (today's label, seed 7, train_q95, quarterly folds, 365 d min train, purge >= 48 h). Integrity S1-0: S0 reproduces the Gate-0 PIT arm (n 2290 +-1, +0.1111 +-0.002) or the study stops.
 * New output needed from the existing walk-forward (code, LOW): the L and S predictions of EVERY eligible test row (tier vol24 >= 5M$), not only the rows above the thresholds, plus each fold's TRAIN-prediction quantiles. Nothing is refit for S1.
 * Per row the cross-sectional score `s = (p_L - thr_L) - (p_S - thr_S)` (the long margin minus the short margin, both from S0's own models and thresholds; high s = long candidate, low s = short candidate). Its gate `g` = the q95 of |s| over the fold's TRAIN rows (never test data).

## 3. Stage F - feasibility gate (computed first; the trading arms are only READ if it passes)
On the PIT test rows, hours with >= 10 eligible coins, one cohort per hour:
 * F1 within-hour rank IC of s against the realised CURRENT-plan R of a long minus that of a short on the same coin (report) and against the 24 h excess return (r - m) as in R0 (report).
 * F2 (the gate) the NET top-K minus bottom-K spread of the CURRENT-plan R per hour (long the top K by s, short the bottom K, each leg traded with CURRENT, SL 2 ATR, 48 h, label cost per leg), K = 1 and 2, only hours where both legs pass |s| >= g.
 * **F passes if, for K = 1 or K = 2: mean NET spread > 0 with day-block t >= 2 AND > 0 in >= 4 of 5 half-years.** Otherwise S1 = STOP (NEEDS DECISION), the trading arms are printed as "not read", and nothing goes further. Both K are tested: F counts 2 trials in the ledger.

## 4. Stage T - trading arms (independent legs, the live bot architecture: each leg its own SL on the exchange)
All arms: CURRENT plan, cap 5, one position per coin, c2 off, the live ranking rule, decision risk 0.35 %.
 * **N0** = S0 (control).
 * **N1** = S0 + a net-exposure cap: a new position is taken only if afterwards |open longs - open shorts| <= 1 (same signals, same thresholds; the signal that would break the cap is skipped and the next eligible one of the hour is considered).
 * **N2 (K = 1)** = the hourly cross-sectional pair: long the top coin by s and short the bottom coin by s, both with |s| >= g, opened together; a pair is taken only if BOTH legs fit the cap and the one-per-coin rule, otherwise neither.
 * **N3 (K = 2)** = as N2 with 2 coins per side (4 legs per hour at most, cap 5 still binding).
 * Pair accounting (one R per pair, mode B) is NOT simulated as a trading rule (it needs a bot change); the per-pair R sum is reported for N2 / N3.

## 5. Verdicts (frozen B-series families + Ahmed's 2026-12-05 rules)
For each of N1, N2, N3 vs N0, own-portfolio:
 * **IMPROVEMENT** = P-series 0.5 (i)-(viii), incl. criterion 8: the arm's mean R beats N0's in >= 6 of the 8 paired refit windows (window k = fold boundaries shifted by 3 k days; S0 is refit per window, the arms re-select from that window's predictions).
 * **RISK REDUCTION** = MTM maxDD at 0.35 % better by >= 2 points (paired 7-day-block bootstrap median AND its 5 % quantile >= 0), mean R not worse by more than 0.01 R, Calmar higher, compounded return >= 0 in >= 4 of 5 half-years, AND criterion 8 in its drawdown form (MTM maxDD better in >= 6 of 8 windows).
 * **DIVERSIFIER** (report-level verdict, not a promotion): the combined book N0 + arm, each at half of the 0.35 % risk, has a higher Calmar than N0 alone at 0.35 % in the main run AND in >= 6 of 8 windows.
 * Holm over the 3 arms x {IMPROVEMENT, RISK REDUCTION} = 6 p-values (alpha 0.05); DIVERSIFIER is reported, outside Holm.
 * Every row printed base and STRESS (0.03 R per stop-loss exit; a verdict that changes under it is "fragile"), with lb95 unstressed and stressed next to every mean, and the 13.0a refit spread.
 * Reported for every arm: daily-return beta and correlation to BTC, correlation to N0's daily return, share of hours with >= 3 open positions on one side (today 88 % on fut1), equity-stop frequency from weekly starts (the eq-stop study tool).

## 6. What a pass means
A SCREEN (the PIT window has been looked at). A pass of N1 (a filter on S0) or of N2 / N3 (a second book) goes to the shadow tournament first (Lab section 3: S0 + S1 first, max 3 at a time), judged on data after the freeze (150 trades AND 20 signal days). Live = Ahmed's decision; entry selection is HIGH (flag default off, G2 unchanged at defaults). Risk settings, the SL rule and the floors are untouched by any arm.

## 7. Cost and order
Code (trainer, LOW): the all-row predictions of the existing walk-forward and the per-hour pair selection; the paired windows reuse the 8 control refits of the P-series run if S1 is run in the same job (proposal: NOT the same job - S1 is a separate prereg and family; it can share the control windows only if Ahmed wants one run, see open item 4). No new data.

## 8. Open points (for Ahmed)
 1. The score s = long margin minus short margin (proposal) vs ranking long candidates by p_L and short candidates by p_S separately (two rankings, not one cross-section).
 2. Feasibility gate F before the trading arms (proposal, as R0) or read the trading arms directly.
 3. K = 1 and 2 (as T1.7r) or K = 1 only (fewer trials).
 4. Run: alone after the P-series (proposal: the P-series' P7 result decides whether S1 is run on the single-seed or the bagged S0), or in the P-series run as a separate family.
 5. Shorts: S1 needs both sides every hour; the live spot setup executes shorts on futures (existing path); no new execution piece for N1-N3 (independent legs), only for pair accounting later.

## FROZEN v2 2026-12-06 - ONE run with RM1, on the recipe the P-series leaves (Ahmed 2026-12-06)
 * **Recipe (P7 = NO EVIDENCE):** the current single-seed S0 (seed 7), today's label, 65 features, absolute-margin ranking (P5 confirmed it). No bagging.
 * **Live-tradable baseline (Ahmed's check 3):** EVERY arm and EVERY control below is built on the futures-listed signals only (a signal on a coin with no futures contract at the signal hour is removed BEFORE the cap, exactly as P3's F0). The control N0 / K0 is therefore F0 (RESULTS_PSERIES_PIT: n 2278, +0.1172, lb95 +0.0214, stressed lb95 +0.0040). The unrestricted A0 is printed as a reference row only. Integrity: the control reproduces F0 (n 2278 +-1, mean R +0.1172 +-0.002) or the study stops.
 * **One run, one job flag `MONTHLY_S1RM1=true` (default off), one Holm per prereg, no shared alpha.** Variables: `MONTHLY_FORCE_RUN=true`, `MONTHLY_REPORT_ONLY=true`, `MONTHLY_END_MS=1796169600000`, `MONTHLY_PIT_UNIVERSE=true`, `MONTHLY_S1RM1=true`, `MONTHLY_STABILITY_WINDOWS=8`, `MONTHLY_STOP_SLIP_R=0.03`, `MAX_RSS_MB=5300`, with `MONTHLY_BATCH2=false`, `MONTHLY_S0L=false`, `MONTHLY_BATCH1_PIT=false`, `MONTHLY_PSERIES=false`, `MONTHLY_EQSTOP_STUDY=false`, `MONTHLY_ATTR_DUMP=false` set EXPLICITLY (lesson 2026-12-05).
 * **Report-only diagnostics in the same job (no verdict):** the no-futures signals breakdown (pre-first-contract / post-last-contract / never; side; stop-gap share; per-coin top 10) and the edge decomposition (market return over the hold vs coin-specific excess, beta 1 and rolling beta, in R units).
 * **Stability reporting rule (replaces the P7 absolute +0.05):** where a stability comparison is printed, the rule is the relative one: (1 - rho) reduced by >= 30 %, with the average pairwise Jaccard of the taken sets as the main measure.

### S1 open points, decided (the drafts' proposals, Ahmed's instruction to freeze)
 1. Score `s = long margin - short margin` (ONE cross-section). 2. Feasibility gate F first; the trading arms are only read if F passes (F counts 2 trials). 3. K = 1 and K = 2. 4. S1 runs in the SAME job as RM1 (this block); it may reuse the 8 control refits of the job, and does so. 5. Independent legs only; no pair accounting as a trading rule.
 * The 618-signal question changes nothing in the arms except the control (F0) and the mask above.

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
