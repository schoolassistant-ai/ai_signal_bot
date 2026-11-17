# T2.1 - Exit rules and exposure rules   (2026-11-17, same run as RESULTS_T2_0.md)

## Pre-registered criteria (PROGRESS.md, FROZEN 2026-11-17 with Ahmed's c1/c2 change)
Exit rules a1 (opposite-side score over its fold threshold), a2 (own-side prediction < 0), b1..b6 (BTC shock: w in {1,3} h x k in {2,3,4} x ATR14(BTC)), each vs BOTH plans on the same entries, Holm over the 10 rules per baseline (alpha 0.05).
Improvement needs ALL of: mean diff >= +0.02 R/trade; |diff| >= 2 SE and Holm p < 0.05; MTM maxDD not worse by more than 1 point; positive diff in >= 4 of 5 half-years; not negative on long or short; trades/month not reduced by more than 20 %. Else "no evidence".
Exposure rules c1 (same-direction cap 3) and c2 (4th/5th same-direction position at HALF size): (c-i) mean R/trade not worse by more than 0.01 R; (c-ii) MTM maxDD better by >= 2 points and the bootstrap median agrees; (c-iii) Calmar better; (c-iv) compounded return positive in >= 4 of 5 half-years; (c-v) no trade-count limit.
d (reverse): report only. Costs: label cost in every R; an early market exit pays one extra taker side 0.0004; plan legs get no maker rebate.

## Walk-forward (verbatim)
```
  fold 1/8 train 640143 test 617869 signals 40214 thr L 0.298 S 0.426
  fold 2/8 train 846602 test 566644 signals 54890 thr L 0.317 S 0.455
  fold 3/8 train 1034363 test 608142 signals 44044 thr L 0.316 S 0.437
  fold 4/8 train 1237038 test 631330 signals 40601 thr L 0.260 S 0.331
  fold 5/8 train 1448344 test 520811 signals 87729 thr L 0.238 S 0.312
  fold 6/8 train 1623401 test 448471 signals 27534 thr L 0.187 S 0.273
  fold 7/8 train 1771912 test 393506 signals 21710 thr L 0.169 S 0.248
  study: 237495 of 237495 signals simulated (0 dropped: data end within 48 bars / no ATR)
```

## Results (verbatim from the job log; columns: rule, n, mean R of the rule, paired diff vs baseline, SE of the diff, t, Holm-adjusted p, share of trades the rule fired on, mean diff on those, MTM maxDD)
### Baseline CURRENT
```
== baseline CURRENT: n 2081, mean R +0.118 (SE 0.031), win 44 %, PF 1.21, return +82.3 %, maxDD -13.6 %, MTM maxDD -14.2 %, 87.0 trades/month
rule  n    meanR   diff   SE    t     Holm-p  fired  fired-diff  MTM-dd  verdict
a1   2081 +0.118 +0.001 0.003 +0.2 1.000   1.9 % +0.030   -14.3 %  no evidence
a2   2081 +0.079 -0.039 0.014 -2.8 0.044  34.2 % -0.114   -12.9 %  no evidence
b1   2081 +0.106 -0.012 0.007 -1.8 0.378  10.7 % -0.114   -15.5 %  no evidence
b2   2081 +0.110 -0.008 0.003 -2.3 0.138   2.4 % -0.326   -14.1 %  no evidence
b3   2081 +0.117 -0.001 0.001 -1.6 0.422   0.2 % -0.495   -14.2 %  no evidence
b4   2081 +0.058 -0.060 0.015 -4.1 0.000  34.2 % -0.175   -12.2 %  no evidence
b5   2081 +0.098 -0.020 0.008 -2.6 0.071  12.1 % -0.164   -16.6 %  no evidence
b6   2081 +0.103 -0.015 0.005 -3.1 0.018   3.7 % -0.408   -15.3 %  no evidence
c1   1406 +0.092 -0.026 0.048 -0.5 1.000   -   -         -8.9 %  fails c-i,c-iii | Calmar 4.13 vs 5.78 | MTM maxDD diff +5.3 pt, bootstrap maxDD diff median +2.5 [-1.8, +7.5] pt
c2   2081 +0.118 +0.000 0.000 +0.0 1.000   -   -         -8.7 %  IMPROVEMENT | Calmar 6.33 vs 5.78 | MTM maxDD diff +5.6 pt, bootstrap maxDD diff median +2.9 [+0.7, +6.6] pt
a1 restricted to trades with a row on every open hour: 2013 of 2081 trades, paired diff +0.001 (SE 0.003, t +0.2) vs +0.001 on all (verdicts must agree; if not, the filter matters)
a2 restricted to trades with a row on every open hour: 2013 of 2081 trades, paired diff -0.038 (SE 0.014, t -2.7) vs -0.039 on all (verdicts must agree; if not, the filter matters)
d (reverse, REPORT ONLY, no test): on the 39 trades a1 closed: held to the plan +0.857 R | closed by a1 +0.888 R | closed and reversed (exit + the opposite trade under the same plan) +0.964 R (the reversed leg runs beyond the original 48 h)
```
### Baseline TP1
```
== baseline TP1: n 3316, mean R +0.053 (SE 0.017), win 55 %, PF 1.12, return +53.5 %, maxDD -11.5 %, MTM maxDD -11.6 %, 138.6 trades/month
rule  n    meanR   diff   SE    t     Holm-p  fired  fired-diff  MTM-dd  verdict
a1   3316 +0.053 -0.000 0.001 -0.1 1.000   0.5 % -0.024   -11.6 %  no evidence
a2   3316 +0.037 -0.016 0.006 -2.7 0.058  15.8 % -0.099   -15.7 %  no evidence
b1   3316 +0.049 -0.004 0.003 -1.5 0.867   4.1 % -0.100   -11.5 %  no evidence
b2   3316 +0.053 -0.000 0.001 -0.1 1.000   0.9 % -0.008   -11.6 %  no evidence
b3   3316 +0.053 +0.000 0.000 +0.0 1.000   0.0 % +nan   -11.6 %  no evidence
b4   3316 +0.029 -0.024 0.007 -3.6 0.003  19.7 % -0.123   -16.0 %  no evidence
b5   3316 +0.045 -0.008 0.004 -2.1 0.224   5.8 % -0.136   -12.8 %  no evidence
b6   3316 +0.046 -0.007 0.002 -3.3 0.010   1.5 % -0.455   -13.3 %  no evidence
c1   2227 +0.045 -0.008 0.027 -0.3 1.000   -   -         -7.4 %  fails c-iii | Calmar 3.75 vs 4.60 | MTM maxDD diff +4.2 pt, bootstrap maxDD diff median +2.8 [-1.7, +8.1] pt
c2   3316 +0.053 +0.000 0.000 +0.0 1.000   -   -         -6.9 %  IMPROVEMENT | Calmar 5.35 vs 4.60 | MTM maxDD diff +4.7 pt, bootstrap maxDD diff median +3.7 [+1.4, +8.0] pt
a1 restricted to trades with a row on every open hour: 3253 of 3316 trades, paired diff -0.000 (SE 0.001, t -0.1) vs -0.000 on all (verdicts must agree; if not, the filter matters)
a2 restricted to trades with a row on every open hour: 3253 of 3316 trades, paired diff -0.017 (SE 0.006, t -2.9) vs -0.016 on all (verdicts must agree; if not, the filter matters)
d (reverse, REPORT ONLY, no test): on the 18 trades a1 closed: held to the plan +0.069 R | closed by a1 +0.045 R | closed and reversed (exit + the opposite trade under the same plan) -0.025 R (the reversed leg runs beyond the original 48 h)
```

