# PREREG (auto-frozen by the research brain) - {{id}}: F-SIZE sizing overlay, components {{components}}

TEMPLATE STATUS: FROZEN 2026-12-08 - written by Lane B, reviewed by Claude, OK by Ahmed 2026-12-08 (section 4 live-use limits added at his request). Any change = a new template version (new dated commit), never an edit of a month already frozen from this one. TEMPLATE v2 2026-12-09 (Ahmed, QA finding 2): the data end MONTHLY_END_MS is the START of the brain month (UTC 00:00 on day 1) for every month after 2026-12, so the data advances by itself; 2026-12 keeps the Gate-0 pin 1796169600000 (its preregs were rendered before this change and are untouched). Holm stays per month; a running count of all brain looks is printed with every month; the sealed forward holdout + shadow are the final judge. Nothing else changed. | v2 2026-12-26 (Ahmed + overall Claude, reviewer round): the Holm level of a month is the yearly 0.05 / 12 = 0.0042; months frozen from v1 keep 0.05
Month {{month}}; parameters {{params}}. Generated from research/autopilot/templates/F-SIZE.md; nothing below is chosen after any number of this idea exists.

## 1. Question
Does sizing the trades of the control book by the RM1 component(s) {{components}} ({{target}}) reduce risk or improve return compared with the SAME trades at flat size?

## 2. Control, arms, data (fixed)
* Control: F0x = the futures-listed S0 book on the PIT universe with the E1-E3 exclusion (the standing research control since 2026-12-07), CURRENT plan, cap 5, one position per coin, c2 off, the live ranking rule, decision risk 0.35 %.
* Arm A: the same trades, per-trade risk = s1rm1_research.fit_and_size with only the components {{components}} free (each chosen per fold from the grid {0, 0.15, 0.3} on the CLOSED trades of the earlier folds, >= 300 of them, else flat), RM1's calibration (mean multiplier 1 on the earlier trades), clip [0.714, 1.429], open-risk room 1.75 %, and RM1's invariants (a violation fails the run).
* Which ideas exist: the brain turns ONE or TWO of the four RM1 components on (confidence = margin tercile, concentration = correlation with the open positions, regime = BTC volatility tercile, drawdown = the book's own drawdown state); 'on' means the component's strength may be chosen from the grid per fold, so a fold can still pick 0. An idea within one on/off step of a FAILED idea (I-001 = concentration alone, RM1 = all four) is never proposed.
* Comparator K0: the same trades at flat size equal to arm A's realised mean risk (so return differences are not a leverage effect).
* Inputs pinned: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS={{end_ms}}, 8 paired refit windows (3-day steps), seeds 7 / 11 / 13 in all 8 windows, STRESS 0.03 R per stop-loss exit.

## 3. Verdicts (RM1 section 5 rules; nothing relaxed)
* RISK REDUCTION: MTM maxDD better by >= 2 points; bootstrap (7-day blocks, 2000, seed 20261205) median and 5 % quantile of the maxDD difference >= 0; return not lower by > 10 % of itself; Calmar higher; return >= 0 in >= 4 of 5 half-years; criterion 8 (maxDD better in >= 6 of 8 windows); seeds 11 / 13 same sign as seed 7; Holm p < 0.0042 (yearly 0.05 / 12).
* The p-values entering Holm: RISK REDUCTION = the paired block-bootstrap p of the maxDD difference, IMPROVEMENT = that of the return difference (s1rm1_research.boot_equity / boot_summary, window 0 / seed 7).
* IMPROVEMENT: return higher by >= 10 % of K0; MTM maxDD not worse by > 1 point; return higher in >= 4 of 5 half-years; criterion 8 (return higher in >= 6 of 8 windows); seeds 11 / 13 same sign; Holm p < 0.0042 (yearly 0.05 / 12).
* Holm: across ALL ideas of the month ({{n_ideas}} ideas x RR and IMP = {{holm_size}} tests per stress arm, base and stress separately). PASS needs base AND stress; base only = FRAGILE (not a pass).
* Verdict on seed 7 x 8 windows; window 0 / seed 7 gives the full statistics.

## 4. What a pass means
A SCREEN on looked-at data (the PIT search window has been read many times; DSR with N = every ledger row). A month-Holm pass is NOT shown to Ahmed as a result: it must first pass the sealed FORWARD holdout (from the autopilot freeze; first look ~2027-04; one look, must not be worse than K0 on return and stressed maxDD) AND shadow (150 trades AND 20 signal days after the freeze); only then is it reported to Ahmed; sizing is a risk setting: any live use is Ahmed's decision alone (flag default off, G2 unchanged at defaults, safety review). The SL rule is never touched.
Any live use must ALSO keep, as hard limits checked in code (Ahmed 2026-12-08): (i) per-trade risk <= 0.5 % of equity (the research clip 1.429 x 0.35 % = 0.50 % is the ceiling, never above it); (ii) total open risk never above today's 1.75 %; (iii) no size increase while the book is in drawdown (a multiplier above 1 is capped at 1 whenever equity is below its running peak), whatever the component.

## 5. Stop rules
RM1 invariant violation or a stressed control that takes different trades = STOP (NEEDS DECISION) for the whole month. Over the time guard (90 min of this idea's own share) = NOT COMPLETED (counted in the ledger).
