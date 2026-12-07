# RESULTS - Lab Step 4 on PIT + exclusion: exit model X1 (+ H1-H3 report only) and I-001 concentration-only sizing - 2026-12-07

Preregistered: research/PREREG_DRAFT_EXIT_MODEL.md v1.2 (FROZEN 2026-12-07, build addendum items 1-9) and research/PREREG_DRAFT_I001_CONCENTRATION_SIZING.md v1 (FROZEN 2026-12-07); exclusion = the E1-E3 addendum of 2026-12-07. Separate Holm families.
Run: Railway futures-trainer, report only, code 2c78a47 (train 20261207c, incl. rm/B-exit-i001 a6499d3), started 2026-12-07 10:42:09 UTC, `monthly job finished` normally (report_only). Variables: `MONTHLY_FORCE_RUN / REPORT_ONLY / PIT_UNIVERSE / PIT_EXCLUDE / EXITMODEL / I001 = true`, `MONTHLY_END_MS=1796169600000`, `MONTHLY_STABILITY_WINDOWS=8`, `MONTHLY_STOP_SLIP_R=0.03`, `MAX_RSS_MB=5300`, every other study flag `=false`, `MONTHLY_PUBLISH=true` (nothing published in report-only).
Log: research/logs/lab4_pit_20261207.txt (sha256 e049d310f467aba9...; Railway prints the final report twice, the copies are identical). Every number below is copied from that log.
Inputs: 1 786 777 rows, 189 coins, 8 folds, input hash 1f779d98f64ba6da.

## Verdicts
| Study | Verdict |
|---|---|
| Exit model X1 | **Stage F-E NOT PASSED -> X1 IMPROVEMENT NOT READ; the exit study STOPS (NEEDS DECISION)** |
| H1 / H2 / H3 (hand rules) | report only; all three lower mean R vs F0x, base and stress (table below) |
| I-001 RISK REDUCTION | **NO EVIDENCE** (Holm p 0.659 base / 0.660 stress) |
| I-001 IMPROVEMENT | **NO EVIDENCE** (Holm p 0.659 base / 0.660 stress) |

## Integrity (all OK)
* E-0 (i) a never-firing reviewer reproduces the control: 88 645 futures-listed signals re-simulated base and stress, worst |R diff| 0, taken trades covered 2288 of 2288 -> OK.
* E-0 (ii) an always-firing reviewer (exit after bar 1 at the next-open mark minus the extra taker side; stress 0.03 R on the open fraction): 0 exceptions -> OK.
* E-0 (iii) 3 shuffled-TRAIN-target refits: raw out-of-sample rank IC +0.0140 / +0.0130 / +0.0034 (mean +0.0101); block SE 0.0249 / 0.0241 / 0.0239 (mean 0.0243); tolerance +-0.0729 = max(0.02, 3 x mean block SE) (addendum item 4) -> OK.

## Runtime (the per-window question of this morning)
Stage lab4 2184.7 s (36 min) for 24 windows: seed-7 windows 106-116 s (refit 70-75 s, X1 review rows ~20 s, exit fits 7-19 s), seed-11 / 13 windows 77-85 s. Peak RSS 4502 MB (container peak 5535 / 7629 MB), 0 OOM kills. Fetch 360 s, build 30 s, wf 74 s. The R-model's ~700 s per window is not seen here (thread count pinned, 5cc7089).

## Exclusion block (E1-E3, report only)
* Fixed rules: 6 pairs - CRCLB, MSTRB, MUB, SNDKB, SPCXB (E2 tokenised equity) and XUSD (E1).
* Data rules per quarter (all E3 peg detector): BTTC (7 quarters), U (2026-04 / 07 / 10), KGST and USDS (2026-07 / 10), TRU (2026-04). No E2 data-rule hit.
* Population changes vs the unexcluded PIT ranking: 2026-01 XUSD -> PENDLE; 2026-04 XUSD -> BIO; 2026-07 U, XUSD -> CFG, LDO; 2026-10 the 5 tokenised equities + U + XUSD -> CRV, JST, JTO, MORPHO, OP, PROM, TIA. Every change is in 2026.
* Effect on the control (descriptive, seed 7 window 0): F0x n 2288, mean R +0.0995, lb95 +0.0059, stressed mean +0.0827, **stressed lb95 -0.0117**, vs the reference F0 (no exclusion; RESULTS_PSERIES_PIT) n 2278, +0.1172, lb95 +0.0214, stressed +0.1007, stressed lb95 +0.0040. F0x per window (seed 7) +0.0995 .. +0.1371; all 24 windows +0.0766 .. +0.1693.

