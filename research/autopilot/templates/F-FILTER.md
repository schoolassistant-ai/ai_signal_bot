# PREREG (auto-frozen by the research brain) - {{id}}: F-FILTER entry filter, {{filter}}

TEMPLATE STATUS: FROZEN 2026-12-08 - written by Lane B, reviewed by Claude, OK by Ahmed 2026-12-08. Any change = a new template version (new dated commit), never an edit of a month already frozen from this one. TEMPLATE v2 2026-12-09 (Ahmed, QA finding 2): the data end MONTHLY_END_MS is the START of the brain month (UTC 00:00 on day 1) for every month after 2026-12, so the data advances by itself; 2026-12 keeps the Gate-0 pin 1796169600000 (its preregs were rendered before this change and are untouched). Holm stays per month; a running count of all brain looks is printed with every month; the sealed forward holdout + shadow are the final judge. Nothing else changed. | v2 2026-12-26 (Ahmed + overall Claude, reviewer round): the Holm level of a month is the yearly 0.05 / 12 = 0.0042; months frozen from v1 keep 0.05
Month {{month}}; parameters {{params}}. Generated from research/autopilot/templates/F-FILTER.md; nothing below is chosen after any number of this idea exists.

## 1. Question
Does removing the control's signals that match ONE entry-time rule ({{filter}}) improve the book, when the freed slots are refilled by the next-ranked signals?

## 2. Where the idea comes from (evidence, read before the freeze)
{{evidence}}
The loss autopsy reads ONLY the control's walk-forward trades entered in the FIRST 2 half-years of the search window (the scan segment). Each cluster tested there is counted (ledger note); a cluster is proposed when its mean R is below the scan book's mean R by a day-clustered t <= -2 with >= 50 trades. Closed live / shadow trades (when the bot's file exists) only rank proposals; they never decide a verdict.

## 3. Control, arm, data (fixed)
* Control: F0x = the futures-listed S0 book on the PIT universe with the E1-E3 exclusion (the standing research control since 2026-12-07), CURRENT plan, cap 5, one position per coin, c2 off, the live ranking rule, decision risk 0.35 %.
* Arm F: the same candidate signals MINUS those matching the rule, then the same ranking and cap (pseries_research.variant): a skipped signal frees its slot for the next-ranked one.
* The rule reads one column of the champion's own feature list at the signal's (coin, hour) row, float32 as the trainer's matrix (the bot's shadow book reads the same column of that cycle's X row), plus the signal side. Tercile rules: the cut of fold q is fitted on the futures-listed candidate signals of the folds BEFORE q only (no outcome is used); with fewer than 300 of them the fold is unfiltered. Hour-block and weekend rules need no fit.
* Inputs pinned: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS={{end_ms}}, 8 paired refit windows (3-day steps), seeds 7 / 11 / 13 in all 8 windows, STRESS 0.03 R per stop-loss exit.

## 4. Verdict (the P-series / R1 IMPROVEMENT rules; nothing relaxed), read ONLY on the confirmation segment
* Confirmation segment = trades entered from the start of the 3rd half-year of the search window to its end (the autopsy never read it). All statistics below are on it, arm vs control, each on its own portfolio.
* IMPROVEMENT, per stress arm: (i) mean R diff >= +0.02 R; (ii) paired 7-day-block t >= 2 AND month-Holm p < 0.0042 (yearly 0.05 / 12); (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) diff > 0 in all but one of the confirmation half-years; (v) not negative on longs and on shorts; (vi) return at 0.35 % not lower by > 10 % of itself; (vii) trades per month not reduced by > 30 %; (viii) beats the control in >= 6 of 8 windows; seeds 11 / 13: the 8-window mean difference has seed 7's sign.
* The p-value entering Holm: the paired 7-day-block bootstrap p of the mean R difference (s0l_research.paired_block_boot, window 0 / seed 7, 2000 draws, seed 20261205).
* Holm: across ALL ideas of the month ({{n_ideas}} ideas, {{holm_size}} tests per stress arm, base and stress separately). PASS needs base AND stress; base only = FRAGILE (not a pass); a significantly negative difference = WORSE.

## 5. What a pass means
A SCREEN. A month-Holm pass is NOT shown to Ahmed as a result: it must first pass the sealed FORWARD holdout (from the autopilot freeze; first look ~2027-04; one look; must not be worse than F0x on mean R and stressed maxDD) AND shadow (150 trades AND 20 signal days after the freeze). The winner reaches the bot ONLY as a repo file research/brain/winners/<id>.json (one frozen threshold = the tercile cut over ALL futures-listed candidate signals of the search window), committed by Lane B and pushed in a gated train; the bot applies it to the champion's signals in a SHADOW book only. Any live use is Ahmed's decision alone (flag default off, G2 unchanged at defaults, safety review). The SL rule is never touched.

## 6. Stop rules
A stressed control that takes different trades = STOP (NEEDS DECISION) for the whole month. Over the time guard (90 min of this idea's own share) = NOT COMPLETED (counted in the ledger). No trade in the confirmation segment = NO TRADE (counted).
