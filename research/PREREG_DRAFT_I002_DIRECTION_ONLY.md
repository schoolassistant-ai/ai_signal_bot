# PREREG DRAFT - I-002: direction-only (trade the market direction itself, no coin selection)

**STATUS: DRAFT v0 2026-12-07 (Lane B). NOT FROZEN. MAY CHANGE AFTER THE R-MODEL RESULT (the signal source in section 3 depends on it). Nothing has been run. A new instrument / a new kind of book is HIGH tier for any live use (flag default off, the SL rule, safety review, Ahmed decides).**

## 0. Why (looked-at data, so a SCREEN)
RESULTS_S1RM1_PIT edge decomposition: F0's mean R is +0.117; the equal-weight market return over each trade's hold in the trade's direction is +0.183 R (156 %), the coin-specific remainder -0.066 R; shorts +0.293 market part. Read naively, holding the market in S0's direction over S0's hours would have beaten S0's coin choice. That reading uses S0's own entries and holds; a stand-alone direction book has to make its own entries, pay its own costs and funding, and keep an SL - this prereg tests that.

## 1. Instruments (each is its own arm)
 * **D-BTC:** BTCUSDT perpetual. **D-ETH:** ETHUSDT perpetual.
 * **D-BSK:** an equal-weight basket of the 10 most liquid futures-listed tier coins at the last PIT re-rank (fixed between re-ranks, E1-E3 exclusion applied; BTC and ETH included if they qualify), entered and exited together; costs per leg.
 * All on the PIT data, pinned END_MS 1796169600000, the S0 folds and 8 paired refit windows.

## 2. Trade rule (fixed, not tuned)
 * Decision at the close of each hour h; entry at the open of h+1 (next bar). At most ONE open position per instrument; a new entry only after the previous one is closed.
 * Exit: after 48 h (the R-model target horizon), or at the SL, whichever comes first. **The SL is always set:** 2.0 x ATR14 (hourly) of the instrument (basket: of the basket's equal-weight index) from the entry; never moved, never widened. R = P&L / that risk.
 * Costs: taker 0.0004 per side per leg, the actual funding settlements over the hold from the archive (`fundingRate`; it matters - a short book earns or pays funding), STRESS 0.03 R per SL exit (and per time exit if the exit prereg's Q4 answer is yes, for consistency).
 * Size: risk 0.35 % per position at the decision; MTM equity for drawdown.

## 3. Signal source (DEPENDS ON THE R-MODEL RESULT - chosen in the freeze, before any direction-only number is computed)
 * **If R-model Stage F-R PASSED:** q (the R-model's out-of-sample P(up)): long if q >= the fold's TRAIN upper tercile of q, short if q <= the TRAIN lower tercile, flat otherwise. q is refit per window with seeds 7, 11, 13.
 * **If Stage F-R did NOT pass:** the direction-only study is answered mostly by that failure (no market-direction model with skill = nothing to trade). Proposal: run ONLY the report-only D0 below and park I-002; OR (Ahmed's choice) test S0's aggregated stance (long minus short S0 signal count in the hour, thresholds from train terciles) as the signal - noting that its AUC was printed as an F-R baseline, so that is also a looked-at choice.
 * **D0 (report-only, always):** the "F0 basket shadow": every F0x trade replaced by D-BSK in the same direction over the same entry hour and the same hold (the decomposition as a tradable book: costs, funding, ATR SL on the basket). This says how much of the 156 % survives costs and an SL - with S0's entries, so it is a ceiling, not a strategy.

## 4. Comparisons and verdict
 * Each instrument arm vs (i) F0x at the same risk per trade (daily-return series, paired by day: mean daily return, MTM maxDD, Calmar) and (ii) its cheap baselines on the same hours: always-short, the trend rule (sign of btc_d_ema200), buy-and-hold with the same SL / 48 h exit.
 * **IMPROVEMENT** (per arm; Holm over the 3 arms, base and stress): mean R per trade >= +0.02 above the best baseline with paired day-block t >= 2, stressed lb95 > 0, >= 4 of 5 half-years positive, long and short each not negative, criterion 8 (better than the best baseline in >= 6 of 8 windows), consistency over seeds 11 / 13 as in I-001 section 4 (if q is refit). The comparison with F0x is REPORTED (a direction book is not a replacement claim without a combined-book study).
 * Reported: trades per month, long / short share, funding paid per trade in R, the share of SL exits, the hold distribution, the correlation of the daily P&L with F0x's (a direction book that is ~F0x again adds no diversification).

## 5. Cost / order
After the R-model report (this file is updated then). Trainer (LOW): the simulation is cheap (3 instruments, hourly decisions); q is already produced by the R-model stage. Funding history from the archive (one download, cached).

## 6. Open points (for Ahmed; most wait for the R-model result)
 1. Instruments: BTC, ETH and a 10-coin basket - or only the basket (it is what the decomposition measured)? 2. SL 2 x ATR14 and a 48 h time exit: fixed proposals, not tuned. 3. If F-R fails: park I-002 after D0, or test S0's stance? 4. Should a pass lead to a combined-book study (F0x + a direction book at split risk) instead of a stand-alone shadow?

## Ahmed 2026-12-07
Agreed as drafted; if the R-model Stage F-R fails, I-002 is PARKED after the report-only D0 check (no S0-stance arm).
