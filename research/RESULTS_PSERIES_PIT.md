# RESULTS - the P-series on the PIT spot baseline (P7 seed-bagging PRIMARY; P4, P3, P5)

Prereg: research/PREREG_DRAFT_P_SERIES.md v4 (FROZEN 2026-12-05, commit 81354e8). Run: Railway futures-trainer, report only, PIT universe, `MONTHLY_END_MS=1796169600000`, `MONTHLY_PSERIES=true`, `MONTHLY_STABILITY_WINDOWS=8`, `MONTHLY_STOP_SLIP_R=0.03`, `MAX_RSS_MB=5300`, `MONTHLY_BATCH2/S0L/BATCH1_PIT/EQSTOP_STUDY/ATTR_DUMP=false` (explicit). Started 2026-12-05 17:54:51 UTC, code 48cb3002 (incl. rm/B-pseries 6f2ff9c), pseries stage 4172 s, peak RSS 4388 MB, container peak 5596 of 7629 MB, 0 OOM kills, exited normally (`monthly job finished: report_only`).
Log: research/logs/pseries_pit_20261205.txt (sha256 f01d305938d48515...). Railway interleaves a few lines of the P5 / P3 blocks out of order; every number below is copied from that log. lb95 = mean - 1.96 day-block SE; "stressed" = 0.03 R extra stop-market slippage on every stop-loss exit.

## Verdict
**P-series = NO EVIDENCE for all 7 comparisons** (P7 S5, P4 A1, P3 F10, P3 F20, P5 A1, P5 A2, P5 A3). Holm p (family of 7): 1.0 for six of them, 0.82 for P5 A2. Nothing is promoted; the live rule is unchanged. P5 confirms the live ranking rule (absolute margin).
Integrity: P-0 (control reproduces the Gate-0 PIT arm: n 2290, mean R +0.1111) OK; P-0b (control re-run equals the main walk-forward: 114 846 signals) OK. The control is re-based on the live rule (absolute margin p - thr) with identical numbers (the relative margin gave the same 2290 trades here).

## 1. Arms (CURRENT cap 5, one per coin, c2 off; 0.35 % return / MTM maxDD shown)
| arm | n | mean R | lb95 | stressed mean | stressed lb95 | long / short | return, maxDD |
|---|---|---|---|---|---|---|---|
| A0 control (seed 7, 65 features) | 2290 | +0.1111 | +0.0150 | +0.0946 | -0.0023 | +0.041 / +0.169 | +136.6 %, -17.7 % |
| P7 S5 (5-seed bag) | 2274 | +0.1106 | +0.0132 | +0.0941 | -0.0042 | +0.054 / +0.156 | +134.2 %, -22.7 % |
| P4 A1 (no hour/dow) | 2510 | +0.1011 | +0.0159 | +0.0844 | -0.0015 | +0.039 / +0.153 | +135.4 %, -19.9 % |
| P5 A2 (lowest ATR% first) | 2367 | +0.0812 | -0.0139 | +0.0644 | -0.0315 | +0.032 / +0.123 | +89.9 %, -27.4 % |
| P5 A3 (highest vol24 first) | 2348 | +0.0973 | +0.0030 | +0.0805 | -0.0147 | +0.037 / +0.149 | +116.0 %, -22.5 % |
| P3 F0 (restricted control: futures-listed only) | 2278 | +0.1172 | +0.0214 | +0.1007 | +0.0040 | +0.053 / +0.171 | +147.4 %, -17.7 % |
| P3 F10 (futures vol24 >= 10 M$) | 2280 | +0.1195 | +0.0239 | +0.1031 | +0.0066 | +0.058 / +0.172 | +152.2 %, -16.7 % |
| P3 F20 (>= 20 M$) | 2265 | +0.1253 | +0.0291 | +0.1089 | +0.0118 | +0.054 / +0.186 | +162.4 %, -16.6 % |

