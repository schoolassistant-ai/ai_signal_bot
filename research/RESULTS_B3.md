# B3 - Concentration control for regime-timing models (h1 / h2 / h3)   (2026-11-19, futures-trainer run, JOB_MODE=conc, stage K)

## Pre-registered criteria
research/PREREG_B3_CONCENTRATION.md, FROZEN 2026-11-19 (freeze commit 0499472; X = 25 % fixed from the sigdump run; h4 dropped; N = 2). Rules: h1 at most 2 new same-direction entries per signal hour; h2 the 3rd and later same-direction entries of an hour at half size; h3 in a burst hour (same-side share >= 25 % of the eligible coins, >= 10 eligible) only the best signal of the bursting side. Verdict: RISK REDUCTION needs (c-i) mean R not worse by more than 0.01 R, (c-ii) MTM maxDD better by >= 2 pt AND the bootstrap median also >= 2 pt, (c-iii) Calmar better, (c-iv) compounded return positive in >= 4 of 5 half-years, (c-v) no trade-count limit; a rule is recommended over c2 only if it is also >= 1 pt better than c2's own MTM maxDD with the bootstrap median agreeing and Calmar not lower; otherwise "c2 stays". Holm family of 3 per baseline; fewer than 40 changed trades (h3: burst hours) = underpowered.

