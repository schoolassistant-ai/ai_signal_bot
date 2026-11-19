# T1.7r - market-relative model: DESIGN NOTE   (2026-11-19, Lane B, NO CODE, for Ahmed's review)

Scope: research on the trainer first (a new `JOB_MODE=rel`, pre-registered, B-series style); a shadow challenger only through T1.7's rules (max 3 variants, strict test); nothing touches the bot until a study passes.

## 1. Why (the evidence we have)
The current models predict the R of a long / short trade (SL 2 ATR, TP 1R-3R, 48 h). Their edge is largely a regime call: the signal-concentration dump (fut1 walk-forward, 17 472 hours) shows the same-side share of the eligible coins per hour at p90 24.6 %, p95 61.6 %, p99 100 %; hours with more than 25 % of the coins on one side are 9.9 % of the hours and hold 86.3 % of the signals; all 5 portfolio slots are full in 6 491 hours and in 5 776 of them (89 %) in ONE direction; 3 or more open positions point one way in 8 720 of 9 907 hours (88 %). B3 showed that capping that concentration after the fact does not beat c2, and on the live spot setup the drawdown at 1 % risk is 3x the 15 % equity stop. A model whose target is the coin's move RELATIVE to the market would pick strong and weak coins at the same time, so it should not need to bet on the market's direction.

## 2. Label
Excess return over horizon H, normalised by the coin's own volatility, measured the way a trade is: from the OPEN of bar t+1 (entry) to the close of bar t+H:
`y_i(t) = clip( [ (C_i(t+H)/O_i(t+1) - 1) - m(t) ] / atr%_i(t), -5, +5 )`, with `m(t)` = the equal-weight mean of the same return over the eligible coins of that hour (vol24 >= tier, the population the model ranks) - recomputed per hour, never from the future of the fold. Alternatives for the benchmark (BTC only; beta-adjusted `m_i = beta_i x BTC`, beta from the past 30 d) are ablations, not the primary. H = 24 h as the primary (the existing max hold is 48 h; a shorter horizon keeps the label inside one regime), purge >= max(48 h, H) as always. Variant considered: the cross-sectional RANK of y within the hour (removes outliers); kept as an ablation. The costs (0.0008 round trip) are NOT in the label: they are applied in the trading evaluation, because a relative move of well under 1 ATR is the same size as the cost and this is the first thing to check (section 7).

