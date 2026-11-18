# B1 - SL management (s1-s5)   (2026-11-18, futures-trainer run, JOB_MODE=slmgmt, stage H)

## Pre-registered criteria
research/PREREG_B1_SL_MANAGEMENT.md, FROZEN 2026-11-18 (Ahmed approved all 6 decisions + the optimistic tie bracket, report only). Verdicts use the PESSIMISTIC same-bar rule. IMPROVEMENT needs ALL of: mean diff >= +0.02 R/trade; |diff| >= 2 SE and Holm p < 0.05 (5 strategies per baseline); MTM maxDD not worse by more than 1 point; positive diff in >= 4 of 5 half-years; not negative on long or short; own-portfolio trades/month not reduced by more than 20 %. RISK REDUCTION: mean diff >= -0.01 R, MTM maxDD better by >= 2 pt with the bootstrap median agreeing, Calmar better, compounded return positive in >= 4 of 5 half-years.

## How this file was made
Every line below is copied verbatim from the Railway JSON export (research/logs/b1_slmgmt_railway.json). Lines with the same timestamp were out of order in the export; they are placed by CONTENT. The only reordering: in the TP1 block the two lines `s3 vs CURRENT` and `s4 vs CURRENT` (which the export placed after the TP1 optimistic-bracket header and after the s2 line) are put between `s2 vs TP3` and `s5 vs TP2`, where the s3/s4 lines belong. The INTEGRITY 2 / 2b / 1 lines appear twice in the export (printed by the stage and again at the top of the report); they are shown once. Nothing is edited. Not in the log: the contents of slmgmt_results.json / slmgmt_report.txt beyond what the log printed; the plain CURRENT mean on the TP1 baseline's trade set (the s3/s4 SL-move effect lines give its difference to the strategy instead).

## Walk-forward and integrity (verbatim)
```
  fold 1/8 train 640143 test 617869 signals 40214 thr L 0.298 S 0.426
  fold 2/8 train 846602 test 566644 signals 54890 thr L 0.317 S 0.455
  fold 3/8 train 1034363 test 608142 signals 44044 thr L 0.316 S 0.437
  fold 4/8 train 1237038 test 631330 signals 40601 thr L 0.260 S 0.331
  fold 5/8 train 1448344 test 520811 signals 87729 thr L 0.238 S 0.312
  fold 6/8 train 1623401 test 448471 signals 27534 thr L 0.187 S 0.273
  fold 7/8 train 1771912 test 393506 signals 21710 thr L 0.169 S 0.248
  fold 8/8 train 1904554 test 408489 signals 25990 thr L 0.147 S 0.235
INTEGRITY 2 (control): taken n 2320 (T1.1d 2320), mean +0.137 (+0.137), maxDD -9.3 % (-9.3 %) -> OK
INTEGRITY 2b (portfolio code): exit_research.portfolio == wf_futures.simulate_portfolio on the 237495 tier signals with the label holds -> OK
INTEGRITY 1 (label plan): 237495 signals re-simulated (0 skipped: data end / no ATR / no file), 100.00 % identical (<= 1e-4 R), worst |diff| 0.0000 R -> OK
INTEGRITY 3 (no SL management == the T2.1 simulator, R/hold/ehold/fired/path, every taken trade of both baselines): 5397 checks, 0 differences -> OK
INTEGRITY 4 (a never-reached trigger == the plain plan == the T2.1 simulator on the same legs): 18660 checks, 0 differences -> OK
INTEGRITY 5 (invariants on every simulated trade, both tie rules: SL never moved away from profit, all legs/remainder accounted): 0 violations -> OK
INTEGRITY 3b (baselines reproduce RESULTS_T2_1): CURRENT: n 2081 (T2.1 2081), mean +0.118 (+0.118), MTM maxDD -14.2 % (-14.2 %) -> OK | TP1: n 3316 (T2.1 3316), mean +0.053 (+0.053), MTM maxDD -11.6 % (-11.6 %) -> OK
  study: 237495 of 237495 signals simulated (0 dropped: data end within 48 bars / no ATR)
```