## Exit model - Stage F-E (skill gate, seed 7, window 0; 42 343 out-of-sample review rows, 7-day blocks)
* F-E1: rank IC +0.0361 (block SE 0.0269, t +1.34; need IC >= 0.05 and t >= 2); IC > 0 in 3 of 5 half-years (need 4): 2024H2 n/a, 2025H1 0.203, 2025H2 0.008, 2026H1 0.068, 2026H2 -0.017 -> NO.
* F-E2: fire set (pred below the fold's train 10 % cut; test share 6.6 %) mean realised V +0.0064 R vs the rest +0.0727 R, diff -0.0663 (block SE 0.1443, t +0.46) -> NO.
* Seeds (report): 11 IC +0.0392 (t +1.42), F-E2 diff -0.0876; 13 IC +0.0357 (t +1.32), F-E2 diff -0.0651.
* Per fold: folds 0-1 no reviewer (fewer than 300 closed earlier trades: 0, 293); folds 2-7 fit on 557 .. ~1985 trades.

## Descriptive arms (seed 7, window 0; NOT a verdict for X1, report only for H1-H3)
| Arm | base mean R | base lb95 | stress mean R | stress lb95 | return 0.35 % (stress) | MTM maxDD (stress) | fires on | fired-diff | regret |
|---|---|---|---|---|---|---|---|---|---|
| F0x control | +0.0995 | +0.0059 | +0.0827 | -0.0117 | +88.5 % | -18.7 % | - | - | - |
| X1 learned reviewer | +0.0532 | -0.0256 | +0.0327 | -0.0469 | +27.0 % | -18.7 % | 27.4 % | -0.169 R | 34 % |
| H1 model flip | +0.0965 | +0.0027 | +0.0796 | -0.0150 | +83.8 % | -18.5 % | 1.2 % | -0.252 R | 48 % |
| H2 BTC shock 3 ATR / 3 h | +0.0795 | -0.0119 | +0.0616 | -0.0306 | +59.3 % | -18.0 % | 9.4 % | -0.214 R | 37 % |
| H3 stalled 24 h | +0.0811 | -0.0082 | +0.0607 | -0.0294 | +58.4 % | -19.0 % | 17.7 % | -0.104 R | 30 % |
X1 per seed and window (stress, arm - F0x mean R): every one of the 24 values is negative (-0.047 .. -0.106). X1 fires early (median 1 h open, p90 5 h). Slot refilled (report only): X1s7 stress n 3768 +0.0079; H1 / H2 / H3 stress +0.0827 / +0.0781 / +0.0740 (none above the control's +0.0827).
Note: the 10 % cut is per review ROW; a trade fires when any of its hourly rows falls below the cut, so 27.4 % of TRADES fired. This is the frozen definition, not a bug; it is reported because it explains the size of the cost.

## I-001 C1 (concentration-only sizing) vs K0 (flat at C1's realised mean risk)
* beta chosen 0.3 in every fold with >= 300 earlier closed trades (fold 0 flat); realised mean risk 0.337 %; multiplier min 0.00 / median 0.98 / max 1.40; room-clipped 309.
* Base: MTM maxDD -16.7 % vs -17.1 %, return +108.2 % vs +109.7 %; bootstrap maxDD diff median +0.0064, 5 % quantile -0.0181. Stress: -17.5 % vs -18.1 %, +83.0 % vs +84.2 %; median +0.0065, 5 % quantile -0.0198.
* RISK REDUCTION fails: maxDD better by >= 2 points NO, bootstrap 5 % quantile >= 0 NO, criterion 8 (maxDD better in >= 6 of 8 windows) NO, Holm NO (median >= 0, return, Calmar, half-years pass).
* IMPROVEMENT fails: return +10 % NO, half-years NO, criterion 8 NO, Holm NO (seeds 11 / 13 share seed 7's sign: yes - the sign is negative).
* Per window C1 - K0 (base), return points: seed 7 -1.4 -12.9 -5.3 -7.8 -14.0 -9.7 -0.0 -15.0; seed 11 -14.3 -0.0 +0.0 -0.7 +0.0 -5.4 -2.8 -17.9; seed 13 -18.7 -0.0 -5.7 -7.6 -4.4 +2.3 -8.5 -6.6. maxDD points within -1.7 .. +0.8.
* The RM1-ablation lead (window 0, seed 7, unexcluded universe: +149.1 % / -16.3 % vs +139.2 % / -17.1 %) does not replicate: across 24 windows C1 gives up return for at most ~1 point of drawdown.

## Decisions (Ahmed, 2026-12-07)
1. **Exit family CLOSED for the current S0 book; F-EXIT PAUSED in the autopilot.** It may only return as a NEW family with NEW inputs (e.g. futures data), with its own prereg.
2. **F0x is the standing research control** from now on (PIT + E1-E3 exclusion). Pre-check done: none of the removed pairs (CRCLB, MSTRB, MUB, SNDKB, SPCXB, XUSD and the peg-detector hits BTTC, U, KGST, USDS, TRU) was ever traded live or scored by the bot:
   * live / paper trade history: 17 local daily backups (state.json open + closed, 3035 records, 67 symbols, entries 2026-10-29 .. 2026-12-06) -> 0 hits;
   * the bot's scored universe (research backup predictions.csv, 157 symbols, 2026-10-30 .. 2026-12-06) and liquidations_hourly.csv -> 0 hits;
   * the shadow spot challenger spot-20261201-xs1-ref-4ab90986 (64 coins in wf.json) -> 0 hits. Shadow trade records are not in the backups, but a shadow book can only trade coins it scores, and none is in these lists.
   * Limit: local history starts 2026-10-29; older live history was not checked. No open point for Lane A from this check.
3. **Key caveat: the F0x stressed lb95 is -0.0117** (95 % lower bound below zero once stop-market slippage is charged). The research book's edge is not established under stress; the **2026-12-20 live review is the key check of the real edge**.

## What this means / next step (as proposed before the decisions)
* Exit study: per prereg section 4 the study STOPS at Stage F-E (NEEDS DECISION). X1 has no exit skill out of sample (IC t 1.3, wrong-signed fire set), and every early-exit arm - learned or hand rule - costs mean R. Proposal: close the exit family for the current S0 book (ledger), and mark F-EXIT as paused in the autopilot (3-strike rule: T2.1, B1, lab4).
* I-001: NO EVIDENCE; closed. RM1 component (b) is not carried forward.
* Exclusion: it removes pairs only from 2026 on and lowers the control (stressed lb95 now -0.0117). Whether F0x replaces F0 as the standing control is a decision; the numbers here are descriptive.
* Harmless warning in the log: `s1rm1_research.py:62 RuntimeWarning: Mean of empty slice` (fold 0 has no history for the concentration term; it stays flat as designed).
