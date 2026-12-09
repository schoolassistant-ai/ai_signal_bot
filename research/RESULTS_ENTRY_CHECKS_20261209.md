# RESULTS - entry checks 1-3 (Ahmed 2026-12-08), run 2026-12-09

**What this is:** 36 DESCRIPTIVE LOOKS (ledger I-003 / I-004 / I-005), not tests. Control F0x (PIT + E1-E3 exclusion, futures-listed, CURRENT plan, cap 5, c2 off), window 0 / seed 7, **scan segment only** (entries before hour 15 984 = the first 2 half-years: **639 trades in 6.9 months**; mean +0.057 R, stressed +0.039 R, win 40 %, 377 stop-loss exits). The confirmation segment (later half-years) was NOT read, so a later F-FILTER verdict on it stays clean. "others" = all other scan trades; t = day-clustered; CLEARLY WORSE = diff <= -0.05 R and t <= -2 and n >= 50.
**Run:** report only, Railway futures-trainer, code e6b5d0e (train 20261209a), 2026-12-09 05:36 UTC, ~17 min (fetch 434 s, walk-forward 69 s, entry checks 413 s, peak RSS 3 332 MB, container peak 4 203 / 7 629 MB, 0 OOM). Variables: MONTHLY_FORCE_RUN, MONTHLY_REPORT_ONLY, MONTHLY_ENTRY_CHECKS, MONTHLY_PIT_UNIVERSE, MONTHLY_PIT_EXCLUDE, MONTHLY_END_MS=1796169600000, MONTHLY_BATCH2=false, MONTHLY_STABILITY_WINDOWS=0, MAX_RSS_MB=5300. Nothing published; no marker.

## 1. Re-entry on the same coin + side after a stop-loss exit (the PUMPUSDT case)
| cell | n | mean R | stressed | win | others | diff | t |
|---|---|---|---|---|---|---|---|
| within 6 h | 50 | -0.176 | -0.194 | 38 % | +0.076 | -0.253 | -1.31 |
| within 12 h | 57 | -0.270 | -0.289 | 33 % | +0.089 | -0.358 | -1.99 |
| **within 24 h** | 65 | **-0.312** | -0.332 | 31 % | +0.098 | **-0.410** | **-2.35 CLEARLY WORSE** |
| within 48 h | 77 | -0.210 | -0.229 | 35 % | +0.093 | -0.304 | -1.74 |
| within 6 h, shorts | 23 | -0.070 | -0.086 | 48 % | +0.061 | -0.132 | -0.54 |
| within 6 h, longs | 27 | -0.266 | -0.286 | 30 % | +0.071 | -0.337 | -1.35 |
Reading: all four windows point the same way (re-entries lose ~0.2-0.3 R per trade where the rest of the book earns ~+0.09) and one passes the pre-set bar. Caveats: the four windows are NESTED (not four independent looks); the flagged one is the best of four; it is 1 of 36 looks (about 0.9 cells with t <= -2 are expected by chance among 36 cells); 65 trades in 6.9 months; scan segment only. It is a reason to preregister a rule, not evidence of an edge.

## 2a. Entries in the hour after a large BTC 1 h move (k x BTC 1 h ATR14)
No cell is CLEARLY WORSE. > 1 ATR: n 151, diff +0.065 (t 0.33; longs -0.265, shorts +0.326, t -1.04 / +1.39). > 2 ATR: n 40, diff -0.088 (t -0.30). > 3 ATR: n 16, diff -0.106 (t -0.19); the extreme cells (longs > 3 ATR n 6, mean -0.964, 0 % wins; move against the trade n 5) are far too small (t -10.8 is an artefact of 6 near-identical stop-outs, n < 50). Nothing to build from this.

## 2b. BTC turn against the trade (4 h / 6 h up after a 24 h / 168 h drop; longs mirror)
12 cells, n 49-160, diffs -0.14 .. +0.04, |t| <= 0.65. No effect.

## 3. Higher-timeframe alignment with BTC (daily EMAs on completed days)
| rule | ALIGNED n / mean | COUNTER-trend n / mean | diff aligned vs others | would drop |
|---|---|---|---|---|
| BTC vs daily EMA200 | 260 / -0.080 | 379 / +0.150 | -0.230, t -1.18 | 55 trades / month |
| daily EMA50 + EMA200 + weekly return | 137 / -0.056 | 191 / +0.245 | -0.143, t -0.59 | 72 trades / month |
Reading: the OPPOSITE of the hypothesis: trades aligned with BTC's higher-timeframe trend did WORSE than counter-trend trades (not significant, |t| 0.6-1.4). An aligned-only rule would remove 55-72 of the ~93 trades per month and keep the weaker group. Not supported. "Counter-trend only" would be a different hypothesis (a new counted trial with its own prereg), not something to chase from this look.

## Outcome
* I-003: one cell meets the pre-set CLEARLY WORSE bar -> a "cooldown after SL on the same coin + side" F-FILTER rule is queued (Q-010) for a frozen prereg judged on the CONFIRMATION segment. The rule column (hours since the last stop-loss exit of the book on the same coin and side) is not a model feature and not a bot X-row column.
* I-004, I-005: no clear effect -> closed (Q-011 REJECTED).
* All 36 cells are counted as looks in the ledger.
