# PREREG DRAFT v1 (NOT FROZEN) - F-SLW: SL width at entry, ONE idea: 3 ATR

Status: DRAFT for Ahmed's review (2026-12-09). Frozen only after (a) Ahmed's OK on the template and the idea, (b) the F-SLW runner is built and (c) the no-lookahead review. Until then the family is NOT ACTIVE (no runner). An ENTRY DESIGN tested in a research book: it never moves, widens or removes the stop-loss of a live position; any live use is Ahmed's decision alone (a different SL distance and size for NEW entries = a risk / sizing decision, HIGH tier for Lane A).

## A. Family template (what would live in research/autopilot/templates/F-SLW.md)

### 1. Question
Does opening new entries with the stop at k ATR (instead of 2 ATR), the SAME equity risk per trade (so a smaller position) and the targets at the same R multiples of the NEW risk (2R / 3R), improve the book on the confirmation segment?

### 2. Where the idea comes from (read before the freeze)
Ahmed 2026-12-09: the bot holds 48 h but sizes the stop on 1 h volatility (2 ATR). Entry checks 2 (research/RESULTS_ENTRY_CHECKS2_20261209.md; control F0x, window 0 / seed 7, scan segment = first 2 half-years, 639 trades, 6.9 months; ledger I-010): the whipsaw diagnostic did NOT show a stop hit just before the move (10 % of stop exits later reach TP1 vs a 35 % base rate), but the re-run with a wider stop was weakly positive: SL 2.5 / 3 / 4 ATR = +1.27 / +1.87 / -2.89 R per month vs the control's +5.2 (day-block t 0.37 / 0.45 / -0.56; stressed +1.89 / +2.83 / -1.62). Caveats, all of them: the best of THREE cells, |t| < 0.7, ONE window / ONE seed, scan segment only, 21 % fewer trades at 3 ATR (positions stay open longer). It is a reason to preregister, not evidence of an edge.

### 3. Control, arm, data (fixed)
* Control: F0x (futures-listed S0 book, PIT universe + E1-E3 exclusion), CURRENT plan (SL 2 ATR, TP legs 0.5 at 2R and 0.5 at 3R, 48 h time exit), cap 5, one position per coin, c2 off, the live ranking rule, decision risk 0.35 %.
* Arm: the same candidate signals, ranking and cap; per trade the stop is {{sl_atr}} ATR below / above the entry open (risk = {{sl_atr}} ATR), the position is sized to the same equity risk (R is per unit of the new risk), TP legs at 2R and 3R of the new risk ({{tp1_atr}} / {{tp2_atr}} ATR), the 48 h time exit unchanged, the bar order unchanged (SL first, then TP legs; SL and TP in one bar = SL). The portfolio is re-run with the new holding times (slots stay busy longer; a freed slot goes to the next-ranked signal).
* Costs: the label cost (0.0008 of price per side) is charged on the actual notional, so it is fewer R at a wider stop; stress: the SAME price slippage as the control (0.03 R at 2 ATR = 0.06 ATR) charged on the fraction closed by a stop, i.e. {{stress_r}} R at {{sl_atr}} ATR. Both stress arms must take the same trades (checked).
* Nothing is fitted: k is fixed by the frozen idea; no threshold or cut is learned.
* Inputs pinned: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS={{end_ms}}, 8 paired refit windows (3-day steps), seeds 7 / 11 / 13 in all 8 windows.
* Reported next to the verdict (not criteria): trades per month, stop-loss exit share, time-exit share, mean position size relative to the control (about 2 / k), the R per month and the maxDD in the same units.

### 4. Verdict (the P-series / R1 IMPROVEMENT rules; nothing relaxed), read ONLY on the confirmation segment
Confirmation segment = trades entered from the start of the 3rd half-year of the search window (the entry check read only the first 2). Per stress arm: (i) mean R diff >= +0.02 R; (ii) paired 7-day-block t >= 2 AND month-Holm p < 0.05; (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) diff > 0 in all but one of the confirmation half-years; (v) not negative on longs and on shorts; (vi) return at 0.35 % not lower by > 10 % of itself; (vii) trades per month not reduced by > 30 % (the scan segment showed -21 %: close to the limit, reported honestly); (viii) beats the control in >= 6 of 8 windows; seeds 11 / 13 have seed 7's sign on the 8-window mean. p for Holm = the paired 7-day-block bootstrap p of the mean R difference (window 0 / seed 7, 2000 draws, seed 20261205). Holm across ALL ideas of the brain month (this family adds ONE test per stress arm); the brain's running look count (all cells of entry checks 1 / 2 included) is printed with the month. PASS needs base AND stress; base only = FRAGILE; significantly negative = WORSE.

### 5. What a pass means
A SCREEN only. It must pass the sealed FORWARD holdout (from the freeze; first look ~2027-04; one look; not worse than F0x on mean R and stressed maxDD) AND shadow (150 trades and 20 signal days). Mean R in these books is per unit of risk: a smaller position per trade is part of the design, so the live implications (notional, leverage and margin of a wider stop at the same equity risk, fee drag, slot usage) must be reviewed by Lane A (HIGH tier: entry, SL distance, sizing; flag default off; G2 fingerprints unchanged at defaults; safety review). Any live use is Ahmed's decision alone. A live SL is never removed or widened.

### 6. Stop rules
A stressed control or arm that takes different trades = STOP (NEEDS DECISION) for the month. Over the time guard = NOT COMPLETED (counted). No trade in the confirmation segment = NO TRADE (counted).

## B. The ONE idea (what the brain would freeze as A-YYYY-MM-NN)
{"sl_atr": 3.0}: stop 3 ATR, TP legs at 6 ATR (2R) and 9 ATR (3R), same equity risk. Chosen over 2.5 ATR because it was the best of the three cells on both base and stressed; the choice is made on the scan segment and is judged on the confirmation segment, which has not been read. 2.5 ATR is NOT run unless Ahmed decides so (it would be a second test in the month's Holm family).

## C. What is needed before freezing
1. Ahmed's OK on A and B (open questions below).
2. Runner: `slw_arms` in brain.py reusing the validated entry_checks2 re-simulation (equals the control at 2 ATR / 48 h on all candidates), per window and seed, base + stress; registered in FAMILIES (status ACTIVE only when the template carries the FROZEN marker); tests (equality at 2 ATR, causality, same trades in both stress arms, unit conversion of the slippage).
3. No-lookahead review (the re-simulation reads only the trade's own bars up to its exit).
4. Frozen with the brain tooling in the month it will run (auto month: 2027-01-04, data end = 2027-01-01 00:00 UTC; or by hand like Q-010).

## D. Questions for Ahmed
1. Run 3 ATR only (as drafted), or 2.5 and 3 (two tests, a stricter Holm)?
2. Is a wider entry stop at the same equity risk (smaller notional) a design you accept to study, knowing any live use is yours alone?
3. Auto month 2027-01-04 or a by-hand month after Q-010?
