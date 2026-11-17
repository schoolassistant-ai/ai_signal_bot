# T2.0 - Exit potential (oracle upper bound)   (2026-11-17, futures-trainer volume, `JOB_MODE=exits`, code exit_research.py / train_futures.py stage G)

## Pre-registered criteria (PROGRESS.md "T2.0 / T2.1 - EXIT RULES RESEARCH: PRE-REGISTRATION", FROZEN 2026-11-17)
- T2.0 potential: per baseline (plan CURRENT, plan TP1) the ORACLE best-exit-hour uplift (per taken trade, the best R over closing at the open of any later bar incl. the label cost and one extra taker side, minus the baseline R) = an UPPER BOUND; where R is lost (SL exits that had been >= +1R first).
- STOP: oracle uplift < +0.03 R/trade for BOTH baselines -> NEEDS DECISION, run nothing else.

## Data / protocol
T1.1 full build on the futures-trainer volume, T1.1d walk-forward unchanged (train_q95, 365 d min train, 91 d folds, thr = 95th percentile of the TRAIN predictions, purge >= 48 h), tier vol24 >= 10M$, portfolio cap 5, one position per coin, risk 0.25 %. 6,336,189 walk-forward rows, 8 folds, 237,495 tier signals.

## Integrity checks (verbatim from the job log)
```
INTEGRITY 2 (control): taken n 2320 (T1.1d 2320), mean +0.137 (+0.137), maxDD -9.3 % (-9.3 %) -> OK
INTEGRITY 2b (portfolio code): exit_research.portfolio == wf_futures.simulate_portfolio on the 237495 tier signals with the label holds -> OK
INTEGRITY 1 (label plan): 237495 signals re-simulated (0 skipped: data end / no ATR / no file), 100.00 % identical (<= 1e-4 R), worst |diff| 0.0000 R -> OK
INTEGRITY 3 (never-firing rule == baseline, R/hold/ehold/fired/path, every taken trade of both plans): 5397 checks, 0 differences -> OK
```

## Result (verbatim)
```
T2.0 CURRENT: baseline mean R +0.118 | ORACLE best-exit-hour uplift +0.846 R/trade (upper bound, exit cost included) | SL exits 1101/2081, of those 10 % had been >= +1R before the stop
T2.0 TP1: baseline mean R +0.053 | ORACLE best-exit-hour uplift +0.467 R/trade (upper bound, exit cost included) | SL exits 1427/3316, of those 0 % had been >= +1R before the stop
T2.0 passes (an uplift >= +0.03 R exists for at least one baseline); T2.1 follows.
```
| baseline | taken trades | baseline mean R | oracle uplift | SL exits | of those >= +1R before the stop |
|---|---|---|---|---|---|
| CURRENT | 2081 | +0.118 | +0.846 R | 1101 / 2081 | 10 % |
| TP1 | 3316 | +0.053 | +0.467 R | 1427 / 3316 | 0 % |

Verdict: criterion met (uplift far above +0.03 R for both baselines) - T2.1 was run. The oracle uses the future (it picks the best exit hour after seeing the path): it is an upper bound on what a perfect exit decision could add, not something a rule can capture (see RESULTS_T2_1.md: none of the tested exit rules did). Where R is lost: under CURRENT 10 % of the SL exits had been >= +1R before the stop (winners reverting); under TP1 none (the 1R target is taken first).

## Caveats
Oracle = upper bound by construction; same-entries comparison; normal-approximation p-values; the row-availability caveat for a1/a2 is in RESULTS_T2_1.md.
