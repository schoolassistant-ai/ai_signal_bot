# PLAN (report only, no verdict, no prereg): edge strata on the walk-forward book + score reliability on the live trades

**STATUS: PLAN 2026-12-27 (Lane B). Descriptive only: nothing here is a test, a gate or a decision; it feeds the next prereg choices. Not run. Sent to Ahmed with the three preregs.**

## Part A - edge strata on the walk-forward book (trainer, inside the ONE combined report-only run after the 2027-01-04 brain month)
Book: the standing control F0x (PIT + exclusion, CURRENT plan, cap 5, one per coin, c2 off), taken trades, base and stress, the main window (window 0 / seed 7), net of funding where covered (B3) AND gross.
* **Rank strata:** the rank of each taken trade among the candidate signals of its signal hour and side (1 = highest score), ranks 1, 2, 3, 4, 5 (trades the cap let in at rank > 5 because the slots above were taken by other hours' positions are labelled "6+"). Per stratum: n, mean R, day-block SE, lb95, long / short split.
* **Edge strata:** edge = score minus the fold's own threshold (train_q95), divided by the threshold's scale (the fold's train spread of scores, fixed per fold) so folds are comparable; 5 bins with the cut points fixed as the quintiles of the book's own edge distribution (pre-set count, cuts from the same book: DESCRIPTIVE, so no hold-out is claimed). Per bin: n, mean R, SE, lb95; the trend: Spearman of bin index vs mean R and the slope of R on edge with a day-clustered SE.
* **Question it answers:** does a higher model edge mean a better trade? If the edge-vs-R slope is flat, the ranking rule is picking noise inside the traded set and the ranking-target study (I-021) has little to gain; if it is steep, sizing or the cap by edge becomes a candidate (I-001 concentration sizing is the earlier relative).
* Also printed: the gap-to-next score for the rank-1 trade vs its result (the bot records it as p1 'gap').

## Part B - score reliability on the live trades (LOCAL, no trainer; needs Ahmed's OK for the data file)
Data: the live and shadow trades since JOURNAL_P1 went on, from the journal backups (predictions.csv / state.json: each closed signal carries p1 = ATR %, score margin to the threshold, rank, gap to the next candidate, same-direction count, BTC trend / breadth, futures and spot 24 h volume, basis). The review pack's journal_export (to 2026-12-09) has no p1 column, so the state.json backups are the source.
* Same bins as Part A (rank 1-5; edge bins with the SAME cut points as the walk-forward book, so live and walk-forward are on one axis). Per bin: live n, mean R, day-clustered SE, next to the walk-forward bin's number.
* Calibration: the slope of live R on the score margin, with the walk-forward slope next to it; reported with its SE and "underpowered" when the live n of a bin is below 15.
* Live-only caveats (printed): the live trades are the CURRENT plan with real slippage and fills (entry fills, stop-market slippage), so the level differs from the walk-forward book (Q-030: the cap rule also differs); only the SHAPE across bins is compared. Day-clustered SEs throughout (the live trades of one day are not independent).
* Output: a short note research/NOTE_EDGE_STRATA_<date>.md; no ledger verdict.

## What it needs
Part A: a small `edgestrata.py` (report-only, `MONTHLY_EDGESTRATA`, default off) in the combined run; tests on synthetic books. Part B: a local script reading the backups; no code in the trainer. Neither touches the bot.