## Results (verbatim; columns: id, n, mean R, paired diff vs baseline, SE of the diff, t, Holm p (5-test family per baseline), win %, MTM maxDD, Calmar, own-portfolio trades/month, share of trades the SL move changed, mean change on those, verdict)
### Baseline CURRENT
```
B1 SL-MANAGEMENT STUDY (pre-registered, research/PREREG_B1_SL_MANAGEMENT.md, frozen 2026-11-18): 237495 signals (tier >= 10M$; 0 dropped before it), 2081 taken under CURRENT / 3316 under TP1 (portfolio cap 5, one position per coin, risk 0.25 %); verdicts use the PESSIMISTIC same-bar rule, the optimistic variant is a bracket only
== baseline CURRENT: n 2081, mean R +0.118 (SE 0.031), win 44 %, PF 1.21, return +82.3 %, maxDD -13.6 %, MTM maxDD -14.2 %, Calmar 5.78, 87.0 trades/month
id  n    meanR   diff   SE    t     Holm-p  win%  MTM-dd   Calmar  own-tr/mo  changed  chg-diff  verdict
s1  2081 +0.043 -0.075 0.016 -4.8 0.000   55   -14.8 %   1.63   100.2    30.3 %  -0.193  no evidence
      s1 diff by half-year 2024H2:-0.091 2025H1:-0.037 2025H2:-0.115 2026H1:-0.060 2026H2:-0.085 | long:-0.066(n598) short:-0.079(n1483) | Calmar 1.63 vs 5.78, MTM maxDD diff -0.6 pt, bootstrap maxDD diff median -0.5 [-8.2, +4.8] pt | criteria nnYnnY risk-red nnnYY
s2  2081 +0.017 -0.101 0.017 -6.1 0.000   55   -18.9 %   0.45   105.5    38.6 %  -0.219  no evidence
      s2 diff by half-year 2024H2:-0.101 2025H1:-0.061 2025H2:-0.152 2026H1:-0.082 2026H2:-0.108 | long:-0.094(n598) short:-0.104(n1483) | Calmar 0.45 vs 5.78, MTM maxDD diff -4.7 pt, bootstrap maxDD diff median -2.3 [-13.7, +3.6] pt | criteria nnnnnY risk-red nnnYY
s3  2081 +0.030 -0.088 0.016 -5.6 0.000   30   -18.5 %   0.86   100.2    30.3 %  -0.290  no evidence
      s3 diff by half-year 2024H2:-0.108 2025H1:-0.038 2025H2:-0.125 2026H1:-0.078 2026H2:-0.108 | long:-0.086(n598) short:-0.088(n1483) | Calmar 0.86 vs 5.78, MTM maxDD diff -4.2 pt, bootstrap maxDD diff median -3.3 [-13.6, +2.1] pt | criteria nnnnnY risk-red nnnYY
s4  2081 -0.009 -0.127 0.017 -7.7 0.000   30   -24.3 %  -0.22   105.5    38.6 %  -0.328  no evidence
      s4 diff by half-year 2024H2:-0.123 2025H1:-0.074 2025H2:-0.180 2026H1:-0.112 2026H2:-0.143 | long:-0.129(n598) short:-0.126(n1483) | Calmar -0.22 vs 5.78, MTM maxDD diff -10.1 pt, bootstrap maxDD diff median -7.8 [-22.3, +0.5] pt | criteria nnnnnY risk-red nnnYY
s5  2081 +0.050 -0.068 0.017 -3.9 0.000   56   -12.4 %   2.33   110.3    25.7 %  -0.168  no evidence
      s5 diff by half-year 2024H2:-0.056 2025H1:-0.044 2025H2:-0.111 2026H1:-0.050 2026H2:-0.068 | long:-0.059(n598) short:-0.071(n1483) | Calmar 2.33 vs 5.78, MTM maxDD diff +1.9 pt, bootstrap maxDD diff median +1.0 [-5.4, +7.0] pt | criteria nnYnnY risk-red nnnYY
OPTIMISTIC tie bracket (moved SL only from the next bar; REPORT ONLY, no verdict):  id  meanR   diff   MTM-dd   Calmar   | pessimistic meanR / MTM-dd / Calmar
  s1  +0.091 -0.027   -11.8 %   5.03   | +0.043 / -14.8 % / 1.63
  s2  +0.091 -0.026   -11.6 %   5.13   | +0.017 / -18.9 % / 0.45
  s3  +0.103 -0.015   -12.5 %   5.51   | +0.030 / -18.5 % / 0.86
  s4  +0.103 -0.015   -12.2 %   5.66   | -0.009 / -24.3 % / -0.22
  s5  +0.086 -0.032   -10.4 %   5.30   | +0.050 / -12.4 % / 2.33
REFERENCE plain plans (descriptive, not tested):  plan  meanR   diff-vs-baseline  MTM-dd   Calmar
  TP2   +0.093 -0.025   -10.9 %   5.63
  TP3   +0.101 -0.016   -13.0 %   5.22
SL-MOVE EFFECT (strategy minus its own plain plan, paired, descriptive):
  s1 vs TP3: -0.059 R/trade (SE 0.010, t -5.6); the move was triggered on 53.8 % of trades, on the ENTRY BAR (bar 1) on 2.8 % (pessimistic rule: the rest is stopped at entry in that same bar); 631 exits by the moved SL, 48 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
  s2 vs TP3: -0.084 R/trade (SE 0.011, t -7.7); the move was triggered on 53.8 % of trades, on the ENTRY BAR (bar 1) on 2.8 % (pessimistic rule: the rest is stopped at entry in that same bar); 805 exits by the moved SL, 152 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
  s3 vs CURRENT: -0.088 R/trade (SE 0.016, t -5.6); the move was triggered on 53.8 % of trades, on the ENTRY BAR (bar 1) on 2.8 % (pessimistic rule: the rest is stopped at entry in that same bar); 631 exits by the moved SL, 48 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
  s4 vs CURRENT: -0.127 R/trade (SE 0.017, t -7.7); the move was triggered on 53.8 % of trades, on the ENTRY BAR (bar 1) on 2.8 % (pessimistic rule: the rest is stopped at entry in that same bar); 805 exits by the moved SL, 152 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
  s5 vs TP2: -0.043 R/trade (SE 0.007, t -5.9); the move was triggered on 53.8 % of trades, on the ENTRY BAR (bar 1) on 2.8 % (pessimistic rule: the rest is stopped at entry in that same bar); 535 exits by the moved SL, 48 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
OWN-PORTFOLIO re-run (each strategy with its own holds; descriptive + criterion vi):  id  n  trades/month  meanR  return  maxDD
  s1  2397  100.2  +0.062  +44.0 %  -10.4 %  (baseline CURRENT: 87.0/month)
  s2  2523  105.5  +0.028  +18.2 %  -10.5 %  (baseline CURRENT: 87.0/month)
  s3  2397  100.2  +0.053  +36.1 %  -11.9 %  (baseline CURRENT: 87.0/month)
  s4  2523  105.5  +0.004  +1.5 %  -17.4 %  (baseline CURRENT: 87.0/month)
  s5  2638  110.3  +0.054  +41.2 %  -10.3 %  (baseline CURRENT: 87.0/month)
```
### Baseline TP1
```
== baseline TP1: n 3316, mean R +0.053 (SE 0.017), win 55 %, PF 1.12, return +53.5 %, maxDD -11.5 %, MTM maxDD -11.6 %, Calmar 4.60, 138.6 trades/month
id  n    meanR   diff   SE    t     Holm-p  win%  MTM-dd   Calmar  own-tr/mo  changed  chg-diff  verdict
s1  3316 +0.024 -0.029 0.009 -3.2 0.003   55   -23.4 %   0.89   100.2    30.6 %  -0.202  no evidence
      s1 diff by half-year 2024H2:-0.034 2025H1:+0.000 2025H2:-0.039 2026H1:-0.043 2026H2:-0.022 | long:-0.050(n957) short:-0.020(n2359) | Calmar 0.89 vs 4.60, MTM maxDD diff -11.8 pt, bootstrap maxDD diff median -7.5 [-19.7, -1.8] pt | criteria nnnnnn risk-red nnnnY
s2  3316 -0.000 -0.053 0.008 -6.7 0.000   55   -29.4 %  -0.05   105.5    38.4 %  -0.226  no evidence
      s2 diff by half-year 2024H2:-0.049 2025H1:-0.028 2025H2:-0.067 2026H1:-0.064 2026H2:-0.049 | long:-0.073(n957) short:-0.045(n2359) | Calmar -0.05 vs 4.60, MTM maxDD diff -17.8 pt, bootstrap maxDD diff median -11.7 [-26.7, -3.1] pt | criteria nnnnnn risk-red nnnnY
s3  3316 +0.010 -0.043 0.013 -3.2 0.003   29   -31.0 %   0.23   100.2    30.6 %  -0.304  no evidence
      s3 diff by half-year 2024H2:-0.052 2025H1:+0.001 2025H2:-0.058 2026H1:-0.065 2026H2:-0.033 | long:-0.075(n957) short:-0.030(n2359) | Calmar 0.23 vs 4.60, MTM maxDD diff -19.4 pt, bootstrap maxDD diff median -13.2 [-30.4, -4.2] pt | criteria nnnnnn risk-red nnnnY
s4  3316 -0.027 -0.080 0.012 -6.7 0.000   29   -42.2 %  -0.50   105.5    38.4 %  -0.339  no evidence
      s4 diff by half-year 2024H2:-0.074 2025H1:-0.042 2025H2:-0.100 2026H1:-0.095 2026H2:-0.073 | long:-0.109(n957) short:-0.068(n2359) | Calmar -0.50 vs 4.60, MTM maxDD diff -30.6 pt, bootstrap maxDD diff median -21.6 [-40.5, -7.1] pt | criteria nnnnnn risk-red nnnnY
s5  3316 +0.033 -0.020 0.006 -3.2 0.003   55   -18.1 %   1.66   110.3    25.6 %  -0.176  no evidence
      s5 diff by half-year 2024H2:-0.002 2025H1:-0.001 2025H2:-0.030 2026H1:-0.028 2026H2:-0.021 | long:-0.035(n957) short:-0.014(n2359) | Calmar 1.66 vs 4.60, MTM maxDD diff -6.5 pt, bootstrap maxDD diff median -4.1 [-12.5, -0.7] pt | criteria nnnnnn risk-red nnnYY
OPTIMISTIC tie bracket (moved SL only from the next bar; REPORT ONLY, no verdict):  id  meanR   diff   MTM-dd   Calmar   | pessimistic meanR / MTM-dd / Calmar
  s1  +0.077 +0.024   -16.0 %   5.41   | +0.024 / -23.4 % / 0.89
  s2  +0.079 +0.026   -15.2 %   5.88   | -0.000 / -29.4 % / -0.05
  s3  +0.088 +0.036   -18.6 %   5.65   | +0.010 / -31.0 % / 0.23
  s4  +0.091 +0.038   -17.2 %   6.39   | -0.027 / -42.2 % / -0.50
  s5  +0.072 +0.019   -13.0 %   6.14   | +0.033 / -18.1 % / 1.66
REFERENCE plain plans (descriptive, not tested):  plan  meanR   diff-vs-baseline  MTM-dd   Calmar
  TP2   +0.078 +0.025   -15.1 %   5.86
  TP3   +0.086 +0.033   -19.8 %   5.12
SL-MOVE EFFECT (strategy minus its own plain plan, paired, descriptive):
  s1 vs TP3: -0.062 R/trade (SE 0.008, t -7.4); the move was triggered on 52.8 % of trades, on the ENTRY BAR (bar 1) on 2.9 % (pessimistic rule: the rest is stopped at entry in that same bar); 1015 exits by the moved SL, 77 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
  s2 vs TP3: -0.087 R/trade (SE 0.009, t -9.8); the move was triggered on 52.8 % of trades, on the ENTRY BAR (bar 1) on 2.9 % (pessimistic rule: the rest is stopped at entry in that same bar); 1273 exits by the moved SL, 243 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
  s3 vs CURRENT: -0.093 R/trade (SE 0.012, t -7.4); the move was triggered on 52.8 % of trades, on the ENTRY BAR (bar 1) on 2.9 % (pessimistic rule: the rest is stopped at entry in that same bar); 1015 exits by the moved SL, 77 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
  s4 vs CURRENT: -0.130 R/trade (SE 0.013, t -9.8); the move was triggered on 52.8 % of trades, on the ENTRY BAR (bar 1) on 2.9 % (pessimistic rule: the rest is stopped at entry in that same bar); 1273 exits by the moved SL, 243 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
  s5 vs TP2: -0.045 R/trade (SE 0.006, t -7.7); the move was triggered on 52.8 % of trades, on the ENTRY BAR (bar 1) on 2.9 % (pessimistic rule: the rest is stopped at entry in that same bar); 849 exits by the moved SL, 77 of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level
OWN-PORTFOLIO re-run (each strategy with its own holds; descriptive + criterion vi):  id  n  trades/month  meanR  return  maxDD
  s1  2397  100.2  +0.062  +44.0 %  -10.4 %  (baseline TP1: 138.6/month)
  s2  2523  105.5  +0.028  +18.2 %  -10.5 %  (baseline TP1: 138.6/month)
  s3  2397  100.2  +0.053  +36.1 %  -11.9 %  (baseline TP1: 138.6/month)
  s4  2523  105.5  +0.004  +1.5 %  -17.4 %  (baseline TP1: 138.6/month)
  s5  2638  110.3  +0.054  +41.2 %  -10.3 %  (baseline TP1: 138.6/month)
```
### Holm over all 10 tests and caveats
```
Holm over ALL 10 tests (information only; verdicts use the 5-test family per baseline): CURRENT/s1 0.000, CURRENT/s2 0.000, CURRENT/s3 0.000, CURRENT/s4 0.000, CURRENT/s5 0.000, TP1/s1 0.003, TP1/s2 0.000, TP1/s3 0.003, TP1/s4 0.000, TP1/s5 0.003
CAVEATS: normal approximation for p-values; same-entries comparison on the baseline's taken set (a strategy with other hold times does not change who is taken; see the own-portfolio re-run); MTM = real bar-close paths; the maxDD bootstrap is on the realised curve (7-day blocks, 2000 resamples, seed 20261117); the moved stop is a stop-market, its slippage is NOT modelled; plan legs get no maker rebate; the pessimistic tie rule assumes the bar went to the target first and then back to the moved SL; a backtest: live fills can differ.
```