## Reading (against the frozen criteria)
- a1: no evidence (diff +0.001, fires on 1.9 % / 0.5 % of trades). a2: diff -0.039 (CURRENT, t -2.8, Holm p 0.044) and -0.016 (TP1, t -2.7, Holm p 0.058): worse, significant after Holm only under CURRENT.
- b1-b6: no evidence; b4 (w=3, k=2) diff -0.060 CURRENT (Holm p 0.000) / -0.024 TP1 (0.003) and b6 (w=3, k=4) -0.015 (0.018) / -0.007 (0.010) are significantly WORSE; b5 CURRENT Holm p 0.071; b3 almost never fires.
- c1 (cap 3): FAILS - CURRENT: c-i and c-iii (mean R -0.026, Calmar 4.13 vs 5.78; MTM maxDD +5.3 pt but the bootstrap interval [-1.8, +7.5] includes 0); TP1: c-iii (Calmar 3.75 vs 4.60).
- c2 (half size for the 4th and 5th same-direction position): IMPROVEMENT against BOTH baselines. CURRENT: MTM maxDD -14.2 % -> -8.7 % (+5.6 pt), Calmar 6.33 vs 5.78, bootstrap maxDD-difference median +2.9 pt, 95 % interval [+0.7, +6.6]. TP1: MTM maxDD -11.6 % -> -6.9 % (+4.7 pt), Calmar 5.35 vs 4.60, bootstrap median +3.7 pt [+1.4, +8.0]. Mean R per trade is unchanged by construction.
- d (reverse, report only): CURRENT 39 trades a1 closed: held +0.857 R, closed by a1 +0.888 R, closed and reversed +0.964 R; TP1 18 trades: held +0.069, closed +0.045, reversed -0.025 (the reversed leg runs beyond the original 48 h). Tiny samples, no verdict.
- Baseline comparison on this futures backtest: CURRENT +0.118 R/trade (SE 0.031), +82.3 % return, MTM maxDD -14.2 %, Calmar 5.78, 87 trades/month; TP1 +0.053 R (SE 0.017), +53.5 %, MTM maxDD -11.6 %, Calmar 4.60, 138.6 trades/month. CURRENT beats TP1 on mean R, return and Calmar; TP1 has the shallower absolute drawdown.

## Verdict
Pre-registered criteria: exit rules a1, a2, b1-b6 NOT met (no evidence; a2, b4, b6 worse); c1 NOT met; c2 MET against both baselines. Follow-up: T2.2 - c2 in the live/testnet sizing behind a per-engine flag, default OFF.

## Caveats (verbatim)
a1/a2 availability: the per-hour re-score exists only on hours with a shard row (vol24 >= 5M$, no filled bar within [t-300, t+48], label horizon inside the data); a missing row = no decision. The row filter looks forward 48 bars, i.e. it is NOT strictly causal, and suppressing a decision removes harmful AND helpful exits: the direction of the bias is NOT established. On the taken trades 98.9 % of the open hours had a row (mean over trades).
c2 note: half-size positions do not change mean R per trade (R is size-agnostic), so its (c-i) difference is 0 by construction; c2 is judged on (c-ii)..(c-iv).
CAVEATS: normal approximation for p-values; same-entries comparison (a rule that exits earlier does not let another signal in); MTM = real bar-close paths; the maxDD bootstrap for c1/c2 is on the realised curve; early exits pay the extra 0.0004 taker side, the plan legs get no maker rebate.
Restricted re-run of a1/a2 on trades with a row on every open hour (2013 of 2081 / 3253 of 3316): same diffs as on all trades (+0.001 vs +0.001; -0.038 vs -0.039; -0.000 vs -0.000; -0.017 vs -0.016) - the row filter does not change the verdicts.
A backtest: live fills and slippage can differ.
