# T2.0 - Exit potential (oracle upper bound)   (2026-11-17, run on the futures-trainer volume at 10:44 UTC, code: exit_research.py / train_futures.py stage G, `JOB_MODE=exits`)

## Pre-registered criteria (copied from PROGRESS.md, "T2.0 / T2.1 - EXIT RULES RESEARCH: PRE-REGISTRATION", FROZEN 2026-11-17)
- T2.0 potential: per baseline (plan CURRENT, plan TP1) the ORACLE best-exit-hour uplift (for each taken trade, the best R over closing at the open of any later bar, incl. the label cost and one extra taker side, vs the baseline R) = an UPPER BOUND.
- STOP condition: oracle uplift < +0.03 R/trade for BOTH baselines -> NEEDS DECISION, run nothing else.

## Data / protocol
The T1.1 full build on the futures-trainer volume, the T1.1d walk-forward unchanged (train_q95, 365 d minimum train, quarterly folds, thr = 95th percentile of the TRAIN predictions, purge >= 48 h), tier vol24 >= 10M$, portfolio cap 5, one position per coin, risk 0.25 %.
Integrity gates (all reported OK by the job, per Ahmed 2026-11-17): control reproduces T1.1d (n=2320, +0.137, maxDD -9.3 %), the study portfolio equals the walk-forward portfolio (2b), the simulator reproduces the walk-forward labels on every signal (1), a never-firing rule equals its baseline on every taken trade (3).

## Result
| baseline | oracle uplift (R/trade) | vs the STOP threshold |
|---|---|---|
| CURRENT | +0.846 | far above +0.03 |
| TP1 | +0.467 | far above +0.03 |

Verdict: criterion met - the STOP did not trigger, T2.1 was run. The oracle is an upper bound that uses the future (it picks the best exit hour AFTER seeing the path); it says only that a perfect exit decision would be worth a lot, not that any realisable rule can capture it (see RESULTS_T2_1.md: none of the tested exit rules did).

## Not transcribed yet
The SL-exit decomposition lines ("SL exits n/N, x % had been >= +1R before the stop") and the per-baseline mean R of the oracle were printed in the job log but were not part of the summary I received; they will be added from `exits_report.txt` when Ahmed pastes it. No number in this file was estimated.

## Caveats
Oracle = upper bound by construction; same-entries comparison (a rule that exits earlier does not let another signal in); normal-approximation p-values; see RESULTS_T2_1.md for the row-filter caveat that affects a1/a2.
