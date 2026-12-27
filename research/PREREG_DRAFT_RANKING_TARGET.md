# PREREG DRAFT - I-021: a new ranking target (binary head and LambdaRank) against the current regression

**STATUS: DRAFT 2026-12-27 (Lane B), NOT FROZEN. Sent to Ahmed for the independent reviewer BEFORE the freeze. A change after the freeze = a new dated version. No number of this study exists.**
Frame: Ahmed's priority 2026-12-27. LOW tier (trainer / research; the bot and the published champion are untouched). Holm level of the month: yearly 0.05 / 12 = 0.0042.

## 1. Question
The model scores every (coin, hour) with a regression on the net R of the label bracket (SL 1R, target 2R, 48 h; clipped to (-2, 2.2)); the book takes the highest scores above the train q95, up to 5. Does a head trained for the RANKING itself pick better trades than the regression?

## 2. Arms (one run; same PIT universe, features, LightGBM parameters, seeds, rounds, threads, quarterly folds, 365 d minimum train, purge >= 48 h, tier vol24 >= 5M$, cap 5, one position per coin)
* **A0 control:** today's recipe, unchanged (regression, the S0L A0).
* **Arm A, binary head:** target = 1 when price touches +2R before -1R inside the 48 bars (the bracket of today's label; the 48 h time exit and the bars where both are touched in one bar follow the label code: SL first), else 0. `objective=binary`; score = predicted probability; threshold = train_q95 of the TRAIN predictions (as every arm).
* **Arm B, LambdaRank:** `objective=lambdarank`, group = the signal hour (all candidate rows of that hour, per side model), relevance grade 0..4 from the SAME bracket's net R (the S0L A1 label: the CURRENT plan's realised R): <= -0.5 -> 0, (-0.5, 0.5] -> 1, (0.5, 1.5] -> 2, (1.5, 2.5] -> 3, > 2.5 -> 4; `label_gain` = 0, 1, 2, 3, 4 (linear, so a rare big winner does not dominate); `lambdarank_truncation_level` = 5 (the cap); `eval_at` unused (no early stopping). Score = the ranker's output; threshold = train_q95 of the TRAIN predictions.
* Evaluation is the SAME for every arm: each arm's walk-forward signals are traded with the CURRENT-plan simulator, so the arms differ only in WHICH signals they pick.

## 3. Near-duplicate and what is already known (stated before any run)
**Arm A is S0L's A2** (PIT baseline, report only, 2026-12-05: "CURRENT leg 1 reached before the SL" = the same event): mean R -0.062 against A0 +0.11, 2 of 5 half-years positive, difference -0.17 R. It is repeated here because the earlier run was a report-only line, not a verdict. **The expected outcome is WORSE, and the draft therefore asks Ahmed whether to keep arm A at all (open item 1).** If it is dropped, Holm is over arm B alone. Arm B is new. S0L A1 (the regression on the CURRENT plan's R) was NO EVIDENCE (+0.023 R, t 0.77, 3 of 8 windows): a refit-noise floor of about +-0.03 R is already known for this kind of change.

## 4. Primary statistic and decision (S0L / P-series rules; the one change: the margin is +0.03 R, Ahmed 2026-12-27)
**Primary:** the mean net R per trade of the CURRENT-plan portfolio each arm ACTUALLY takes (own portfolio, cap 5, one per coin, c2 off), risk 0.35 %, over the full walk-forward span; paired 7-day-block bootstrap (both arms on the SAME blocks, 2000 draws, seed 20270105), t = difference / bootstrap SE.
**Holm family** = {A, B} (or {B}), per stress arm, level 0.0042 (yearly 0.05 / 12): the smaller p must be < 0.0021, the larger < 0.0042.
**SUCCESS (an arm passes the screen) needs ALL of, in base AND stress (0.03 R extra on every stop exit):** (1) mean R difference >= +0.03 R; (2) t >= 2 and Holm rejects; (3) MTM maxDD at 0.35 % not worse by > 1 point; (4) positive difference in >= 4 of 5 half-years; (5) not negative on long and on short; (6) return at 0.35 % not lower by > 10 % of itself; (7) trades per month not reduced by > 30 %; (8) the paired difference positive in >= 6 of the 8 shifted-window runs (8 windows x seeds 7 / 11 / 13; seeds 11 / 13: the 8-window mean difference has seed 7's sign).
Outcomes: PASS / FRAGILE (base only) / NO EVIDENCE / WORSE (difference <= -0.03 and t <= -2). The refit-noise spread (min / median / max of the 8 windows' differences) is printed; |difference| inside it = "not distinguishable from refit noise".
**Printed beside it:** each arm's mean R, SE, lb95 base and stress; overlap of the taken trades (shared / only-arm / only-control mean R); top-5 feature gains; for B the share of hours with fewer candidates than free slots.

## 5. Pinned inputs and baseline check
`MONTHLY_PIT_UNIVERSE=true`, `MONTHLY_PIT_EXCLUDE=true`, `MONTHLY_END_MS` = the start of the run month. **A0 must reproduce the standing control (F0x) of the same month to +-1 trade and +-0.002 R**, else STOP before any arm number is read. Funding is NOT in this book (the question is the ranking; the funding-net book is a separate print once B3 is in the trainer).
Compute: arm A costs about one S0L arm; arm B groups by hour (rows must be sorted by hour per side; group sizes printed) and is slower; the time guard is 3 h for the study, NOT COMPLETED beyond it (counted).

## 6. What a pass means
A SCREEN (as S0L): a challenger needs the sealed forward holdout and a shadow book (the model file is a champion-format change = Lane A, Ahmed's decision). No live path from this study.

## 7. Open items for Ahmed and the reviewer
1. Keep arm A (a repeat of S0L A2, expected WORSE) or run B alone?
2. The relevance cut points (-0.5 / 0.5 / 1.5 / 2.5) and linear label_gain.
3. +0.03 R as the margin also for the 8-window noise (the known refit-noise spread is +-0.03).
