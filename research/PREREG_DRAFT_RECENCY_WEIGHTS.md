# PREREG DRAFT - I-022: recency weights on the training rows, w = 0.5^(age / 180 d)

**STATUS: DRAFT 2026-12-27 (Lane B), NOT FROZEN. Sent to Ahmed for the independent reviewer BEFORE the freeze. Nothing is changed after the freeze commit. No number exists.**
LOW tier (trainer / research). Holm level of the month: yearly 0.05 / 12 = 0.0042. Family size 1.

## 1. Question
Does weighting the training rows by recency (a half-life of 180 days) make the model pick better trades than weighting them all equally?

## 2. Arms (one run, same pinned window, PIT universe, features, LightGBM parameters, seeds, rounds, threads, quarterly folds, 365 d minimum train, purge >= 48 h, tier, cap 5, ranking rule)
* **A0 control:** today's recipe (no weights).
* **A1 recency:** the SAME recipe with a sample weight per training row, w = 0.5^(age / 180 d), age = (the END of that fold's training span, i.e. the first test time of the fold, minus the row's signal time) in days; the weights are not normalised (LightGBM is scale-invariant for the regression gain; `min_data_in_leaf` counts rows, as today). Label, clip (-2, 2.2), thresholds (train_q95 from the TRAIN predictions) unchanged. Weights are known at fit time only (no look-ahead: the age uses the fold boundary, never the test data).
* **Report only (never a verdict, not in Holm):** half-lives 90 d and 360 d, and A1's effective sample size (sum w)^2 / sum w^2 per fold next to the row count, so a reader sees how much of the history the weights keep.

## 3. Primary statistic, decision, stress
As PREREG_DRAFT_RANKING_TARGET section 4 with the margin of the P-series (+0.02 R, F-FILTER template v2): the CURRENT-plan portfolio each arm takes; mean R difference >= +0.02 R; paired 7-day-block t >= 2 and p < 0.0042 (Holm on one test = the raw p at the month level); MTM maxDD not worse by > 1 point; positive in >= 4 of 5 half-years; not negative on long and short; return not lower by > 10 %; trades per month not reduced by > 30 %; positive in >= 6 of 8 windows (8 windows x seeds 7 / 11 / 13); base AND stress (0.03 R). Outcomes PASS / FRAGILE / NO EVIDENCE / WORSE. Refit-noise spread printed (|difference| inside it = "not distinguishable from refit noise").

## 4. Known context (stated before any run)
The 8 paired refit windows already show that a refit shift moves the book by about +-0.03 R (S0L, SELECTION); a +0.02 R pass has to beat that noise in >= 6 of 8 windows. Recency weights shorten the effective history: the first quarterly folds (365 d minimum train) lose the most.

## 5. Pinned inputs and stop rules
`MONTHLY_PIT_UNIVERSE=true`, `MONTHLY_PIT_EXCLUDE=true`, `MONTHLY_END_MS` = the start of the run month. A0 must reproduce the standing control (+-1 trade, +-0.002 R) or the run STOPS. Over the time guard = NOT COMPLETED (counted). Funding is not in this book.

## 6. What a pass means
A SCREEN: the weights are a TRAINING change, so a pass leads to a challenger model (sealed forward holdout, shadow book, Ahmed's decision), never to a live setting.

## 7. Open items for Ahmed and the reviewer
1. Age measured at the fold's training end (this draft) or at the row's own refit date (equal here: one fit per fold).
2. Half-life 180 d is the only primary value (90 / 360 d are report only).
