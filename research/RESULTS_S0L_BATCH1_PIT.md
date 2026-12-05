# RESULTS - S0L (label = live CURRENT plan) and batch 1 (B1 / B2 / B3) on the PIT spot baseline, plus the equity-stop frequency study

Preregs: research/PREREG_S0L_LABEL.md (FROZEN 2026-12-04, addendum 11 = training cap), research/PREREG_BATCH1_PIT.md (FROZEN 2026-12-05). Equity-stop study: report only (rm/B-eqstop-study, no prereg; risk changes are Ahmed's).
Runs (Railway futures-trainer, report only, PIT universe, `MONTHLY_END_MS=1796169600000`, `MONTHLY_STOP_SLIP_R=0.03`, `MAX_RSS_MB=5300`):
 * equity-stop study: 2026-12-05 09:26 UTC, code 9eaa249, ~7 min (`MONTHLY_EQSTOP_STUDY=true`, `MONTHLY_BATCH2=false`, stability 0). Its table is reproduced line for line inside the S0L run (the `[A0]` block), so the one log below carries both.
 * S0L + batch 1: 2026-12-05 13:37 UTC, code 9b88046, ~34 min (S0L stage 1321 s, batch 1 162 s) (`MONTHLY_S0L=true`, `MONTHLY_BATCH1_PIT=true`, `MONTHLY_STABILITY_WINDOWS=8`). `MONTHLY_BATCH2` had been REMOVED instead of set false, so its default (on) also ran the 12-spec batch-2 block (118 s, report only, not read here). Lesson (Ahmed): a default-on flag that must be off is set `=false` explicitly.
 * Log: research/logs/s0l_batch1_pit_20261205.txt (sha256 6c1301fee2a1b6d5...). Peak container memory 4274 MB of 7629, 0 OOM kills.
Every number below is copied from that log. lb95 = mean - 1.96 day-block SE; "stressed" = 0.03 R extra stop-market slippage on every stop-loss exit.

## Integrity (all OK)
 * S0L-1: the plan-label kernel with today's label plan reproduces RL/RS/HL/HS on all 1 786 750 rows (0 differences).
 * S0L-2: A0 reproduces the Gate-0 PIT arm: n 2290, mean R +0.1111.
 * A1 rows without a finished target: 538, none before the last test fold (guard passed). Training clip A0 (-2, 2.2), A1 (-2, 2.7).
 * Batch 1: 89 035 of 89 035 tier signals; G-PIT-1 OK for B1 / B2 / B3 (n 2290, +0.1111); G-PIT-2 OK for all six stressed baselines (CURRENT n 2290 +0.0946, TP1 n 3791 +0.0245); B3 integrity 4b OK (burst hours at X = 25 %: 2322 of 17 472); 39 filled (missing) hours on 2 coins.
 * The 0.35 % descriptive rows (PREREG_BATCH1_PIT 7c) printed for all 60 row x arm cells.

## 1. S0L - verdict: NO EVIDENCE (A1 does not become a challenger)
Decision risk 0.35 %, CURRENT, cap 5, one per coin, c2 off.

| arm | n | trades/mo | mean R | day-block SE | lb95 | stressed mean / lb95 | half-years + | 0.35 %: return / MTM maxDD |
|---|---|---|---|---|---|---|---|---|
| A0 (today's label) | 2290 | 95.7 | +0.111 | 0.049 | +0.015 | +0.095 / -0.002 | 5/5 | +136.6 % / -17.7 % |
| A1 (CURRENT-plan R) | 2333 | 97.5 | +0.134 | 0.049 | +0.039 | +0.118 / **+0.021** | 5/5 | +190.6 % / -17.2 % |
| A2 (report only, 0/1 leg 1 before SL) | 2554 | 106.8 | -0.062 | 0.050 | -0.161 | -0.080 / -0.179 | 2/5 | -45.3 % / -58.0 % |

 * **A1 - A0 = +0.0233 R** (stressed +0.0234); paired 7-day-block bootstrap SE 0.0302, **t +0.77, p 0.44**, 95 % interval [-0.037, +0.081], lb95 of the difference -0.036.
 * Criteria (base and stressed alike): 1 yes, **2 NO** (t 0.77), 3 yes, 4 yes (4 of 5 half-years), 5 yes (long +0.042, short +0.009), 6 yes, 7 yes, **8 NO** (A1 > A0 in 3 of 8 windows, need 6).
 * Paired refit windows (A1 - A0, base / stressed): k0 +0.0233 / +0.0234, k1 -0.0231 / -0.0232, k2 +0.0217 / +0.0219, k3 -0.0114 / -0.0114, k4 +0.0035 / +0.0034, k5 -0.0141 / -0.0144, k6 -0.0138 / -0.0140, k7 -0.0301 / -0.0305. Spread min -0.030 / median -0.013 / max +0.023: the main-run difference is the most favourable fit of the eight and "NOT distinguishable from refit noise" (13.0a).
 * Overlap of the taken trades: shared 729 (+0.165), only A1 1604 (+0.120), only A0 1561 (+0.086): the two labels pick largely different trades of similar quality.
 * A1 label: exits SL (no leg) 60.3 %, all legs 15.3 %, time exit 21.6 %, SL after leg 1 2.8 %; leg 1 filled 27.5 %. Feature gain of A0 and A1 is nearly identical (top 4: btc_d_ema200, btc_ret168, xs_breadth_ema200, dow ~ 53 %); the models time the market more than they rank coins.
 * A1's stressed lb95 +0.021 is printed per decision 10c, not a criterion.

## 2. Batch 1 on PIT - no pass in any row (base or stressed)
Verdicts at 0.25 % as frozen; day-block t < 2 demotes a pass (7a); none needed demoting.

| study / rows | paired difference vs its baseline, base (stressed) | verdict |
|---|---|---|
| B1 SL management, CURRENT s1-s5 | -0.088 .. -0.146 R (stressed -0.088 .. -0.152), day-block t -3.5 .. -6.5, lb95 -0.13 .. -0.20 | no evidence (all 5): every rule is clearly WORSE |
| B1 SL management, TP1 s1-s5 | -0.023 .. -0.082 R (stressed -0.027 .. -0.092), t -1.9 .. -5.9 | no evidence (all 5) |
| B2 macro events e1a / e1b / e3 (CURRENT, TP1) | affected-trade d -0.049 .. +0.135 R on 50-211 trades, t <= 1.5, lb95 of d <= -0.02 | no evidence (6) |
| B2 e2 | 17-18 affected trades | underpowered: no verdict (2) |
| B3 concentration h1 / h2 / h3 (CURRENT, TP1) | -0.015 .. +0.009 R, t <= 0.4 (h2 only re-sizes: R diff 0) | no evidence (6) |

 * **B1 confirms on PIT: never move the SL.** Moving it toward profit costs CURRENT 0.09-0.15 R per trade, in both arms, with day-block t below -3.4 in every rule.
 * Baselines as printed: CURRENT +0.1111 (lb95 +0.015; stressed +0.0946, lb95 -0.002); TP1 +0.0374 (lb95 -0.013; stressed +0.0245, lb95 -0.027).

## 3. Equity-stop frequency (report only; risk changes are Ahmed's)
CURRENT, cap 5, c2 off; a fresh book from each of 78 weekly starts, followed 6 months; the stop = MTM equity below 85 % of the START (execution.live_equity_baseline).

| arm | risk | stop fires (starts) | separate episodes | min equity vs start: median / worst | 6-month return: median / worst | full period from the real start |
|---|---|---|---|---|---|---|
| base (mean +0.111, lb95 +0.015) | 0.25 % | 0 / 78 | 0 | -4.5 % / -12.3 % | +14.4 % / -4.5 % | never, worst -4.9 % |
| | 0.30 % | 0 / 78 | 0 | -5.3 % / -14.5 % | +17.5 % / -5.4 % | never, -5.9 % |
| | 0.35 % | 1 / 78 (1.3 %) | 1: 2025-02-28 | -6.2 % / -16.8 % | +20.5 % / -6.4 % | never, -6.9 % |
| STRESS (mean +0.095, lb95 -0.002) | 0.25 % | 0 / 78 | 0 | -4.8 % / -13.1 % | +11.4 % / -7.1 % | never, -5.1 % |
| | 0.30 % | 1 / 78 (1.3 %) | 1: 2025-04-04 | -5.7 % / -15.5 % | +13.7 % / -8.5 % | never, -6.1 % |
| | 0.35 % | 5 / 78 (6.4 %) | 3: 2025-02-28, 2025-04-04, 2026-05-03..06 | -6.7 % / -17.8 % | +16.1 % / -10.0 % | never, -7.1 % |

The stop fires only from starts just before a drawdown; from the real start it never fires. The rate at 0.35 % depends on the slippage assumption (1 -> 5 starts with 0.03 R).

## Decisions (Ahmed, 2026-12-05)
 * S0L = NO EVIDENCE: A1 stays out; today's label stays.
 * Batch 1 = no pass; B1 confirms "never move the SL" on PIT.
 * Next: refit instability is the main finding of every run so far -> the P-series on PIT in ONE run with P7 (seed bagging) as the primary test, P4 / P3 / P5 the others, Holm across the family, criterion 8 (>= 6 of 8 windows) for all, stressed lb printed (PREREG_DRAFT_P_SERIES v4). In parallel, on paper: S1 market-neutral and RM1 unified risk manager preregs.
