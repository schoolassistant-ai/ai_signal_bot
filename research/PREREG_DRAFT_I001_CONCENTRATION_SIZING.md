# PREREG DRAFT - I-001: concentration-only sizing (RM1 component (b) alone)

**STATUS: v1 FROZEN 2026-12-07 (Ahmed's answers of 2026-12-07 below; build addendum at the end). Nothing has been run for this prereg. Research only; live sizing is HIGH tier and Ahmed's decision (flag default off, G2 unchanged at defaults, safety review).**
**This is a SCREEN on looked-at data.** The lead comes from the RM1 ablation of the S1RM1 run (RESULTS_S1RM1_PIT: concentration alone +149.1 % / maxDD -16.3 % vs flat +139.2 % / -17.1 %, window 0, seed 7, report-only; the seed noise of the full RM1 was as large as its effect). The ablation was a peek, so this test is counted as a trial in the ledger (I-001) and the deflated-Sharpe N includes it. A pass leads to a shadow, not to live.

## 1. Question
At the SAME realised mean risk per trade, does sizing each trade down when the open book is already concentrated in the same direction (correlated positions on the same side) lower the drawdown without lowering the return?

## 2. Control and data
 * Universe: PIT (pinned END_MS 1796169600000, 8 folds) with the exclusion addendum E1-E3 applied (as the exit prereg v1.2 section 9.2). Control book = **F0x** (the futures-listed S0 book on that universe: CURRENT plan, cap 5, one per coin, c2 off, the live ranking rule, 0.35 %), integrity = the F0x row of the build's exclusion block.
 * Same 8 paired refit windows (STAB_STEP_H 72 h), the same day-block statistics, paired 7-day-block bootstrap (2000 draws, seed 20261205), STRESS = 0.03 R per stop exit, base and stress columns everywhere.

## 3. The arm (one; no grid beyond the one RM1 used)
 * **C1:** multiplier m = c_fold x 1 / (1 + beta x max(0, rho)), rho = the sum over the OPEN positions at the signal hour of their 30-day hourly-return correlation with the candidate, signed (+ same side, - opposite side). Exactly RM1 component (b) (RM1 section 2), the other three components fixed at 0.
 * beta from {0, 0.15, 0.3} - the RM1 grid, NOT extended or moved after the peek - chosen per fold by Calmar on the trades that CLOSED before the fold start; beta = 0 (flat) until 300 such trades exist. c_fold calibrates the mean multiplier over those earlier trades to 1; clip [0.714, 1.429]; the 1.75 % open-risk room on top. All of RM1's invariants (RM1 section 4) asserted; the s1rm1_research sizing code is reused with the other components set to 0.
 * **Control K0** = flat sizing at C1's REALISED mean risk (so a gain cannot come from more average risk); flat 0.35 % printed.

## 4. Seeds (the multi-seed rule, and the reason this lead exists)
The S0 model is refit in every window and its seed changes the book. C1 is run on **seeds 7, 11 and 13 in all 8 windows** (24 window-runs; not window 0 only), because the RM1 ablation showed seed noise as large as the effect. Verdict statistics on seed 7; **consistency condition** (part of both verdicts, no extra Holm count): the primary difference has the same sign as seed 7's in seeds 11 AND 13 (maxDD difference for RISK REDUCTION; return difference at equal risk for IMPROVEMENT), each averaged over its 8 windows. beta's choice per fold and seed is printed (stability of the fit).

## 5. Verdicts (RM1's rules, unchanged; Holm family of 2, base and stress separately)
 * **RISK REDUCTION (primary):** RM1 section 5 - MTM maxDD better by >= 2 points (bootstrap median; its 5 % quantile >= 0), compounded return not lower by more than 10 % of itself, Calmar higher, return >= 0 in >= 4 of 5 half-years, maxDD better in >= 6 of 8 windows; plus the consistency condition of section 4.
 * **IMPROVEMENT (secondary):** RM1 section 5 - return at equal realised mean risk higher by >= 10 % of K0's, maxDD not worse by > 1 point, >= 4 of 5 half-years, criterion 8; stressed row must hold too; plus the consistency condition.
 * p-values as RM1 v2.1 (bootstrap share; Holm over the 2). Expected answer, written now: the ablation's maxDD gain was 0.8 points (below the 2-point bar), so RISK REDUCTION is unlikely; NO EVIDENCE is an acceptable result and closes I-001.
 * Reported: equity-stop frequency (78 weekly starts, base and stress) for K0 and C1; the distribution of m; the share of trades sized down by the 1.75 % room; long / short.

## 6. Cost
Trainer (LOW): S0 x 3 seeds x 8 windows = 24 walk-forwards (about 3x the S1RM1 stage, roughly 45-60 min), sizing is cheap. No new data, no new model. Order: after the R-model report and the exclusion build; can share a run with the exit study if both are frozen.

## 7. Open points (for Ahmed)
 1. Seeds 11 / 13 on all 8 windows (24 runs) instead of window 0 only - OK for the runtime?
 2. Keep RISK REDUCTION as primary (RM1's purpose) even though the lead's DD gain was small, or make IMPROVEMENT primary (the lead's bigger number was return)? [keep RISK REDUCTION primary: choosing the verdict after seeing the peek would be tuning]
 3. Run it alone or in the same job as the exit study (both on F0x)? [same job, separate families]

## Ahmed's answers 2026-12-07
 1. 24 runs (seeds 7 / 11 / 13 x 8 windows): OK. 2. (not answered separately; the draft's proposal stands: RISK REDUCTION primary.) 3. Share one job with the exit study ONLY if the memory estimate fits under MAX_RSS_MB = 5300; separate Holm families either way; otherwise run separately. Frozen with these answers (the draft's proposal for point 2 stands).

## BUILD ADDENDUM 2026-12-07 (rm/B-exit-i001, lab4_research.py)
 * Universe / control: as the exit study's build addendum item 1 (F0x on PIT + the exclusion, same job). C1 = s1rm1_research.fit_and_size with only beta free (the S1RM1 ablation's code path). The consistency condition uses the 8-window MEAN of the unstressed C1 - K0 difference per seed (maxDD for RISK REDUCTION, return for IMPROVEMENT). Holm over {RR, IMP} per stress arm.