## 2. P7 (PRIMARY): seed-bagging is not worse, and not better
 * S5 - S1: diff -0.0005 R, paired 7-day-block SE 0.0214, t -0.02, 95 % [-0.041, +0.042]; non-inferiority p 0.33, Holm p 1.0 (stressed: identical, diff -0.0005, p 0.33).
 * Criterion 8 (diff >= -0.01 R in >= 6 of 8 windows): PASS (7 of 8; windows -0.0005 -0.0102 -0.0029 +0.0149 +0.0035 +0.0014 +0.0275 +0.0105).
 * Failed: lower 95 % end >= -0.03 R (it is -0.042; the study has too little power to prove non-inferiority at that margin), Holm p < 0.05, MTM maxDD at 0.35 % not worse by > 1 point (S5 -22.7 % vs -17.7 %), half-year rule, and stability (a).
 * Stability on the newest 30 days (720 hours, 46 067 rows, covered by every window of every arm): median consecutive-window rank correlation S1 0.9719 -> S5 0.9934; signal-rate spread (max / min) 1.43 -> 1.17; all window-to-window rate ratios inside 0.5-2x for both. (b) and (c) pass; **(a) fails because it asks +0.05 on a base of 0.972** (see section 5).
 * Reported (d): CURRENT cap-5 mean R over the 8 windows S1 +0.0813 .. +0.1372, S5 +0.0948 .. +0.1386. The window spread of the difference is -0.010 .. +0.0275: not distinguishable from refit noise.
 * Reported (e) taken-trade stability, average pairwise Jaccard over the 8 windows: **S1 0.171, S5 0.274** (P4 A1 0.1725).
 * Seed check (report only): S1 seed 7 mean R +0.1111 vs seed 11 +0.1475 (a 0.036 R swing from the seed alone, bigger than any arm difference in this run); Jaccard of the two seeds' taken sets 0.188; rank correlation of the probe predictions L / S 0.976 / 0.977.
 * Reading: bagging makes the predictions much more stable (rho, rate spread, Jaccard) but the average R is the same. The refit spread of R is mostly NOT prediction noise but the sampling of which few trades a given refit takes; the prediction ranks are already ~0.97 correlated across refits.

## 3. P4, P3, P5
 * **P4 (drop hour / dow)**: diff -0.010 R (t -0.29, 95 % [-0.078, +0.058]), criterion 8 passes in 4 of 8 windows only (windows -0.010 -0.036 +0.013 -0.024 -0.008 -0.030 +0.005 -0.028), stability rho 0.9728 vs 0.9719 (needs +0.02: no). It takes 10 % more trades (2510) at a lower R each. No evidence; keep the calendar features.
 * **P3 (liquidity floor on the futures 24 h volume)**: F10 vs F0 +0.0024 R (t 0.94, Holm 1.0), F20 vs F0 +0.0081 R (t 1.29, Holm 1.0); criterion 8 passes (7 of 8 and 8 of 8) but the +0.02 R bar and t >= 2 are not met; the maxDD improves by 1 point. Direction consistent, size tiny. Note the buckets of ALL tier signals with a contract (CURRENT R, not the portfolio): 0-5 M$ n 604 mean +0.206 | 5-10 M$ n 28 | 10-20 M$ n 2054 mean +0.003 | 20-50 M$ n 18 673 mean +0.009 | >= 50 M$ n 67 058 mean +0.014 (these are per-signal means; the book takes the top-margin ones). F20 vs F0 taken trades: shared 2132 (+0.126), only F20 133 (+0.107), only F0 146 (-0.018).
 * **P5 (ranking)**: A2 (lowest ATR% first) -0.030 R (t -1.57, Holm 0.82) and A3 (highest vol24 first) -0.014 R (t -0.71): both lower than the live absolute margin in EVERY one of the 8 windows (A2 -0.030 .. -0.060; A3 -0.008 .. -0.047). The re-based A1 row (relative margin) equals A0 by construction here. **The live ranking rule stays.**
 * P5 A4 null: a seeded random order gives mean R +0.1003 over 20 seeds; A0 - random = +0.0108 R (t 0.61) -> "the margin does not rank". Within-hour rank IC of the absolute margin vs the CURRENT R (hours with >= 3 tier signals): +0.0277 over 4611 hours, day-block t +1.73.

