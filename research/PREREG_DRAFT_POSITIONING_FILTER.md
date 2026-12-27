# PREREG DRAFT - I-020: ONE entry-filter family on derivatives positioning (OI, taker flow, premium)

**STATUS: DRAFT 2026-12-27 (Lane B), NOT FROZEN. Sent to Ahmed for the independent reviewer BEFORE the freeze. Version 3 of the draft (2026-12-27: Ahmed's answers - direction fixed, whole funding-covered span - and the independent reviewer's read, items a-f). Nothing below is changed after the freeze commit; a change = a new dated version. No number of this family exists yet: no derivatives file has been downloaded for it, no signal has been joined to it.**
Frame: Ahmed's priority 2026-12-27 (trade selection and new indicators). Depends on: (1) funding charged inside the research simulation (B3, `spot_report.set_funding`, branch rm/B-funding-sim), (2) the derivatives archive joined point-in-time (section 3). LOW tier, research / trainer only; the bot, the champion and every limit are untouched. Alpha rule of the brain: the Holm level of the month is the yearly 0.05 / 12 = 0.0042.

## 1. Question
Does removing the control's signals that sit in the CROWDED tail of ONE positioning measure (open-interest change, taker flow, premium) improve the book, when the freed slots are refilled by the next-ranked signals, net of funding?

## 1b. Rationale (written before any data; Ahmed 2026-12-27)
The filter REMOVES trades that stand on the CROWDED side of the book: a short when shorts are crowded, a long when longs are crowded. Crowding shows as (a) aggressive taker flow in the trade's own direction (sell imbalance for a short, buy imbalance for a long), (b) a basis on the trade's own side (negative premium for a short, positive premium for a long), (c) open interest rising (new leveraged positions, either side). The 12-10 autopsy found shorts stopped out in a squeeze: a crowded short is fuel for a squeeze, a crowded long for a flush. The hypothesis is that such trades have a worse net R than the others, and that the next-ranked signals fill the freed slots at least as well. The opposite rule (keep ONLY the crowded-side trades) is the mirror; it is printed as REPORT ONLY and carries no verdict.

## 2. Control, arms, family (fixed)
* Control F0x: the futures-listed S0 book on the PIT universe with the E1-E3 exclusion, CURRENT plan, cap 5, one position per coin, c2 off, the live ranking rule, decision risk 0.35 % (as PREREG F-FILTER template v2 section 3).
* Arm F = the same candidate signals MINUS those matching the rule, then the same ranking and cap (`pseries_research.variant`): a skipped signal frees its slot. Three arms, ONE family, all rules and directions fixed here:
  * **P1 open interest:** remove a signal (either side) when oi24 is in the TOP tertile (a leverage build-up).
  * **P2 taker flow:** remove a LONG when tk24 is in the top tertile and a SHORT when tk24 is in the bottom tertile (the trade chases the aggressive flow).
  * **P3 premium:** remove a LONG when prem is in the top tertile and a SHORT when prem is in the bottom tertile (the trade is on the crowded side of the basis).
* The direction of every rule is the crowding hypothesis of section 1b (decided by Ahmed 2026-12-27) and is NOT searched. The mirror rules (keep only the crowded-side tail, i.e. remove everything else) are printed as REPORT ONLY, never a verdict, never in Holm.
* Holm: the P-values of P1-P3 enter `brain.holm_month` TOGETHER with every other idea tested in the same month (all ideas of the month, separately per stress arm, level yearly 0.05 / 12 = 0.0042); this prereg does not run a private Holm over {P1, P2, P3} alone.

