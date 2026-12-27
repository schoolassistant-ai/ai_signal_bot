# PREREG - I-021: a new ranking target (LambdaRank by hour) against the current regression

**STATUS: FROZEN 2026-12-27 (Lane B; Ahmed's instruction of 2026-12-27 to freeze version 3, after the independent reviewer's read). I-021. Nothing below is changed after this freeze commit; a change = a new dated version. No number of this study exists at the freeze: no derivatives file has been joined, no arm has been run.**
Frame: Ahmed's priority 2026-12-27. LOW tier (trainer / research; the bot and the published champion are untouched). Holm level of the month: yearly 0.05 / 12 = 0.0042.

## 1. Question
The model scores every (coin, hour) with a regression on the net R of the label bracket (SL 1R, target 2R, 48 h; clipped to (-2, 2.2)); the book takes the highest scores above the train q95, up to 5. Does a model trained for the RANKING itself (a LambdaRank objective with the hour as the group) pick better trades than the regression?

## 2. Arms (one run; same PIT universe, features, LightGBM parameters, seeds, rounds, threads, quarterly folds, 365 d minimum train, purge >= 48 h, tier vol24 >= 5M$, cap 5, one position per coin)
* **A0 control:** today's recipe, unchanged (regression, the S0L A0).
* **Arm B (the only challenger), LambdaRank:** `objective=lambdarank`, group = the signal hour (all candidate rows of that hour, per side model), relevance grade 0..4 from the SAME bracket's net R (the S0L A1 label: the CURRENT plan's realised R): <= -0.5 -> 0, (-0.5, 0.5] -> 1, (0.5, 1.5] -> 2, (1.5, 2.5] -> 3, > 2.5 -> 4; `label_gain` = 0, 1, 2, 3, 4 (linear, so a rare big winner does not dominate); `lambdarank_truncation_level` = 5 (the cap); `eval_at` unused (no early stopping). Score = the ranker's output; threshold = train_q95 of the TRAIN predictions.
* Evaluation is the SAME for every arm: each arm's walk-forward signals are traded with the CURRENT-plan simulator, so the arms differ only in WHICH signals they pick.

## 3. Near-duplicate and what is already known (stated before any run)
**The binary head (touch +2R before -1R) is NOT in this study.** S0L's A2 already ran it as a report-only line (PIT baseline, 2026-12-05: "CURRENT leg 1 reached before the SL" = the same event): mean R -0.062 against A0 +0.11, 2 of 5 half-years positive, a difference of about -0.17 R. Ahmed dropped it on 2026-12-27; it is not repeated and not in Holm. Arm B is new. S0L A1 (the regression on the CURRENT plan's R) was NO EVIDENCE (+0.023 R, t 0.77, 3 of 8 windows): a refit-noise floor of about +-0.03 R is already known for this kind of change.

## 4. Primary statistic and decision (S0L / P-series rules; the one change: the margin is +0.03 R, Ahmed 2026-12-27)
**Primary:** the mean net R per trade of the CURRENT-plan portfolio each arm ACTUALLY takes (own portfolio, cap 5, one per coin, c2 off), risk 0.35 %, over the full walk-forward span; paired 7-day-block bootstrap (both arms on the SAME blocks, 2000 draws, seed 20270105), t = difference / bootstrap SE.
**Holm family** = {B} (one arm), per stress arm: p < 0.0042 (yearly 0.05 / 12).
**SUCCESS (an arm passes the screen) needs ALL of, in base AND stress (0.03 R extra on every stop exit):** (1) mean R difference >= +0.03 R; (2) t >= 2 and Holm rejects; (3) MTM maxDD at 0.35 % not worse by > 1 point; (4) positive difference in >= 4 of 5 half-years; (5) not negative on long and on short; (6) return at 0.35 % not lower by > 10 % of itself; (7) trades per month within +-30 % of the control (not reduced by > 30 % AND not raised by > 30 %: a ranker that simply trades more is not a better ranking); (8) the paired difference positive in >= 6 of the 8 shifted-window runs (8 windows x seeds 7 / 11 / 13; seeds 11 / 13: the 8-window mean difference has seed 7's sign).
Outcomes: PASS / FRAGILE (base only) / NO EVIDENCE / WORSE (difference <= -0.03 and t <= -2). The refit-noise spread (min / median / max of the 8 windows' differences) is printed; |difference| inside it = "not distinguishable from refit noise".
**Purge (reviewer a):** the walk-forward purge is measured from the END of each training row's label (entry bar + 48 h): a row enters a fold's training set only when its label end is at or before the fold's first test hour (`universe.purged_train_mask`: h + 48 < test_lo). The grades of arm B are computed from outcomes that are known only at the label end, so the same rule applies to them; groups are single hours, so a group is never split by the fold boundary. A TEST of the study build asserts that no training row of any fold has a label end after the fold start and that no group straddles the boundary.
**Printed beside it (reviewer c, d):** the group sizes (min / median / max rows per hour group, per side) and the SHARE of single-row groups (a single-row group carries no ranking information); the realised signal rate per arm (signals per day above the threshold, and taken trades per month);  each arm's mean R, SE, lb95 base and stress; overlap of the taken trades (shared / only-arm / only-control mean R); top-5 feature gains; for B the share of hours with fewer candidates than free slots.

**Minimum detectable effect (printed BEFORE any arm number, from the control only):** MDE = 2 x sqrt(2) x the 7-day-block bootstrap SE of the control's mean net R (an upper bound for the paired difference). If MDE is larger than the success margin, every verdict line says "underpowered for the margin" next to it (the verdict itself is unchanged).

**Report only (reviewer e; outside Holm, never a verdict):** arm B' = LambdaRank with BINARY relevance (1 when the CURRENT-plan net R > +0.5 R, else 0; the same group = hour, truncation 5), printed next to arm B so a reader sees whether the graded labels matter.
**May end NOT COMPLETED (reviewer f):** arm B (and B') are slower than the control; if the time guard of section 5 is reached the study ends NOT COMPLETED on time (counted, no verdict, nothing relaxed).

## 5. Pinned inputs and baseline check
`MONTHLY_PIT_UNIVERSE=true`, `MONTHLY_PIT_EXCLUDE=true`, `MONTHLY_END_MS` = the start of the run month. **A0 must reproduce the standing control (F0x) of the same month to +-1 trade and +-0.002 R**, else STOP before any arm number is read. Funding is NOT in this book (the question is the ranking; the funding-net book is a separate print once B3 is in the trainer).
Compute: arm B groups by hour (rows must be sorted by hour per side; group sizes printed) and is slower; the time guard is 3 h for the study, NOT COMPLETED beyond it (counted).

## 6. What a pass means
A SCREEN (as S0L): a challenger needs the sealed forward holdout and a shadow book (the model file is a champion-format change = Lane A, Ahmed's decision). No live path from this study.

## 7. Open items at the freeze (decided as written; Ahmed 2026-12-27: freeze v3)
1. (Closed 2026-12-27: arm A dropped.)
2. The relevance cut points (-0.5 / 0.5 / 1.5 / 2.5) and linear label_gain.
3. +0.03 R as the margin also for the 8-window noise (the known refit-noise spread is +-0.03).
