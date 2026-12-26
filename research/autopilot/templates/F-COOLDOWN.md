# PREREG (frozen by the research brain from a human-reviewed template) - {{id}}: F-COOLDOWN entry cooldown, {{filter}}

TEMPLATE STATUS: FROZEN 2026-12-09 - written by Lane B, reviewed by Claude, OK by Ahmed 2026-12-09. Any change = a new template version (new dated commit), never an edit of a month already frozen from this one. TEMPLATE v2 2026-12-09 (Ahmed, QA finding 2): the data end MONTHLY_END_MS is the START of the brain month (UTC 00:00 on day 1) for every month after 2026-12, so the data advances by itself; 2026-12 keeps the Gate-0 pin 1796169600000 (its preregs were rendered before this change and are untouched). Holm stays per month; a running count of all brain looks is printed with every month; the sealed forward holdout + shadow are the final judge. Nothing else changed. | v2 2026-12-26 (Ahmed + overall Claude, reviewer round): the Holm level of a month is the yearly 0.05 / 12 = 0.0042; months frozen from v1 keep 0.05
Month {{month}}; parameters {{params}}. Generated from research/autopilot/templates/F-COOLDOWN.md; nothing below is chosen after any number of this idea exists.

## 1. Question
Does declining a NEW entry on a coin and side whose last trade in the book ended with a stop-loss exit within the last W hours ({{filter}}) improve the book, when the freed slots are refilled by the next-ranked signals?

## 2. Where the idea comes from (evidence, read before the freeze)
{{evidence}}
The entry check (research/RESULTS_ENTRY_CHECKS_20261209.md) read ONLY the control's walk-forward trades entered in the FIRST 2 half-years of the search window (the scan segment); it was one of 36 looks, and the 24 h window was the best of four NESTED windows (6 / 12 / 24 / 48 h, all negative). The window here is fixed by this prereg and is not tuned on the confirmation segment.

## 3. Control, arm, data (fixed)
* Control: F0x = the futures-listed S0 book on the PIT universe with the E1-E3 exclusion (the standing research control since 2026-12-07), CURRENT plan, cap 5, one position per coin, c2 off, the live ranking rule, decision risk 0.35 %.
* Arm F: the same candidate signals and the same ranking and cap, with ONE added rule in the portfolio walk (signal hour ascending, score descending, coin id): a signal is not opened when the ARM's own last taken trade on the same coin and side ended with a stop-loss exit and the signal hour is within W hours of that exit hour (entry hour + bars held). A skipped signal frees its slot for the next-ranked one. The rule reads only trades that have already exited (one position per coin: a coin's previous trade has exited before its next signal can open), never a later bar, and fits nothing (no cut, no threshold, no parameter learned).
* A stop-loss exit = the trade's stressed R is below its base R (the 0.03 R stop slippage is charged only when the stop fires); the same flag is used in both stress arms, which are checked to take the same trades.
* The rule never touches an open position, its stop-loss, its targets or the sizing: it only declines NEW entries. Fewer entries, never a wider or removed SL.
* Inputs pinned: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS={{end_ms}}, 8 paired refit windows (3-day steps), seeds 7 / 11 / 13 in all 8 windows, STRESS 0.03 R per stop-loss exit.

## 4. Verdict (the P-series / R1 IMPROVEMENT rules; nothing relaxed), read ONLY on the confirmation segment
* Confirmation segment = trades entered from the start of the 3rd half-year of the search window to its end (the entry check and the loss autopsy never read it). All statistics below are on it, arm vs control, each on its own portfolio.
* IMPROVEMENT, per stress arm: (i) mean R diff >= +0.02 R; (ii) paired 7-day-block t >= 2 AND month-Holm p < 0.0042 (yearly 0.05 / 12); (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) diff > 0 in all but one of the confirmation half-years; (v) not negative on longs and on shorts; (vi) return at 0.35 % not lower by > 10 % of itself; (vii) trades per month not reduced by > 30 %; (viii) beats the control in >= 6 of 8 windows; seeds 11 / 13: the 8-window mean difference has seed 7's sign.
* The p-value entering Holm: the paired 7-day-block bootstrap p of the mean R difference (s0l_research.paired_block_boot, window 0 / seed 7, 2000 draws, seed 20261205).
* Holm: across ALL ideas of the month ({{n_ideas}} ideas, {{holm_size}} tests per stress arm, base and stress separately). PASS needs base AND stress; base only = FRAGILE (not a pass); a significantly negative difference = WORSE.

## 5. What a pass means
A SCREEN. A month-Holm pass is NOT shown to Ahmed as a result: it must first pass the sealed FORWARD holdout (from the autopilot freeze; first look ~2027-04; one look; must not be worse than F0x on mean R and stressed maxDD) AND shadow (150 trades AND 20 signal days after the freeze). The rule needs the bot's own stop-loss history of a coin and side, which is NOT a model column and not a column of the bot's X row: the bot-side winner format for it is built ONLY AFTER a research pass (Ahmed 2026-12-08), by Lane A, HIGH tier (flag default off, G2 fingerprints unchanged at defaults, safety review). Any live use is Ahmed's decision alone. The SL rule is never touched.

## 6. Stop rules
A stressed control or arm that takes different trades = STOP (NEEDS DECISION) for the whole month. Over the time guard (90 min of this idea's own share) = NOT COMPLETED (counted in the ledger). No trade in the confirmation segment = NO TRADE (counted).
