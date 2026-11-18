# B1 - SL management research: PRE-REGISTRATION

Written 2026-11-18 BEFORE any code or number. Branch rm/B-sl-management (from origin/master 7a33b5e). Lane B: research only (exit_research.py, train_futures.py stage/mode, research/, tests). Nothing here can reach the bot.
STATUS: FROZEN 2026-11-18 - approved by Ahmed with all 6 decisions as written plus ONE descriptive addition (the OPTIMISTIC tie bracket, below). No further edit; a later change = a new experiment, reported as such.

## Hypothesis (one sentence)
Moving the stop-loss toward profit after the trade has moved in our favour (to entry at +1R, optionally to +1R at +2R) raises mean R/trade, or at least lowers the drawdown without costing mean R, versus the same trade held to the original SL / TP / 48 h.

## Baselines and strategies (same entries, paired)
Units: 1R = SL distance = 2 x ATR14 (label convention). Legs are (fraction, distance in R).
Baselines (existing, unchanged from T2.1): CURRENT = 0.5 at 2R + 0.5 at 3R. TP1 = 1.0 at 1R. (trades.EXIT_PLAN_LEGS: TP2 = 0.5 at 1R + 0.5 at 2R; TP3 = 1/3 at 1R, 2R, 3R.)

| id | legs | SL management |
|---|---|---|
| s1 | TP3 | after TP1 (+1R) the SL on the rest moves to entry |
| s2 | TP3 | s1, plus after TP2 (+2R) the SL moves to the TP1 price (+1R) |
| s3 | CURRENT | when price touches +1R the SL moves to entry (no leg is filled at +1R) |
| s4 | CURRENT | s3, plus when price touches +2R (= CURRENT's first leg) the SL moves to +1R |
| s5 | TP2 | after TP1 (+1R) the SL on the rest moves to entry |

Reference rows (descriptive, NOT part of the test family): the plain plans TP2 and TP3 without any SL move, so that "plan effect" and "SL-move effect" can be separated (s1 vs TP3, s2 vs TP3, s3/s4 vs CURRENT, s5 vs TP2). Each strategy is also given the diagnostic "SL-move effect" = strategy minus its own plain plan.
Total tested: 5 strategies x 2 baselines = 10 paired comparisons.

## Simulation rules (decided now, not tunable)
- Entry, ATR, SL = entry -/+ 1R, time exit at the close of bar 48, cost 0.0008 of price round trip in every R: exactly as exit_research.simulate / features.labels.
- The bar's high/low are used. Within ONE bar the tie rule is the WORST CASE: (1) the SL in force at the start of the bar is tested first; if the bar's low (long) / high (short) reaches it, the remainder exits there (fill at min/max(open, SL)) and no target of that bar is credited (the label rule). (2) Otherwise the favourable levels of the bar (targets and SL-move triggers) are processed in ascending distance. Whenever one of them moves the SL, the NEW SL is tested against the same bar's range BEFORE any further target of that bar is credited: if reached, the rest stops at the new SL in that same bar (worst case: the bar is assumed to have gone to the target first and then back). The target that caused the move IS credited (the original SL was not touched, so it was reached first).
- A moved SL only ever moves toward profit (monotone); it is a stop-market exit: same label cost as an SL exit, no extra taker side (that applies only to model/rule early exits). Slippage on the moved stop is NOT modelled (caveat).
- Moves happen only on touching the trigger level, never on a close, never on information after the bar (no look-ahead: the bar high/low that touched the level is the same bar the move is decided in; the new SL is effective inside that bar per the worst case above and for all later bars).
- Strategies share the entry set: the trades the BASELINE's portfolio takes (portfolio cap 5, one position per coin, risk 0.25 % compounding, priority as T1.1d). A strategy's hold times differ from the baseline's; the primary comparison keeps the baseline's taken set (same entries, as T2.1). The strategy's own R and realised hold (ehold) feed the equity/MTM curve. Descriptive extra: each strategy re-run with ITS OWN portfolio (its own occupancy), reported separately.

## Descriptive addition (Ahmed, 2026-11-18): OPTIMISTIC tie bracket
For s1-s5 the study ALSO runs an OPTIMISTIC variant: the moved SL takes effect only from the NEXT bar (inside the trigger bar the SL in force is still the old one and every further target of that bar is credited). Reported next to the pessimistic numbers as a bracket (mean R, diff vs baseline, MTM maxDD, Calmar). REPORT ONLY: every verdict, Holm p-value and criterion uses the pessimistic rule as written above.

## Data / protocol
Exactly T2.1: T1.1 full build on the futures-trainer, walk-forward UNCHANGED (train_q95, 365 d min train, quarterly folds, purge >= 48 h), tier vol24 >= 10M$, same signals, same study span (expected 237 495 signals, 2081 taken under CURRENT, 3316 under TP1). Per-hour model predictions are NOT needed (no model-based rule): the stage runs the walk-forward without `keep=` and does not touch the model.
Run as a NEW job mode, JOB_MODE=slmgmt (stage H, own process, resumable, MAX_RSS_MB guard), separate from JOB_MODE=exits, so the T2.1 mode stays untouched. One run = the whole grid above.

## Integrity checks (all must pass first, else STOP)
1. The simulator with the label plan reproduces the shard labels (>= 99.5 % identical, rest within 0.02 R) - as T2.1.
2. The baseline portfolio under the label plan reproduces the T1.1d control (n 2320, mean +0.137, maxDD -9.3 %) - as T2.1.
3. REGRESSION: with no SL management the new simulator is bit-identical to the T2.1 simulator on every taken trade of CURRENT and TP1 AND the baselines reproduce RESULTS_T2_1 (CURRENT n 2081, mean +0.118, SE 0.031, MTM maxDD -14.2 %; TP1 n 3316, +0.053, -11.6 %).
4. A strategy whose trigger can never be reached is bit-identical to its plain plan (R, hold, path).
5. Invariants on every simulated trade: the SL is never further from entry than the original; a moved-SL exit is never worse than -1R net of cost; leg fractions sum to 1; TP/SL ordering per the tie rules (unit tests on synthetic bars for every tie case: trigger+SL-new in one bar, trigger+next target+SL-new in one bar, original SL and trigger in one bar, gap through the moved SL, short mirror).

## Metrics (per strategy and baseline, same-entries set)
mean R with SE, win %, profit factor, compounded return, realised maxDD and MTM maxDD (real bar-close paths, 0.25 % risk), Calmar (return / |MTM maxDD|), trades/month, by half-year, long vs short, share of trades where the SL move changed the outcome and the mean R change on those trades. Holm table. Plus the reference rows and the SL-move effect.

## Criteria
Per baseline, Holm step-down over the 5 strategies (family-wise alpha 0.05, two-sided, paired t on the per-trade R difference; SE from the paired differences). The 10-test Holm is printed for information only.
IMPROVEMENT needs ALL of: (i) mean diff >= +0.02 R/trade; (ii) |diff| >= 2 SE and Holm p < 0.05; (iii) MTM maxDD not worse by more than 1 point; (iv) diff > 0 in >= 4 of 5 half-years; (v) diff not negative on long or short; (vi) in the strategy's own-portfolio re-run, trades/month not reduced by more than 20 % versus the baseline (plans with longer holds occupy slots; a strategy that mostly just trades less is not an improvement).
RISK REDUCTION (the c1/c2 logic, for strategies that do not improve mean R): (r-i) mean diff >= -0.01 R; (r-ii) MTM maxDD better by >= 2 points AND the 7-day block bootstrap (2000 resamples, seed 20261117) median of the maxDD difference agrees; (r-iii) Calmar better; (r-iv) compounded return positive in >= 4 of 5 half-years; (r-v) no trade-count limit.
Anything else = "no evidence". A pass against one baseline only is reported against that baseline only. A difference < 2 SE is stated as "no evidence".

## Review and run
no-lookahead-reviewer on the new simulator before the first full run (a trigger and a move use only bars <= the current bar); safety-reviewer not required (low-risk tier: research files only, no network beyond the existing public build, no keys); cheap CI. Ahmed starts the run: JOB_MODE=slmgmt, JOB_ENABLED=true, MAX_RSS_MB as the full build, redeploy once; output slmgmt_report.txt + slmgmt_results.json + log -> research/RESULTS_B1.md (verbatim).
NOT IN SCOPE: live/testnet behaviour (a passing strategy only becomes a T2.3/T2.4-style shadow plan with Ahmed's approval; the roadmap's "SL is sacred" rule allows tightening toward profit only), the exit model, any tuning of the trigger levels (+1R / +2R are fixed by Ahmed's list).

## Points for Ahmed to confirm - ANSWER 2026-11-18: all 6 approved as written
(kept for the record)
1. Worst-case same-bar rule exactly as above (the moved SL is live inside the trigger bar). It is deliberately pessimistic against s1-s5.
2. Primary comparison on the baseline's taken set (as T2.1); own-portfolio re-run is descriptive plus criterion (vi).
3. Holm family = 5 strategies per baseline (T2.1 used the 10 rules of that study per baseline).
4. The extra RISK REDUCTION verdict (mirrors your c1/c2 change). Say if you want only the IMPROVEMENT test.
5. Reference rows TP2 / TP3 plain are reported but not tested.
6. New mode JOB_MODE=slmgmt instead of reusing exits.