## How this file was made
Every line below is copied verbatim from the Railway JSON export (research/logs/b3_conc_railway.json). Lines with the same timestamp were out of order in the export; they are placed by CONTENT: the SECONDARY header line and the `live setup` row (which the export placed after the `+ h1 / + h2 / + h3` rows) come first, then the three rules, then the note. The INTEGRITY 2 / 4 / 2b / 4b / 1 lines appear twice in the export and are shown once. Nothing is edited. Not in the log: the run's total seconds and peak memory (it started 08:05:37 and finished 08:11:18, about 5.7 minutes including the secondary), the contents of conc_results.json beyond what was printed.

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
INTEGRITY 4 (the sigdump table reproduces the dump: 17472 hours (dump 17472), hours with MORE than 25 % same side 9.92 % (dump 9.9 %), 2320 portfolio entries (control taken n 2320); the study's rule uses >= 25 %: 1740 burst hours) -> OK
INTEGRITY 4b (same entries PER HOUR and side: the study's label-plan portfolio == the dump table) -> OK
INTEGRITY 2b (portfolio code): exit_research.portfolio == wf_futures.simulate_portfolio on the 237495 tier signals with the label holds -> OK
INTEGRITY 1 (label plan): 237495 signals re-simulated (0 skipped: data end / no ATR / no file), 100.00 % identical (<= 1e-4 R), worst |diff| 0.0000 R -> OK
  study: 237495 of 237495 signals simulated (0 dropped: data end within 48 bars / no ATR)
INTEGRITY 3 (empty rule == baseline: no cap / nothing disallowed / half beyond 5; both plans): 0 differences -> OK
B3 CONCENTRATION STUDY (pre-registered, research/PREREG_B3_CONCENTRATION.md, frozen 2026-11-19): 237495 signals (tier >= 10M$; 0 dropped before it), X = 25 %, N = 2, burst hours 1740 of 17472 (10.0 %), signals in burst hours 86.4 %, 2081 taken under CURRENT / 3316 under TP1
INTEGRITY 2c (baselines AND c2 reproduce RESULTS_T2_1): CURRENT: n 2081 (T2.1 2081), mean +0.118 (+0.118), MTM -14.2 % (-14.2 %), c2 MTM -8.7 % (-8.7 %) -> OK | TP1: n 3316 (T2.1 3316), mean +0.053 (+0.053), MTM -11.6 % (-11.6 %), c2 MTM -6.9 % (-6.9 %) -> OK
```

## Primary results (verbatim)
### Baseline CURRENT
```
== baseline CURRENT: n 2081, mean R +0.118 (SE 0.031), win 44 %, PF 1.21, return +82.3 %, maxDD -13.6 %, MTM maxDD -14.2 %, Calmar 5.78, 87.0 trades/month
   reference c2 (T2.1): return +54.8 %, MTM maxDD -8.7 %, Calmar 6.33
rule  n     meanR   diff    SE     t     Holm-p  affected  trades/mo  MTM-dd   Calmar  | verdict
h1    1997 +0.118 -0.000 0.044 -0.0  1.000      573      83.5     -9.8 %    7.96  | no evidence
      h1 MTM maxDD diff vs baseline +4.4 pt (bootstrap median +0.2 [-3.7, +4.1]); vs c2 -1.1 pt (bootstrap median -2.7 [-7.6, +0.6]); return +78.0 % vs +82.3 % (c2 +54.8 %); half-years with positive return 5/5; power count 573 (affected trades); criteria c-i..c-v YnYYY | IMPROVEMENT test (report) nnYnnY
h2    2081 +0.118 +0.000 0.000 +0.0  1.000      370      87.0    -12.5 %    5.41  | no evidence
      h2 MTM maxDD diff vs baseline +1.8 pt (bootstrap median +0.9 [-1.1, +2.9]); vs c2 -3.8 pt (bootstrap median -2.1 [-5.7, +0.3]); return +67.5 % vs +82.3 % (c2 +54.8 %); half-years with positive return 5/5; power count 370 (affected trades); criteria c-i..c-v YnnYY | IMPROVEMENT test (report) nnYnYY
h3    2002 +0.125 +0.008 0.044 +0.2  1.000      441      83.7    -11.8 %    7.19  | no evidence
      h3 MTM maxDD diff vs baseline +2.4 pt (bootstrap median +0.5 [-3.8, +5.6]); vs c2 -3.2 pt (bootstrap median -2.4 [-7.1, +1.0]); return +85.1 % vs +82.3 % (c2 +54.8 %); half-years with positive return 5/5; power count 1740 (burst hours); criteria c-i..c-v YnYYY | IMPROVEMENT test (report) nnYYnY
```
### Baseline TP1
```
== baseline TP1: n 3316, mean R +0.053 (SE 0.017), win 55 %, PF 1.12, return +53.5 %, maxDD -11.5 %, MTM maxDD -11.6 %, Calmar 4.60, 138.6 trades/month
   reference c2 (T2.1): return +37.0 %, MTM maxDD -6.9 %, Calmar 5.35
rule  n     meanR   diff    SE     t     Holm-p  affected  trades/mo  MTM-dd   Calmar  | verdict
h1    3118 +0.064 +0.011 0.024 +0.4  1.000      976     130.4     -9.0 %    7.01  | no evidence
      h1 MTM maxDD diff vs baseline +2.7 pt (bootstrap median +1.1 [-2.3, +6.1]); vs c2 -2.1 pt (bootstrap median -2.5 [-6.8, +1.4]); return +63.0 % vs +53.5 % (c2 +37.0 %); half-years with positive return 5/5; power count 976 (affected trades); criteria c-i..c-v YnYYY | IMPROVEMENT test (report) nnYYYY
h2    3316 +0.053 +0.000 0.000 +0.0  1.000      643     138.6     -9.9 %    4.52  | no evidence
      h2 MTM maxDD diff vs baseline +1.8 pt (bootstrap median +0.7 [-1.3, +2.5]); vs c2 -2.9 pt (bootstrap median -3.0 [-7.3, -0.7]); return +44.6 % vs +53.5 % (c2 +37.0 %); half-years with positive return 5/5; power count 643 (affected trades); criteria c-i..c-v YnnYY | IMPROVEMENT test (report) nnYnYY
h3    3112 +0.063 +0.010 0.024 +0.4  1.000      769     130.1     -9.4 %    6.62  | no evidence
      h3 MTM maxDD diff vs baseline +2.3 pt (bootstrap median +1.4 [-2.1, +7.0]); vs c2 -2.4 pt (bootstrap median -2.2 [-6.1, +1.5]); return +61.9 % vs +53.5 % (c2 +37.0 %); half-years with positive return 5/5; power count 1740 (burst hours); criteria c-i..c-v YnYYY | IMPROVEMENT test (report) nnYnYY
```
### Holm over all 6 tests and caveats
```
Holm over ALL 6 tests (information only; verdicts use the 3-test family per baseline): CURRENT/h1 1.000, CURRENT/h2 1.000, CURRENT/h3 1.000, TP1/h1 1.000, TP1/h2 1.000, TP1/h3 1.000
CAVEATS: same period and baselines as T2.1; the rules were designed after c2's result was known (h4, the nearest variant of c2, was dropped for that reason); burst hours are the NORM for this model (most signals sit in them), so h3 changes the trade set a lot; within-hour ordering = score margin as the portfolio does; h3 allows only the single best-scored signal of a bursting side BEFORE the cap / one-per-coin rules (if that coin is already open or the cap is full nothing from that side is taken that hour, no substitute: slightly more restrictive than h1); half-size rules change exposure, not R per trade; MTM = real bar-close paths; the maxDD bootstrap is on the realised curve (7-day blocks, 2000 resamples, seed 20261117); a backtest.
```

## SECONDARY, report only (verbatim): the same rules on the live SPOT setup
The spot data and the walk-forward signals of this section are the T1.5 pieces (archive cache on the trainer volume); the log lines of its fetch and its 8 folds are included.
```
  fetch: 64 coins with 6 parallel archive workers, window 2023-08-22 00:00:00 .. 2026-11-19 00:00:00 UTC (archive files cached under /data/spot/raw; 0 stale temp files removed)
  fetch 10/64 (STRKUSDT, 0 s): 10 files downloaded, 696 from cache, 0 REST calls, 1 s elapsed
  fetch 20/64 (TIAUSDT, 1 s): 20 files downloaded, 1182 from cache, 0 REST calls, 2 s elapsed
  fetch 30/64 (OPUSDT, 1 s): 30 files downloaded, 1657 from cache, 0 REST calls, 3 s elapsed
  fetch 40/64 (VIRTUALUSDT, 1 s): 40 files downloaded, 2148 from cache, 0 REST calls, 4 s elapsed
  fetch 50/64 (HAEDALUSDT, 0 s): 50 files downloaded, 2601 from cache, 0 REST calls, 5 s elapsed
  fetch 60/64 (ETHUSDT, 1 s): 60 files downloaded, 3090 from cache, 0 REST calls, 6 s elapsed
  fetch 64/64 (BNBUSDT, 1 s): 64 files downloaded, 3162 from cache, 0 REST calls, 6 s elapsed
  fold 1/8 train 118225 test 99890 signals 7311 thr L 0.180 S 0.358
  fold 2/8 train 151491 test 109736 signals 9373 thr L 0.243 S 0.365
  fold 3/8 train 187945 test 124169 signals 12986 thr L 0.252 S 0.392
  fold 4/8 train 229287 test 134034 signals 9446 thr L 0.244 S 0.333
  fold 5/8 train 273870 test 139776 signals 19321 thr L 0.243 S 0.343
  fold 6/8 train 320462 test 139776 signals 13578 thr L 0.179 S 0.301
  fold 7/8 train 367054 test 139776 signals 18347 thr L 0.178 S 0.304
  fold 8/8 train 413646 test 139776 signals 15989 thr L 0.153 S 0.276
SECONDARY (report only, no verdict): the same rules on the live SPOT setup (xs1 walk-forward signals, tier vol24 >= 5M$, TP1, cap 5, c2 ON in every row), 62768 signals, burst share 78.3 % of them; equity % at the bot's 15 % stop
  live setup (c2 on)               n  3807 (159.2/mo), mean R +0.032, half-sized 2071 | risk 0.25%: return +21.6 %, maxDD -12.4 %, MTM maxDD -12.8 % | risk 1%: return +101.6 %, maxDD -43.1 %, MTM maxDD -43.5 % (DEEPER than the stop)
  + h1 (max 2 per hour)            n  3619 (151.3/mo), mean R +0.040, half-sized 1873 | risk 0.25%: return +23.0 %, maxDD -13.1 %, MTM maxDD -13.6 % | risk 1%: return +111.0 %, maxDD -44.6 %, MTM maxDD -45.3 % (DEEPER than the stop)
  + h2 (half beyond 2 per hour)    n  3807 (159.2/mo), mean R +0.032, half-sized 2259 | risk 0.25%: return +19.9 %, maxDD -12.7 %, MTM maxDD -12.8 % | risk 1%: return +91.2 %, maxDD -43.8 %, MTM maxDD -44.1 % (DEEPER than the stop)
  + h3 (burst hour: top-1)         n  3479 (145.5/mo), mean R +0.036, half-sized 1594 | risk 0.25%: return +21.0 %, maxDD -16.8 %, MTM maxDD -17.0 % (DEEPER than the stop) | risk 1%: return +97.3 %, maxDD -53.7 %, MTM maxDD -54.1 % (DEEPER than the stop)
  note: the live-setup row uses the cached spot archive up to the last closed day of THIS run, so it need not equal the T1.5 report row to the digit (no gate compares them).
```

## Reading (against the frozen criteria)
- Integrity: control, 2b, label plan, 3 (empty rule == baseline), 4 (the table reproduces the dump: 17472 hours, 9.92 % of the hours with MORE than 25 % on one side; the rule's ">= 25 %" counts 1740 burst hours = 10.0 %), 4b (same entries per hour and side) and 2c (the baselines AND c2 reproduce RESULTS_T2_1: MTM -14.2 / -8.7 % CURRENT, -11.6 / -6.9 % TP1): all OK.
- All 6 comparisons are **no evidence** (Holm p 1.000 everywhere). h1 and h3 pass c-i, c-iii, c-iv and c-v but fail c-ii: their MTM maxDD is better than the baseline's by +4.4 pt (h1) / +2.4 pt (h3) on CURRENT and +2.7 / +2.3 pt on TP1, but the bootstrap median is only +0.2 / +0.5 / +1.1 / +1.4 pt with intervals that include 0 (needed: >= 2 pt). h2 fails c-ii and c-iii (CURRENT +1.8 pt, Calmar 5.41 vs 5.78; TP1 +1.8 pt, Calmar 4.52 vs 4.60).
- **None beats c2.** Against c2's own MTM maxDD every rule is deeper: CURRENT h1 -1.1 pt, h2 -3.8 pt, h3 -3.2 pt; TP1 h1 -2.1 pt, h2 -2.9 pt (bootstrap interval [-7.3, -0.7], excludes 0: h2 is worse than c2), h3 -2.4 pt. The pre-registered bar was >= 1 pt BETTER than c2.
- The trade set barely changes although 86.4 % of the signals sit in burst hours: the cap of 5 already limits the entries (h1 takes 1997 of 2081 trades on CURRENT, 3118 of 3316 on TP1; h3 2002 / 3112; affected trades 573 / 976 for h1, 441 / 769 for h3).

## Verdict
Pre-registered criteria: no rule meets RISK REDUCTION, none adds value over c2. **Decision: c2 stays as the concentration control (already shipped behind SAME_DIR_HALF_SIZE); no per-hour cap, no per-hour half size, no burst-hour rule. B3 closed.**

## Descriptive only (NOT tested, not part of the verdict)
- h1 has a HIGHER Calmar than c2 (CURRENT 7.96 vs 6.33; TP1 7.01 vs 5.35) because it keeps much more return (+78.0 % vs +54.8 % on CURRENT; +63.0 % vs +37.0 % on TP1) at a MTM maxDD that is only 1.1 pt (CURRENT -9.8 % vs -8.7 %) and 2.1 pt (TP1 -9.0 % vs -6.9 %) deeper. It fails the frozen bars (c-ii against the baseline, and "better than c2 on drawdown"), so it is not a result.
- **Parked idea (needs its own pre-registration, not now):** a combined h1 + c2 rule (at most 2 same-direction entries per hour AND the 4th / 5th concurrent same-direction position at half size). It would be a post-hoc combination on the same period and the same baselines, so it needs a new frozen file and, ideally, data the T2.1 / B3 runs have not seen.
- SECONDARY (live spot setup, TP1, cap 5, c2 on, tier >= 5M$, 62 768 signals, burst share 78.3 %): at the live risk of 1.0 % per trade the MTM maxDD is -43.5 % for the live setup alone and -45.3 % / -44.1 % / -54.1 % with h1 / h2 / h3, against the bot's 15 % equity stop: no rule brings it near. At 0.25 % per trade the live setup (c2 on) has MTM maxDD -12.8 % (return +21.6 %), h1 -13.6 %, h2 -12.8 %, h3 -17.0 % (deeper than the stop). c2 halves 2071 of the 3807 trades of the live setup. The mean R per trade of that setup is +0.032 (h1 +0.040, h2 +0.032, h3 +0.036), i.e. thin after costs. The numbers are a backtest on the spot walk-forward of this run's window and need not equal the T1.5 report row to the digit.

## Plain-language summary
1. Limiting how many same-direction trades open in one hour, or only trading the best coin in a burst hour, does not lower the drawdown enough to be believed (the improvement is inside the bootstrap noise) and never beats the existing c2 rule.
2. Most signals (86 %) come in burst hours, but the cap of 5 positions already keeps the number of trades almost unchanged.
3. h1 looks good on Calmar only because it keeps more return; that is a parked idea for a combined h1 + c2 pre-registration, not a result.
4. On the live spot setup, even with c2 the drawdown at 1 % risk per trade is about three times the 15 % equity stop in this backtest; at 0.25 % it is -12.8 %, close to the stop.
5. Decision: keep c2, add nothing; B3 closed.

## Caveats
As printed in the log (CAVEATS line above). The rules were designed after c2's result on the same period; the secondary is a report, not a test; backtest only.
