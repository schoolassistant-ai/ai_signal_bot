# RESULTS - S1 (market-neutral books) + RM1 (sizing overlay) on PIT, ONE run 2026-12-06

Pre-registered: research/PREREG_DRAFT_S1_MARKET_NEUTRAL.md and research/PREREG_DRAFT_RM1_RISK.md (FROZEN v2 + v2.1 addendum, 2026-12-06). Report-only job on the futures-trainer service, code 03dfd7f3 (train 20261206b incl. rm/B-s1rm1 79f95fd), started 2026-12-06 11:54:58 UTC, `monthly job finished` normally; stage s1rm1 877.8 s, peak RSS 3397 MB, OOM kills 0. Variables: MONTHLY_FORCE_RUN / REPORT_ONLY / PIT_UNIVERSE / S1RM1 = true, END_MS 1796169600000, STABILITY_WINDOWS 8, STOP_SLIP_R 0.03, MAX_RSS_MB 5300, every other study flag explicitly false. Log excerpt: research/logs/s1rm1_pit_20261206.txt (verbatim).

## Verdicts (Ahmed's decisions 2026-12-07 in the last column)
| study | result | decision |
|---|---|---|
| S1 N1 / N2 / N3 | **NOT READ** - Stage F found 0 qualifying pairs (K=1 and K=2) | **PARKED** (no v3) |
| RM1 RISK REDUCTION (primary) | **NO EVIDENCE** (Holm p 0.794 base / 0.787 stress) | closed |
| RM1 IMPROVEMENT (secondary) | **NO EVIDENCE** | closed |
| concentration-only sizing (RM1 ablation beta) | report-only lead | idea ledger I-001, own prereg later (>= 3 seeds) |

## Integrity
 * S1-0: the control reproduces F0 of the P-series: n 2278, mean R +0.1172 -> OK.
 * RM1-0: RM1 sizes exactly the control's 2278 taken trades -> OK.

## 1. S1 - Stage F failed with ZERO pairs: an artifact of the gate, parked anyway
 * The gate g = the fold's TRAIN-row q95 of |s| (s = (p_L - thr_L) - (p_S - thr_S)). Train-row predictions are in-sample and far more spread than the out-of-sample ones, so no out-of-sample hour had a long leg with s >= g AND a short leg with s <= -g. The reviewer had flagged this population mismatch as an open caveat before the run; it decided Stage F, not the data. So S1 was **not tested**, which is different from "no evidence".
 * The score itself carries a little information: within-hour rank IC of s vs (R long - R short) of the same coin +0.0143 over 17 472 hours, day-block t +3.30 (report only).
 * **Decision (Ahmed 2026-12-07): PARKED, no v3.** Reason: the edge decomposition below shows the market-direction part is 156 % of F0's mean R and the coin-specific remainder is negative; a market-neutral book removes exactly the part that earns. Re-opening S1 would need a reason that contradicts that decomposition.

## 2. RM1 - NO EVIDENCE
| (0.35 % decision risk, realised mean risk 0.338 % in both) | return | MTM maxDD | Calmar |
|---|---|---|---|
| K0 flat, unstressed | +140.3 % | -17.2 % | 8.17 |
| RM1, unstressed | +144.5 % | -17.5 % | 8.27 |
| K0 flat, STRESS 0.03 R | +111.5 % | -18.2 % | 6.13 |
| RM1, STRESS 0.03 R | +115.4 % | -18.4 % | 6.28 |
 * RISK REDUCTION fails "MTM maxDD better by >= 2 points" and "bootstrap 5 % quantile >= 0" (median +0.0012, q05 -0.0267 unstressed); under STRESS also criterion 8 (maxDD better in < 6 of 8 windows). IMPROVEMENT fails "+10 % return" and criterion 8 (return higher in 3 of 8 windows).
 * Windows (RM1 - K0): maxDD -0.0017 +0.0038 +0.0027 -0.0247 +0.0346 +0.0105 +0.0229 +0.0051; return +0.042 -0.090 -0.058 +0.031 -0.010 -0.044 +0.132 -0.077.
 * Parameters chosen per fold: alpha (confidence) was 0 in every fold; beta (concentration) 0.15-0.3 in every fitted fold; gamma (BTC vol regime) 0.3 in 4 folds; delta (drawdown state) 0.15 in 2.
 * 390 trades were cut by the 1.75 % open-risk room (189 below the 0.25 % floor because of it).
 * **Ablations (report only, each component alone vs its own flat control):** concentration (beta) +149.1 % / -16.3 % vs flat +139.2 % / -17.1 % - the only component that helped both; confidence -2.3 pts return and 0.4 pts deeper; regime +1.1 pts return but 0.5 pts deeper; drawdown state 0.6 pts shallower, -1.2 pts return. Logged as ledger I-001: a lead on looked-at data, to be tested alone with its own prereg at >= 3 seeds.
 * Multi-seed (window 0): RM1 - K0 maxDD -0.2 / +0.2 / +1.6 pts and return +4.2 / -1.7 / +16.3 pts for seeds 7 / 11 / 13 - the seed noise is as large as the effect.