## Reading (against the frozen criteria)
- Integrity 1, 2, 2b, 3, 3b, 4, 5: all OK (5397 baseline checks and 18660 plain-plan checks, 0 differences; the baselines reproduce RESULTS_T2_1: CURRENT n 2081 +0.118 MTM -14.2 %, TP1 n 3316 +0.053 MTM -11.6 %).
- Every strategy s1-s5 is WORSE than both baselines on mean R, on both long and short, and in 48 of the 50 half-year cells (strategy x baseline x half-year); the other two are s1 and s3 vs TP1 in 2025H1 (+0.000 / +0.001, not meaningful). Holm p <= 0.003 for all 10 tests (the Holm over 10 gives the same). Verdict: **no evidence of improvement for s1-s5 under both baselines**.
- RISK REDUCTION is not met by any strategy: r-i fails everywhere (diff -0.020 ... -0.127 R, the limit is -0.01); the best MTM maxDD change is s5 vs CURRENT +1.9 pt (< 2 pt, bootstrap median +1.0 pt); against TP1 every strategy has a DEEPER MTM maxDD (-6.5 ... -30.6 pt).
- Optimistic bracket (report only): never beats CURRENT (diff -0.015 ... -0.032); against TP1 it is +0.019 ... +0.038, which is about the plain TP2 (+0.025) / TP3 (+0.033) plans' own gain (s1 +0.077 vs TP3 +0.086, s2 +0.079 vs TP3 +0.086, s5 +0.072 vs TP2 +0.078): slightly BELOW the plain plan each time, i.e. the gain comes from holding longer, not from the move.
- SL-move effect (strategy minus its own plain plan, pessimistic): -0.043 ... -0.130 R/trade (t -5.6 ... -9.8); the move triggers on 53.8 % (CURRENT set) / 52.8 % (TP1 set) of trades, on the entry bar on 2.8-2.9 %; 48-243 moved-SL exits filled at the bar open.
- Own-portfolio re-run (independent of the baseline): s1-s5 trade 100-110 per month (more than CURRENT's 87.0, fewer than TP1's 138.6); their own-portfolio mean R +0.004 ... +0.062.

## Verdict
Pre-registered criteria: IMPROVEMENT not met by any of s1-s5 under either baseline; RISK REDUCTION not met by any. **Decision: keep the fixed SL (no SL move), no bot change. B1 closed.**

## Plain-language summary
1. Moving the SL toward profit costs 0.04-0.13 R per trade versus the same plan with a fixed SL (significant, t -5.6 to -9.8).
2. The move triggers on about 53 % of trades, and over half of those are then stopped at the moved SL (s1/s3: 631 of ~1120 under CURRENT).
3. Even the optimistic bracket (moved SL only from the next bar) never beats CURRENT.
4. Against TP1 the optimistic gains are about the size of the plain TP2/TP3 plans (slightly below them): the gain comes from holding longer, not from the SL move.
5. No drawdown benefit either: the maxDD is deeper than TP1's in every case and at best 1.9 pt better than CURRENT's (s5, below the 2-point bar).

## Caveats
As printed in the log (CAVEATS line above). The pessimistic tie rule is deliberately harsh; the optimistic bracket shows the verdict does not depend on it for the CURRENT baseline. A backtest: live fills and slippage can differ.