## 4. Edge decomposition (report only, from the outputs above; nothing new was run)
Question: how much of S0's R is a market call, how much is picking coins.
 * **Selection adds almost nothing.** Margin ranking beats a random choice among the same signals by +0.011 R (t 0.61), IC +0.028. The two mechanical alternatives (lowest ATR%, highest volume) are WORSE. So the cap-5 choice among the hour's signals is worth ~0.01 R of the 0.111.
 * **The signal is a market-timing call.** The gain share of S0's L model (window 0): btc_d_ema200 15.5 %, btc_ret168 14.2 %, xs_breadth_ema200 12.4 %, dow 10.5 %, btc_ret24 6.7 %, xs_mkt_ret24 6.0 % (the top six are market-level or calendar variables: ~65 %); coin-level atrp 3.7 %, atr_ratio 2.7 %. Dropping hour / dow (P4) costs only 0.01 R; no market-level variable was removed in any arm of this run.
 * **The edge is short-heavy.** Shorts +0.169 R (n 1249), longs +0.041 R (n 1041); with the 0.03 R stress: shorts +0.153, longs +0.025. 5 of 5 half-years positive unstressed (4 of 5 stressed).
 * **The set of coins taken is not stable across refits** (Jaccard 0.17 for one seed, 0.27 for a 5-seed bag) while the average R is about the same in every refit window (+0.08 .. +0.14). Different coins, similar R = the coin identity is not what carries the edge.
 * Not yet measured (needs per-trade data that this log does not print): the exact split of each trade's R into (market return over the hold, in R units) and (coin-specific excess). It is added to the next run as a report-only block (section 7), with a beta-1 and a rolling-beta version.

## 5. Fix for the P7 stability criterion (for FUTURE preregs; the frozen v4 text is not edited)
Criterion (a) "rho >= control + 0.05" is not attainable once the control's rho is 0.97 (the maximum is 1.0). Replacement, Ahmed 2026-12-06: **relative form: (1 - rho) reduced by >= 30 %** (S1 0.0281 -> S5 0.0066 = -77 %, which would have passed), **plus the average pairwise Jaccard of the taken-trade sets as the MAIN stability measure** (S1 0.171 -> S5 0.274). The P7 verdict would still be NO EVIDENCE (the Holm and maxDD criteria fail), so nothing changes retroactively.

## 6. The 618 signals on coins with no futures contract
 * **They are tier signals, not necessarily taken trades.** The P3 exclusion line counts every eligible spot signal (89 035) with no futures contract at the signal hour: 618 of them, mean CURRENT R -0.785 per signal (8 coins never have a contract; 2 of the 618 fall in the last 48 h of the data).
 * **The live-tradable baseline is the restricted control F0** (the same cap-5 book with those signals removed BEFORE the cap): n 2278, mean R **+0.1172**, lb95 **+0.0214**, stressed mean +0.1007, stressed lb95 **+0.0040** (A0 for comparison: n 2290, +0.1111, +0.0150, +0.0946, -0.0023). The baseline for every future live-tradable comparison is therefore F0, not A0.
 * A0 holds at most a small number of those trades: F0 has 12 fewer trades than A0 (the cap re-selects, so the exact overlap is not printed). The exact count of A0 trades without a contract and their R is added to the next run's diagnostics (section 7).
 * Why -0.785: **not explained by the outputs so far**; the log has no per-signal breakdown. Hypotheses, to be separated by the diagnostic: (1) signals BEFORE a coin's first futures contract exists (new spot listings, whose first days gap and whipsaw: 2 ATR stops filled through the gap), (2) signals AFTER a futures delisting / during spot "monitoring" (prices collapse, longs stopped far past the SL), (3) a data artifact of the 1000x mapping (a plain-contract rule miss). A mean of -0.785 means nearly every one of them is a full or worse-than-full stop loss, which fits (1) / (2) and not a random mapping miss.

## 7. What goes into the next run (S1 + RM1; see PREREG_DRAFT_S1 / RM1)
Report-only additions in the same job: the per-signal breakdown of the no-futures signals (pre-first-contract / post-last-contract / never; long vs short; stop-gap share; per-coin top 10), the A0 taken trades without a contract, and the edge-decomposition block (market return over the hold vs coin excess, in R units).

## 8. Ledger
P-series trials: 7 Holm comparisons + P5 A4 null + seed check (report only). Cumulative PIT-window trials in PREREG_GATE0_PIT's ledger are updated by Lane A's registry; Lane B adds +7 here.