## 3. Report-only blocks
### 3a. Edge decomposition (F0 window 0, unstressed, n 2278, mean R +0.1172)
 * Market part (equal-weight universe return over the hold, own direction, beta 1): **+0.1827 R = 156 % of the mean R**; coin-specific remainder **-0.0655 R**; corr(R, market part) +0.756.
 * Rolling 30-day beta: market +0.1942 R (166 %), remainder -0.0770 R, corr +0.785; mean beta 1.05.
 * By side: long R +0.0532 (market part +0.0514), short R +0.1709 (market part +0.2929).
 * Reading: S0 is a market-timing book; its coin choice costs about 0.07 R per trade relative to holding the equal-weight basket in the same direction over the same hours. Hence S1 parked, the R-model next, and the "direction-only" idea (ledger I-002).
### 3b. The 618 no-futures signals (the -0.785 question answered)
 * All 618 are on coins that NEVER had a futures contract (0 before the first contract bar, 0 after the last, 0 in a span gap). Mean R -0.785; longs 214 at -1.918, shorts 404 at -0.185; 60 % at R <= -0.95, 18 % gapped through the stop (R < -1.2); median hold 27 h.
 * Top coins: XUSDUSDT n 184 mean -2.34, SNDKBUSDT 145 / -0.36, MSTRBUSDT 84 / -0.02, CRCLBUSDT 73 / +0.02, SPCXBUSDT 72 / +0.21, MUBUSDT 59 / -0.21, UUSDT 1 / -4.81. These are a USD-pegged token and tokenised-equity pairs: not crypto, with weekend / session gaps that the ATR stop does not see.
 * In the unrestricted A0 book they are only 33 of 2290 taken trades (mean -0.368; the other 2257 +0.118). Live is not affected (it trades futures-listed coins only).
### 3c. Exposure and equity stop
 * Daily beta to BTC: N0 0.013, RM1 0.014 (correlation 0.03): the book is not a BTC beta book even though it is a market-direction book (it is short-heavy and switches sides).
 * Hours with >= 3 positions on one side: 73 %.
 * Equity stop (< 85 % within 6 months, weekly starts): N0 1 of 78 unstressed / 4 of 78 stressed (worst min equity -15.2 % / -16.3 %); RM1 1 / 3; K0 0 / 2.

## 4. Decisions and follow-ups (Ahmed 2026-12-07)
 1. S1 PARKED (not v3), reason section 1.
 2. RM1 NO EVIDENCE; concentration-only sizing -> ledger I-001 (own prereg later, >= 3 seeds, a SCREEN on looked-at data).
 3. **Universe rule (addendum below):** non-crypto and stable-quote pairs are excluded from the research universe by a fixed rule; the effect on F0 is report-only.
 4. New idea: "direction-only" (BTC / ETH or the equal-weight basket traded on the market-direction signal) -> ledger I-002, after the R-model.
 5. Next run: the R-model (PREREG_DRAFT_R_MODEL_REGIME v2 FROZEN, code rm/B-rmodel db95332), same pinned variables, MONTHLY_S1RM1=false, MONTHLY_RMODEL=true.

## ADDENDUM 2026-12-07 - research-universe exclusion rule for non-crypto and stable-quote pairs (fixed before it is applied; report-only effect on F0)
A spot pair `<BASE>USDT` is excluded from the RESEARCH universe (signals, PIT tier, targets) if ANY of:
 * **(E1) pegged / fiat-like base:** BASE is in the fixed list {USDC, FDUSD, TUSD, BUSD, USDP, DAI, PYUSD, USD1, RLUSD, USDE, XUSD, EUR, AEUR, EURI, GBP, AUD, TRY, BRL, BFUSD} or BASE ends in "USD" / "EUR";
 * **(E2) tokenised equity / non-crypto:** BASE is in the fixed list {SNDKB, MSTRB, CRCLB, SPCXB, MUB} (the ones present in the PIT build as of 2026-12-06), OR - for pairs listed later - the data rule: over its first 30 listed days >= 40 % of the weekend hours have a zero hourly return (an asset that does not trade like crypto at weekends);
 * **(E3) a peg detector:** the median absolute hourly return over the trailing 30 days < 0.02 % (a stable price, checked with past data only at each quarterly PIT re-rank).
 The lists are frozen here; a pair added to them later is a new dated addendum. The E2 data rule and E3 use only data up to the PIT re-rank date (no look-ahead). Effect on F0: computed REPORT-ONLY in the next research build (F0 with and without the excluded pairs; expected to change little, because the F0 control already requires a futures contract and none of the 618 had one). The live bot is not affected (it only trades futures-listed coins; no live file is changed).