## 3. Features
Primary: exactly the live feature set of each line (spot xs1: 65; futures fut1: the futures set), so train/serve parity and the existing feeds stay as they are. Pre-registered ablations (at most 3 variants in total, T1.7's rule): (a) + cross-sectionally demeaned / ranked versions of the main momentum and mean-reversion features (rs24 and the xs_rank columns already exist), (b) - the pure market-state columns (btc_ret24, btc_ret168, btc_d_ema200, xs_breadth_ema200, xs_mkt_ret24), which should be noise for a relative target and are the likeliest route for the model to learn the market timing again. LightGBM regression, the train.py recipe (same params, stride 3, thresholds from TRAIN predictions only).

## 4. Signals and how it is traded
Per hour the model ranks the eligible coins by predicted excess return. Long the top K, short the bottom K (K = 1 and 2 pre-registered), gated by an absolute threshold from the train predictions (q95 of |prediction|, fold by fold) so it does not trade every hour. By construction n_long ~ n_short each hour.
Two ways to trade the same signals, compared (not chosen) in the study:
 (A) INDEPENDENT trades with the live exit plan (TP1 / CURRENT, SL 2 ATR, cap 5): the bot architecture is unchanged, each leg has its own SL; the market beta is reduced only because both sides are present.
 (B) PAIRED book: the top-K long and bottom-K short are opened together with equal risk and evaluated as a pair (the pair's R = the sum of the legs); a leg stopped out first leaves the other open (reported). This needs pair accounting in the bot (a larger change, Lane A, only after a pass) but is the cleanest test of the market-neutral idea.
Beta hedging with a BTC position is out of scope.

## 5. Walk-forward comparison
The T1.1d protocol unchanged (train_q95-style thresholds, 365 d min train, quarterly folds, purge >= 48 h, tier vol24 >= 10M$ on futures / >= 5M$ on spot, cap 5, one position per coin, risk 0.25 %, label cost 0.0008, B1/B2/B3-style integrity gates and paired same-hour comparison). Baselines: fut1 (futures feed) and xs1 (spot feed) with the SAME exit plans, on the same hours and coins. Metrics: mean R per trade with SE, MTM maxDD, Calmar, by half-year and long / short, trades per month, AND (new) the correlation of the daily return of the book with BTC and with the baseline book (beta, diversification), the hourly information coefficient (rank correlation of prediction and excess return) with its stability by half-year, and the concentration numbers below. Verdict families as in B-series: IMPROVEMENT (>= +0.02 R/trade, >= 2 SE, drawdown not worse, >= 4 of 5 half-years, long and short not negative), RISK REDUCTION (drawdown better by >= 2 pt with the bootstrap, mean R not worse by more than 0.01), and a DIVERSIFIER test (the combined book baseline + relative model has a better Calmar than the baseline alone at the same total risk). Holm over the variants and K values.

## 6. The concentration numbers it should improve (targets to be fixed in the pre-registration before the run)
 - same-side signal share per hour: hours above 50 % from about 9 % of the hours (fut1: p95 61.6 %) to the order of 1 % (by construction it should be near 0);
 - all 5 slots full in one direction: 89 % of the full-slot hours today, target <= 50 %; >= 3 open one-direction: 88 % today, target <= 50 %;
 - the book's correlation with BTC (daily) at least halved against fut1 / xs1;
 - on the live spot setup: the MTM maxDD at 1 % risk (-43.5 % with c2 in the B3 report) towards the 15 % equity stop, at 0.25 % (-12.8 %) with some room.
These are descriptive targets, not a substitute for the performance criteria: a book that is balanced but has no edge fails section 5.

## 7. Honest risks and the cheap first step
 - A relative edge at 1 h to 24 h may simply be small: the excess move is a fraction of an ATR, the round-trip cost is 0.0008 of price, and the T1.1 +0.125 R may have come from the regime timing itself. **Step R0 (feasibility, before any trading simulation):** the same walk-forward with the relative label; report the hourly IC and its stability, the decile spread (top vs bottom decile of the hour) GROSS and NET of the 0.0008 cost per leg, by half-year. STOP (NEEDS DECISION) if the net spread is not clearly positive in >= 4 of 5 half-years.
 - Cross-sectional ranks per hour always produce both sides: the absolute threshold and the K limit are what keep it from trading noise; they are fixed per fold from train data.
 - The futures line shorts are real; on the spot feed the live bot executes the shorts on futures: parity of the spot-feature model on the futures side is the existing T1.4b question, not new here.
 - A model whose label contains the market mean `m(t)` uses same-hour information of all coins: all of it is known at the close of hour t (the label is the FUTURE), no leak, but the no-lookahead reviewer must check the label code like any other.

## 8. Plan
R0 feasibility on the futures-trainer (JOB_MODE=rel, ~ the cost of B1: one walk-forward, a few minutes) -> pre-registration of R1 (trading comparison A vs B, K, ablations, frozen criteria) -> R1 run -> only on a pass: spot-line replication with the T1.5 pieces, then a shadow challenger through T1.7 (max 3 variants, Holm-corrected promotion, Ahmed approves). No bot change until then.

## 9. Decisions for Ahmed
 1. Benchmark: equal-weight eligible-coin mean (proposal) or BTC.
 2. Horizon H = 24 h (proposal) or 48 h.
 3. K = 1 and 2 per side per hour; the absolute |prediction| gate from the train q95.
 4. Paired book (B) in the study from the start, or independent trades (A) only until R0 passes.
 5. Futures line first (proposal: the build is already on the trainer), spot line after.
 6. Start with R0 only (feasibility) - proposal - and write the full R1 pre-registration only if it passes.

---
# DECISIONS (Ahmed, 2026-11-19) AND THE FROZEN R0 (FEASIBILITY) STOP RULE

Decisions: (a) benchmark = equal-weight mean of the eligible coins; (b) H = 24 h; (c) K = 1 and 2 per side per hour; (d) independent trades first (live exit plans), the paired book only later and only if the independent version passes (it needs bot changes); (e) futures line first, spot after; (f) the FEASIBILITY step ONLY for now - no model trading study until it passes. The rest of this note (sections 1-9) stays the design of the later steps and is NOT run now.

## R0 - exact definition (FROZEN 2026-11-19, before any number; a later change = a new version of this step)
- Mode `JOB_MODE=rel` (stage L), trainer only, one-way like the others; futures line (the T1.1 full build on the volume, the T1.1d walk-forward windows: quarterly folds, 365 d minimum train, purge >= 48 h, train rows vol24 >= 5M$ as in the recipe).
- **Label** y = clip( (r - m) / atr%, -5, +5 ) with r = C(t+24) / O(t+1) - 1 (entry at the next open, exit at the close of the 24th bar), m(t) = the equal-weight mean of r over the ELIGIBLE rows of that hour (vol24 >= 10M$, at least 10 of them, else the row has no label), atr% = ATR14(t) / close(t). The label of a row only looks at bars t+1 .. t+24 and at the same hour's eligible rows; the 48 h purge covers its 24 h window.
- **Model** one LightGBM regression per fold on y with the live futures feature set (the recipe's parameters, 150 rounds, per-coin stride 3); the test predictions of the fold are out of sample.
- **Evaluation population**: test-fold rows with vol24 >= 10M$ (the trade tier), hours with at least 10 eligible coins.
- **Primary spread (the gate)**: each hour is one cohort: the top decile of the eligible coins by prediction (long) minus the bottom decile (short), equal weights, `max(1, n // 10)` coins per side. Gross = mean r(top) - mean r(bottom) (the market mean cancels). **Net = gross - 2 x 0.0008** (one round-trip label cost per leg). Cohorts overlap (one per hour); standard errors use DAY blocks (the mean of the hours of each UTC day, then the standard error over days).
- **STOP rule (frozen)**: R0 PASSES only if ALL of: (1) the mean NET decile spread over all evaluated hours is > 0 with a day-block t >= 2; (2) the mean NET decile spread is > 0 in at least 4 of 5 half-years (all but one if fewer exist); (3) the hourly rank-correlation summary is REPORTED (it does not gate): the mean IC between the prediction and y, its day-block t, the share of positive days, by half-year, and the same against the plain excess return r - m. Otherwise R0 = STOP (NEEDS DECISION) and no trading study is written.
- **Reported, not gated**: gross decile spread (and in ATR units), the NET spread of top-K minus bottom-K for K = 1 and 2 (by half-year), the average number of eligible coins per hour, hours evaluated, trades-equivalent per month.
- **Integrity gates** (stop before any number): the T1.1d control reproduces (n 2320, +0.137, maxDD -9.3 %); label causality unit tests (the label depends only on bars t+1..t+24 and on the same hour's eligible rows; perturbing later bars or other hours changes nothing; fewer than 10 eligible = no label); the purge is asserted per fold (every train row's label window ends before the fold: max train hour + 24 < test start); the decile / K / IC / cost arithmetic is unit-tested on hand-built hours.
- **Output**: rel_report.txt, rel_results.json and rel_hourly.csv (one line per evaluated hour) on the volume and in the log.

## R0 implementation notes (2026-11-19, after the no-lookahead review; the frozen rule is unchanged)
- Gate reading made explicit: "mean NET decile spread > 0" = the mean over ALL evaluated hours; the t uses 24-hour BLOCKS (hours // 24 of the hour-aligned grid, not calendar days) as units, t = mean of the block means / their standard error; both means are printed. A 48-hour-block t is printed as a sensitivity (report only; the cohorts overlap 24 h, so the block t is somewhat optimistic).
- IC uses average ranks for ties (a constant prediction has no IC); the decile choice breaks exact prediction ties by row order (LightGBM predictions are practically never tied).
- The report prints the hours per half-year (a calendar half with only a few days at either end of the span counts as a half-year in the "4 of 5" rule, as in exit_research; read the hours before trusting a single flipped half).
- SURVIVORSHIP, inherited from the T1.1d build and reported in the log: a shard row exists only if no synthetic bar lies in [t-300, t+48] and 48 further bars exist, so m(t) and the ranked population exclude coins that gap or delist within the next 48 h (a mild survivorship tilt that live trading cannot know). The share of candidate rows dropped by those filters is printed.