## 3. The three measures (point-in-time; decision time T = the open of the entry bar = the close of the signal bar)
* **oi24** = OI(T - 5 min) / OI(T - 24 h - 5 min) - 1, OI = `sum_open_interest` (contracts, not value) of the last metrics row with create_time <= the target; a row more than 30 min before its target counts as missing.
* **tk24** = the mean over the metrics rows with create_time in (T - 24 h - 5 min, T - 5 min] of (r - 1) / (r + 1), r = `sum_taker_long_short_vol_ratio` (taker buy volume / taker sell volume of the 5-min period); rows with r not finite or <= 0 are dropped; fewer than 200 of the 288 rows = missing.
* **prem** = the close of the 1 h premium-index kline that OPENED at T - 2 h (it closed at T - 1 h, a full bar older than the decision; the T - 1 h bar closes AT T and would sit on the decision time itself, with no lag like the metrics' 5 minutes; reviewer 2026-12-27): (the premium-index kline's close IS the premium, (mark - index) / index; no recomputation).
* The 5-minute lag is the point-in-time guard (a metrics row stamped t may describe the period ending at t). The archive is read at its published stamps only; nothing is forward-filled across a gap longer than 30 min (missing = the signal is never filtered by that arm).
* Tercile cuts: the cut of fold q is fitted on the futures-listed candidate signals of the folds BEFORE q only (no outcome); fewer than 300 of them with a value = the fold is unfiltered (as the F-FILTER template). The terciles are pooled over coins (not per coin).
* Live feasibility is NOT a condition of this screen (the metrics and premium series are public REST in the bot's world; futrec records premium and OI hourly). It is the question of the shadow stage (section 8).

## 4. Data and inputs (pinned)
* Archive: `futarchive.py` extended to the metrics (daily files, 5-min rows) and premium (monthly 1 h) of EVERY PIT member that is futures-listed in the window; funding (monthly). Checksummed, cached, resumable, time-limited; one file = ~12 KB, about 100k files for 2 years of ~140 coins (the download stage runs inside the ONE combined report-only run after the 2027-01-04 brain month).
* `MONTHLY_PIT_UNIVERSE=true`, `MONTHLY_PIT_EXCLUDE=true`, `MONTHLY_END_MS` = the start of the run month, 8 paired refit windows (3-day steps), seeds 7 / 11 / 13 in all 8 windows, STRESS 0.03 R per stop-loss exit.
* **Funding is in the book** (primary statistic is NET of funding, arm and control alike; gross is printed next to it). Funding archive months lag; the evaluated segment ENDS at the last date fully covered by the funding files (`sig['fund_covered']`); if that segment is shorter than 120 days: NOT TESTABLE (counted, no verdict).
* **The whole span is used:** the segment STARTS at the first month, as early as 2021 where the klines and the archive reach, in which the three series exist for at least 80 % of the candidate signals (coverage printed per month); earlier months are left out of BOTH arms. It ENDS at the last funding-covered date. The 120 days are only the floor below which nothing is tested.

## 5. Verdict (the P-series / R1 IMPROVEMENT rules of F-FILTER template v2 section 4; nothing relaxed)
On the evaluated segment, arm vs control, each on its own portfolio, per stress arm: (i) mean net-of-funding R difference >= +0.02 R; (ii) paired 7-day-block t >= 2 AND the `holm_month` adjusted p (all ideas of the month) < 0.0042; (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) difference > 0 in all but one of the half-years of the segment; (v) not negative on longs and on shorts; (vi) return at 0.35 % not lower by > 10 % of itself; (vii) trades per month not reduced by > 30 %; (viii) beats the control in >= 6 of 8 windows, seeds 11 / 13 with seed 7's sign; (ix) the GROSS (before funding) paired mean-R difference is >= 0 as well, in base AND stress, so a rule cannot pass only by dropping funding-expensive trades.
p-value: `s0l_research.paired_block_boot`, window 0 / seed 7, 2000 draws, seed 20270105. PASS needs base AND stress; base only = FRAGILE; significantly negative = WORSE. An arm that changes fewer than 40 of the control's trades = underpowered, no verdict (it stays in Holm).
Printed beside every verdict (reviewer items c-e): the whole result AGAIN without the last 6 months of the segment, and how many removed trades fall in December 2026 (the idea came from the 12-10 autopsy, so that month is not independent evidence); the share of feature values taken from a 1000x contract and a plain-contract-only sensitivity line (`derivs.build_features(plain_only=True)`); the removed trades by coin volume tier (vol24 terciles of the book, so the rule is not a hidden size filter);  mean R, day-block SE and lb95 of both arms and of the difference, base and stress, net and gross; how many trades each rule removes per month, by side; the funding cost of the removed trades vs the kept ones (a rule that only avoids funding is NOT a signal and says so).

**Minimum detectable effect (printed BEFORE any arm number, from the control only):** MDE = 2 x sqrt(2) x the 7-day-block bootstrap SE of the control's mean net R (an upper bound for the paired difference). If MDE is larger than the success margin, every verdict line says "underpowered for the margin" next to it (the verdict itself is unchanged).

## 6. Near-duplicates (checked before the draft)
I-005 (higher-timeframe BTC alignment: aligned trades did worse), the brain's F-FILTER grid (the champion's own columns; none is OI, taker or premium), S7 / R-model v3 (futures data as MODEL features, not a filter on the champion's signals; the model arms were NO EVIDENCE). The champion's feature list holds no derivatives column, so P1-P3 are not repeats of a filter the brain could already try.

## 7. Stop rules
A stressed control that takes different trades = STOP (NEEDS DECISION). Any archive checksum failure after one refetch = STOP. Coverage below 80 % for every month = NOT TESTABLE. Over the time guard = NOT COMPLETED (counted). No trade in the segment = NO TRADE.

## 8. What a pass means
A SCREEN, not a result for Ahmed. A pass needs the sealed forward holdout (one look, no worse than F0x on mean R and stressed maxDD) AND a shadow book with its own live-feasible data feed (a separate build, Ahmed's decision). The SL rule is never touched; any live use is Ahmed's alone.

## 9. Open items for Ahmed and the reviewer
1. (Closed 2026-12-27: direction = remove the crowded side, section 1b.)
2. (Closed 2026-12-27: 120 days is the floor; the whole funding-covered span from 2021 is used.)
3. Whether net-of-funding should also be the headline for the existing F-FILTER grid (this prereg does it for P1-P3 only).
4. Download size: the daily metrics files over the whole span (about 5 years x 365 days x ~140 coins) are several hundred thousand requests (~12 KB each, a few GB). The download stage is time-limited and resumable; if one run does not finish it, the evaluated segment is the part that is covered and the rest is counted, not guessed.
