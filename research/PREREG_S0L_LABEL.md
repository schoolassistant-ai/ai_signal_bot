# PREREG - Step 1 "S0L": the selection model with the label = the live CURRENT exit plan, on the PIT baseline

**STATUS: FROZEN 2026-12-04 (v2 = v1 + Ahmed's answers of 2026-12-04 to the open items, section 10). Changes after this commit need a new dated version; nothing below is changed after any S0L number is seen.**
Frame: DESIGN_STRATEGY_LAB section 13.3 Step 1; Gate 0 = PARTLY SURVIVORSHIP (RESULTS_GATE0_PIT.md), so per PREREG_GATE0_PIT section 5 this step comes first and every other roster step waits for its result. Report-only, LOW tier, trainer / research only; the published champion, the bot and the marker are untouched.

## 1. Question
The model is trained on a label that is NOT the way the bot trades: the label (`features.labels`, T1.1 recipe) is ONE target at 4 ATR = 2R, SL 2 ATR = 1R, 48 h time exit, label cost 0.0008 per side; live trades the CURRENT plan (half at 2R, half at 3R, same SL, same 48 h cap). Does training on the realised R of the CURRENT plan select better CURRENT trades than the current label, on the point-in-time universe?

## 2. Arms (one run, same pinned window, same PIT universe)
 * **A0 (control):** today's recipe, unchanged, on the PIT universe of PREREG_GATE0_PIT (frozen 2026-12-03). It is the Gate-0 PIT arm.
 * **A1 (primary):** identical except the regression target: RL / RS = the net R of the CURRENT plan (section 3). Same features, LightGBM params, seed 7, rounds, threads, quarterly folds, 365 d minimum train, purge >= 48 h, thresholds from TRAIN predictions only (train_q95), tier vol24 >= 5M$ on closed bars, cap 5, one position per coin, ranking rule.
 * **A2 (report-only, never a verdict):** classification of "the CURRENT plan's first leg (2R) is reached before the SL" (binary objective, same everything else, train_q95 on the predicted probability). Printed next to A1 for information.

Evaluation is the SAME for every arm: each arm's walk-forward signals are traded with the CURRENT-plan simulator (`exit_research.simulate`, the decision-table cell), so the arms differ only in WHICH signals they pick, never in how a picked trade is scored.

## 3. The A1 label (fixed here)
For every row (coin, hour i) and each side: entry at o[i+1]; 1R = 2 x ATR14(i); SL at entry -/+ 1R; leg 1 = 0.5 at entry +/- 4 ATR (2R), leg 2 = 0.5 at entry +/- 6 ATR (3R); SL is checked BEFORE a target in the same bar (pessimistic tie, the same rule as `features.labels` and the simulator); a gap through a level fills at the bar open; the remaining position closes at the close of the 48th bar; label cost 0.0008 per side on every leg; no stop slippage in the label (the stress is an evaluation term only). The value is the simulator's net R (`exit_research.simulate(..., PLANS['CURRENT'])`, reimplemented as a numba kernel next to `features.labels` and tested bit-for-bit against the simulator on random paths). The SL does NOT move after leg 1 (as the CURRENT plan and the live bot today; `test_research_plans_match_bot` is the check).
 * Horizon: the label reads bars i+1 .. i+48, the same as today's label, so the purge (>= 48 h) and the fold boundaries are unchanged.
 * Rows whose 48 forward bars do not exist: NaN, dropped (as today). Dead PIT pairs: the 52 flat padding bars after the last real close make a position open at the end close at the last close (the Gate-0 forced-close rule); the last real bar is not a member row (unchanged).
 * HL / HS (bars occupied) keep the label-plan semantics for the walk-forward's own PORTFOLIO line; the verdict does not use that line.

## 4. Pinned inputs and the baseline check
`MONTHLY_PIT_UNIVERSE=true`, `MONTHLY_END_MS=1796169600000` (the Gate-0 window). **A0 must reproduce the Gate-0 PIT arm:** CURRENT, taken, c2 off: n = 2290 (+-1 trade) and mean R = +0.1111 (+-0.002), unstressed; otherwise the run STOPS and reports why before any A1 number is read. Code commit and input hash printed.

## 5. Primary test and decision rule
**Statistic:** the CURRENT-plan portfolio each arm actually takes (own-portfolio: cap 5, one per coin, c2 off), risk 0.35 %, per-trade net R. Statistics as P-series 0.4: day-block SEs (cluster sums by UTC signal day); the A1 - A0 difference uses a paired day-block bootstrap (both arms resampled on the SAME 7-day calendar blocks, 2000 resamples, seed 20261204), 95 % percentile interval; t = difference / bootstrap SE.
**Holm family = {A1 vs A0} alone** (alpha 0.05, the only primary test of this batch; Holm on one test is the raw p).
**PASS (a screen pass, section 8) needs ALL of** (P-series 0.5 with A0 as the baseline):
 1. mean R difference >= +0.02 R;
 2. t >= 2 and p < 0.05;
 3. MTM maxDD at 0.35 % not worse than A0's by more than 1 point;
 4. positive difference in >= 4 of 5 half-years;
 5. difference not negative on long and not negative on short;
 6. compounded return at 0.35 % not lower than A0's by more than 10 % of itself;
 7. trades/month not reduced by more than 30 %;
 8. **refit robustness (added by Ahmed 2026-12-04, item 10a):** the paired difference A1_k - A0_k (same statistic as criterion 1) is positive in >= 6 of the 8 shifted-window runs (13.0a; both arms refit on the same shifted folds k = 0..7). A window where either arm takes no trade counts as NOT positive.
**STRESS (P-series 0.7):** every statistic above is re-printed with 0.03 R extra stop-market slippage on every stop-loss exit; if the verdict changes under the stress it is reported as "fragile" and is NOT a pass.
**Outcomes:** PASS (all 8, unstressed AND stressed) / NO EVIDENCE (anything else with difference > -0.02 R or |t| < 2) / WORSE (difference <= -0.02 R and t <= -2). Refit noise (13.0a): next to the difference the report prints the spread of A1_k - A0_k over the 8 windows (min / median / max); if |difference| is below that spread the report says "not distinguishable from refit noise".
**Printed next to every result (Ahmed 2026-12-04):** each arm's mean R, day-block SE and 95 % lower bound, unstressed AND stressed (the stress-adjusted lower bound), and both for the difference.
**A1's absolute edge (item 10c):** A1's STRESSED lb95 is printed next to the verdict line; it is NOT a criterion of this step (the question here is relative to A0). It is a criterion for any later live change.

## 6. Always printed (descriptive)
For A0, A1, A2: n, trades/month, mean R (day-block SE, lb95, stability spread), win %, PF, return / MTM maxDD / worst vs start at 0.25 / 0.30 / 0.35 / 0.5 %, by half-year, long / short, signal rate and thresholds by fold, overlap of the taken trades (A1 vs A0: shared, only-A1, only-A0, with the mean R of each group), the A1 label's distribution (mean, quantiles, share at -1R / +2.5R / time exit), the equity-stop frequency block of the CURRENT cap-5 c2-off book (weekly 6-month starts, 0.25 / 0.30 / 0.35 %, base and stress), and the feature-importance change (gain share, top 15) A1 vs A0.

## 7. Risks named in advance
 * Label noise: the CURRENT R is path-dependent and two-legged (values cluster at -1R, +0.5R + remainder, +2.5R and the time exit); a regression on it can learn less than on the cleaner 2R label. This is the reason for A2 (report only) and for the label distribution in section 6. No clipping, winsorising or re-weighting is tried in this step (that would be a second test).
 * Leakage: the label kernel reads bars up to i+48; the no-lookahead reviewer (agent `no-lookahead-reviewer`) checks the kernel, the purge and the fold boundaries ON THE CODE before the run, and its verdict is attached to the run request.
 * Threshold scale: train_q95 takes the top 5 % of TRAIN predictions in either arm, so the signal rate stays about the same by construction; criterion 7 catches an arm that trades far less.
 * Refit instability (13.0a): the Gate-0 PIT spread of the CURRENT cap-5 mean R over 8 windows was +0.064 .. +0.121 (0.06), larger than the +0.02 R bar of criterion 1; that is why criterion 8 is paired and a criterion.

## 8. What a PASS means (and does not)
The PIT walk-forward has been looked at (Gate 0, L0), so a pass is a SCREEN (P-series 0.3), not a promotion. A pass makes A1 the candidate label for the monthly refit as a CHALLENGER in shadow (the existing challenger / shadow path; Lab section 3), and the live label changes only by Ahmed's decision after the shadow evidence. The Lab's 120-day holdout is not sealed yet (section 11 order); the shadow period is the forward confirmation. Nothing in this step changes risk settings, the SL rule or the exit plan.

## 9. Run plan and cost
One report-only run after the freeze and the code train, shared with the batch-1 re-run on PIT (Ahmed 2026-12-04: S0L and batch-1 in ONE run so the variables are set once; batch-1 keeps its own frozen preregs and Holm families and does NOT enter this step's family, and this step's verdict never reads a batch-1 number): `MONTHLY_FORCE_RUN=true`, `MONTHLY_REPORT_ONLY=true`, `MONTHLY_END_MS=1796169600000`, `MONTHLY_PIT_UNIVERSE=true`, `MONTHLY_S0L=true` (new flag, default off), the batch-1 flag (its own addendum), `MONTHLY_STABILITY_WINDOWS=8` (paired: both arms per window), `MONTHLY_STOP_SLIP_R=0.03`, `MAX_RSS_MB=5300`; all removed afterwards. The S0L block is computed and printed before the batch-1 block; a batch-1 failure cannot stop it. Cost: 3 walk-forwards + 16 window walk-forwards (~2 min each on the trainer) on top of the PIT fetch (~1 h 15 min); the features are built once, only the label columns are swapped (memory ~ the Gate-0 PIT run, peak 4.9 GB of 7.6). Code: a separate branch, G1 + tests (kernel = simulator bit-for-bit; A0 under the flag = A0 without it; flag off = today's run unchanged), diff to Ahmed before the run.

## 10. Decisions (Ahmed 2026-12-04, closed at this freeze)
 a. Criterion 8 (paired refit robustness, A1 beats A0 in >= 6 of 8 windows): ADDED as a pass criterion (section 5).
 b. A2 (classification): KEPT, report only (one extra walk-forward, no stability windows), never a verdict.
 c. A1's stressed lb95 > 0: NOT a criterion; printed next to the verdict (section 5).
 d. The fut1 replication: SKIPPED in this step (it needs its own PIT rule from the 918-perp listing; a separate step if wanted).

## 11. Addendum 2026-12-04 (Ahmed, before any S0L number exists): the training target cap
Today's recipe trains on the target clipped to (-2, 2.2) (train_futures.run_walk_forward); 2.2 = the label plan's max (1 x 4 ATR over a 2 ATR SL = 2.0 R) + 0.2. The rule is the PRINCIPLE, not the number: **cap = plan max + 0.2**, lower clip -2 unchanged.
 * A0: (-2, 2.2), today's recipe unchanged.
 * A1: (-2, 2.7): the CURRENT plan's max is 0.5 x 2 R + 0.5 x 3 R = 2.5 R, + 0.2 (otherwise every A1 winner that fills both legs would train as 2.2, a cap A0 does not have on its own label).
 * A2: binary 0/1 target, untouched by either cap.
This is the recipe's existing cap carried to the new label, not the "clipping / winsorising" that section 7 rules out as a second test. The run's header line prints both clips. Code: s0l_research.ARM_CLIP (plan_cap), train_futures.run_walk_forward(y_clip=...) whose default stays (-2, 2.2).