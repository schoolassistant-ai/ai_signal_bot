# T2.1 - Exit rules and exposure rules   (2026-11-17, same run as RESULTS_T2_0.md)

## Pre-registered criteria (PROGRESS.md "T2.0 / T2.1 - EXIT RULES RESEARCH: PRE-REGISTRATION", FROZEN 2026-11-17 with Ahmed's c1/c2 change)
Exit rules a1 (opposite-side score over its threshold), a2 (own-side prediction < 0), b1..b6 (BTC shock: window w in {1,3} h x k in {2,3,4} ATR14(BTC)), each tested separately against BOTH plans CURRENT and TP1 on the same entries, Holm over 10 rules per baseline (alpha 0.05):
an improvement needs ALL of: mean diff >= +0.02 R/trade; |diff| >= 2 SE and Holm p < 0.05; MTM maxDD not worse by more than 1 point; positive diff in >= 4 of 5 half-years; not negative on long or short; trades/month not reduced by more than 20 %. Anything else = "no evidence".
Exposure rules c1 (same-direction cap 3) and c2 (4th/5th same-direction position at HALF size): mean R/trade not worse by more than 0.01 R; MTM maxDD better by >= 2 points (and the bootstrap median agrees); Calmar better; compounded return positive in >= 4 of 5 half-years; no trade-count limit.
d (reverse): report only. Costs: label cost in every R; an early market exit pays one extra taker side 0.0004.

## Results (as reported by the job; per-rule tables to be added from exits_report.txt)
| rule | verdict (both baselines) |
|---|---|
| a1 re-score exit (opposite side) | no evidence |
| a2 own-side < 0 | no evidence, significantly WORSE |
| b1, b2, b3, b5 (BTC shock) | no evidence |
| b4, b6 (BTC shock, w = 3 h) | no evidence, significantly WORSE |
| c1 same-direction cap 3 | fails |
| c2 half size for the 4th and 5th same-direction position | IMPROVEMENT on BOTH baselines |
| d reverse | report only (no verdict) |

c2 (the only rule that passed):
| baseline | MTM maxDD without c2 | MTM maxDD with c2 | other |
|---|---|---|---|
| CURRENT | -14.2 % | -8.7 % | bootstrap CI of the maxDD difference excludes 0; Calmar better |
| TP1 | -11.6 % | -6.9 % | bootstrap CI of the maxDD difference excludes 0; Calmar better |
c2 does not change mean R per trade by construction (R is size-agnostic); its value is the lower drawdown.

Baseline comparison under this futures backtest (same entries, same period):
| plan | mean R/trade | total return | Calmar | maxDD |
|---|---|---|---|---|
| CURRENT | +0.118 | +82 % | 5.78 | -14.2 % |
| TP1 | +0.053 | +54 % | 4.60 | -11.6 % |
CURRENT beats TP1 on return, Calmar and mean R; TP1 has the shallower drawdown in absolute terms.

## Verdict
Pre-registered criteria: exit rules a1/a2/b1-b6 NOT met (no evidence, three significantly worse); c1 NOT met; c2 MET against both baselines. Reading: once the entries are fixed, closing trades early on a re-score or a BTC shock does not help (a2, b4, b6 hurt); limiting concentration helps the drawdown. Follow-up task: T2.2 - c2 in the live/testnet sizing behind a flag (default OFF).

## Not transcribed yet
Per-rule n, mean R, SE, diff, t, Holm p, fired share, half-year and long/short splits, the c1 numbers, the a1/a2 restricted-availability lines, the (d) reverse numbers and the exact c2 Calmar/bootstrap interval were in the job log and are not in the summary I received. They will be added verbatim from `exits_report.txt`; nothing here is estimated.

## Caveats
- a1/a2 can only decide on hours that have a shard row (vol24 >= 5M$, no filled bar within [t-300, t+48], horizon inside the data): not strictly causal, direction of the bias NOT established; the report's restricted re-run (trades with a row on every open hour) is the robustness check.
- Same-entries comparison: a rule that exits earlier does not let another signal in (c1 is the only rule that changes the set, compared unpaired).
- c2 mean-R difference is 0 by construction; it is judged on drawdown, Calmar and half-year positivity.
- Normal approximation for p-values; maxDD bootstrap for c1/c2 on the realised curve (7-day blocks, 2000 resamples, seed 20261117).
- A backtest: the live/testnet SL, fills and slippage can differ; c2 goes live only behind a default-OFF flag (T2.2) and through the normal gates.
