# RESULTS - entry checks 2 (Ahmed's ideas 1-4 of 2026-12-09), run 2026-12-09

**What this is:** 26 DESCRIPTIVE LOOKS (ledger I-008 .. I-011), not tests. Control F0x (PIT + E1-E3 exclusion, CURRENT plan, cap 5), window 0 / seed 7, **scan segment only** (signals before hour 15 984: 30 533 candidate signals, **639 control trades in 6.9 months**, mean +0.057 R, stressed +0.039 R, 364 stop-loss exits, +5.2 R / month). The confirmation segment was NOT read. Each arm = the portfolio re-run on the same candidates (a skipped signal frees its slot), base + stressed, vs the control re-run; diff = R per month; t = day-block t of the daily R difference. 4 candidates whose bars end before 96 h are left out of every arm. Integrity: the re-simulation at SL 2.0 ATR / 48 h equals the control book on all candidates.
**Run:** report only, Railway futures-trainer, master d928d85 (contains rm/B-ahmed-ideas 69bbe44), 2026-12-09 17:07-17:22 UTC (entry checks 399 s, peak RSS 3 326 MB, 0 OOM). Variables: MONTHLY_FORCE_RUN, MONTHLY_REPORT_ONLY, MONTHLY_ENTRY_CHECKS2, MONTHLY_PIT_UNIVERSE, MONTHLY_PIT_EXCLUDE, MONTHLY_END_MS=1796169600000, MONTHLY_BATCH2=false, MONTHLY_STABILITY_WINDOWS=0, MAX_RSS_MB=5300. Nothing published.

## 1. Loss-streak brake (K consecutive stop-loss exits on a side -> no entries on that side for H h)
| K | H = 6 h | H = 12 h | H = 24 h |
|---|---|---|---|
| 2 | -1.96 (t -0.63) | -3.41 (t -1.02) | -4.03 (t -0.92) |
| 3 | -1.32 (t -0.44) | -1.90 (t -0.63) | -2.08 (t -0.52) |
| 4 | +0.15 (t 0.06) | +0.00 (t 0.00) | -1.99 (t -0.51) |
Diff in R / month vs the control (+5.2). Eight of nine are worse, the ninth is zero; stressed the same. The trades removed earn about +0.1 R on average, i.e. the brake skips as many good trades as bad ones. (The "declined" counts in the log are candidate signals, not trades.) Not supported.

## 2. Same-side limit / half size
max 2 open: -4.39 (t -0.77); max 3: -2.42 (t -0.63); max 4: +0.95 (t 0.44, stressed +1.22 t 0.55); half size from the 2nd: -1.63 (t -0.43; size-weighted). Only the loosest limit is slightly positive. Not supported (T2.1 c1 / c2 on a different book said the same direction).

## 3a. Whipsaw
Of the 364 stop-loss exits, price later (inside the 48 h window) got back to the entry price in 52 %, reached +1R in 25 %, reached TP1 (+2R) in 10 %. For scale, 35 % of ALL control trades touch +2R at some point in 48 h with the stop ignored, so the 10 % after a stop is BELOW the base rate: the data do not show a stop that is systematically hit just before the move.

## 3b. SL width at entry (same R risk -> smaller size, targets 2R / 3R of the new risk, same price slippage)
| SL | n | mean R | stressed | R / month | diff vs control | stressed diff |
|---|---|---|---|---|---|---|
| 2.0 (control) | 639 | +0.057 | +0.039 | +5.2 | - | - |
| 2.5 ATR | 550 | +0.082 | +0.069 | +6.5 | +1.27 (t 0.37) | +1.89 (t 0.54) |
| 3 ATR | 505 | +0.097 | +0.089 | +7.1 | +1.87 (t 0.45) | +2.83 (t 0.67) |
| 4 ATR | 449 | +0.036 | +0.031 | +2.3 | -2.89 (t -0.56) | -1.62 (t -0.31) |
A hump at 2.5-3 ATR, positive on base and stressed, but |t| < 0.7, best of three cells, one window. A reason for ONE frozen prereg, not evidence of an edge. R is per unit of the (wider) risk, so any live use is a sizing / risk decision = Ahmed only; the live SL is never removed or widened.

## 4. Time exit
167 of 639 trades (26 %) end at the 48 h time exit; 84 of them had not touched TP1. With 72 h: 32 % of those reach TP1 first, 18 % the SL, 50 % neither; with 96 h: 43 % / 26 % / 31 %. Mean R of the 167 trades: +1.083 -> +1.162 (72 h) / +1.173 (96 h). Portfolio re-run (slots busy longer): +1.10 R / month (t 0.25) at 72 h, +0.85 (t 0.18) at 96 h. Tiny and not distinguishable from zero; it costs exposure time. Belongs with Q-006 (horizons), no prereg of its own.

## Outcome (recommendation, Ahmed decides)
* I-008 brake: no effect -> close (Q-016). I-009 same-side limit: no effect -> close (Q-017).
* I-010: whipsaw not supported; SL width 2.5 / 3 ATR is the only weakly positive cell -> ONE F-SLW prereg (Q-018) with a single frozen idea, judged on the later half-years (>= 3 seeds, 8 windows, stressed lb95 of the paired difference). Needs Ahmed's OK on the template.
* I-011 time exit: fold into Q-006 (F-HOR) as the cheap horizon arm; no prereg now (Q-019).
* I-012 committee: nothing to combine yet (only F-COOLDOWN, Q-010, is frozen).
* All 26 cells are counted as looks in the ledger.
