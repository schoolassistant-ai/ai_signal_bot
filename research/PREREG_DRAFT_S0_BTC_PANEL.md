# PREREG (FROZEN v2) - S0 + BTC / ETH multi-horizon panel as MODEL features (Ahmed's idea, 2026-12-08)

**STATUS: FROZEN 2026-12-09 (v2, dated commit; Ahmed decided to run G-PANEL on 2026-12-09 evening, the no-lookahead review of the builder is done and clean: see section 3). Any change after this commit = a new version, never an edit. PRIORITY CHANGED 2026-12-09 (Ahmed): G-PANEL is built and run BEFORE R-model v3, as soon as it is gated (Lane A's diagnostic: btc_ret168 was the top driver of all 18 shorts since 12-08; the model kept shorting through the bounce and had no long candidate for 2+ days). The builder (gpanel.py, flag MONTHLY_GPANEL, default off) exists on branch rm/B-gpanel; nothing has been RUN; no number below is a result except those quoted from RESULTS files. Ledger I-006, queue Q-012.**
v2 changes vs v1 (all made before any number exists, see sections 2-4): the breadth eligibility rule is stated exactly; criterion (ii) is the lb95 of the paired difference in EACH stress arm (the Holm over two arms of one test is dropped: it would be a no-op next to the lb95 gate); R-0 is implemented as three refits of the arm on SHUFFLED TARGETS (window 0 / seed 7).
Frame: a new model family (S0 retrained with more inputs), so it is a NEW TRIAL under the no-near-duplicate rule (new information: short-horizon BTC / ETH returns, daily-timeframe BTC trend, short-horizon breadth). It is not a re-run of R-model v2 / v3 (those predict the market direction as a separate model and use it as a filter or size input); here the columns go INTO S0's own L / S models and change which signals exist.

## 1. What changes vs the current S0 recipe (the only differences)
1. **One added feature group G-PANEL** (12 columns, section 2), appended to the champion's feature list (the 57 base columns + the XS columns of the futures trainer). Nothing is removed; no other column, parameter, label, threshold policy (train q95) or fold changes.
2. **Control = the same S0 recipe WITHOUT G-PANEL, refitted in the same window and seed** (not the live champion file): both arms see exactly the same rows, folds, seeds and costs, so the difference is the 12 columns alone.
3. Book: F0x (PIT + E1-E3 exclusion, futures-listed, CURRENT plan, cap 5, one position per coin, c2 off, the live ranking rule score_abs = p - thr, decision risk 0.35 %), base and stress 0.03 R per stop-loss exit.

## 2. G-PANEL: the added columns (all as of the CLOSE of hour h; returns in %, like btc_ret24)
| Column | Definition | Note |
|---|---|---|
| btc_ret1, btc_ret2, btc_ret6 | BTC close(h) / close(h - k) - 1 | btc_ret24 / btc_ret168 already exist |
| btc_d_ema50d, btc_d_ema200d | BTC close(h) / EMA_n of BTC's DAILY closes of COMPLETED UTC days (the day of h excluded) - 1 | the existing btc_d_ema200 is an EMA200 of HOURLY bars (about 8 days), not this |
| eth_ret1, eth_ret2, eth_ret6, eth_ret24, eth_ret168 | the same for ETHUSDT | ETH has no column today |
| xs_up1, xs_up4 | share (0..1) of the ELIGIBLE coins at hour h whose own 1 h / 4 h return is > 0. Eligible = PIT member at h AND real bars at h and h - k AND 24 h quote volume (sum of the 24 grid hours up to h) >= the 5 M USD tier; NaN with < 10 eligible coins | short-horizon breadth; xs_breadth_ema200 exists (share above EMA200) |
Market-level columns are identical for every coin in the hour (as the existing btc_* and xs_* columns).

## 3. Integrity (before any number is read)
* **No-lookahead review** (the no-lookahead-reviewer agent + a human read) of the G-PANEL builder BEFORE the run: every column at h uses bars with open time <= h only; the daily EMAs use completed days only; the breadth uses the PIT member set at h (no survivor).
* Unit tests: the as-of property on a synthetic series (a spike at h + 1 never changes a value at h); daily EMA on completed days; breadth NaN rule; the columns constant within the hour.
* **Review 2026-12-09 (no-lookahead-reviewer, read of gpanel.py + wiring): no value at hour h reads a bar after h.** Findings and what was done: (1) R-0 (shuffled targets) only guards the evaluation path, NOT a feature leak (a leaking column is useless once the targets are shuffled): the leak guard is the truncation test (every column up to the cut identical with and without the future; with members, a volume tier and a grid that is not midnight-aligned), a spike-at-h+1 test and a real-build_dataset row test; (2) crit_imp's extra return criterion was removed so the gate is exactly section 4; (3) memory: one allocation for the arm's X (about rows x 77 x 4 B), the live-tail matrix is dropped from the arm; (4) the NaN share of the daily-EMA columns over the training rows is printed (btc_d_ema200d is NaN for the first 200 days after the data start, while training rows start after 90 days warm-up: a tree could use "NaN" as a date proxy - reported, not changed).
* **Train / serve note:** if this ever passes, the live bot must compute the same 12 columns from its live bars (bot side = HIGH tier, Lane A: parity test of every column against the trainer on recorded bars, flag default off, G2 unchanged at defaults). Nothing of that is built before a pass. KNOWN LIVE GAPS (found in the review, to be solved before any bot work): (a) btc_d_ema200d needs 200 completed days of BTC, the live window is 2500 hourly bars (about 104 days; MIN_BARS 1000), so it needs a daily BTC feed (candle input = HIGH tier) or the column is dropped (a variant without it would be a new counted trial); the EMAs are also seeded at the first day of the data, so their values depend on the history length (the windowed-parity report of 2026-12-09 shows the same effect for existing features); (b) ETHUSDT becomes a live dependency; (c) the breadth is computed over the PIT quarterly members and the 5 M USD tier, the live bot needs the same population rule.
* R-0: three refits of the ARM with the training targets (RL, RS) randomly permuted across rows (window 0 / seed 7, fixed permutation seeds 20261209 + i) must not beat the control: mean-R difference arm(shuffled) - control <= max(0.08, 3 x the paired block SE). A failure = STOP (NEEDS DECISION), no verdict.
* Builder checks done in the tests: every column up to hour h is identical with and without the bars after h (truncation test) and unchanged by a regime break at h + 1; daily EMAs constant within the UTC day and equal to the EMA of the completed days before it; the breadth NaN / member / volume rules; every training row gets its own hour's value.

## 4. Gate and verdict (IMPROVEMENT, nothing relaxed)
* Pinned inputs: MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS=1796169600000, 8 paired refit windows (3-day steps), seeds 7 / 11 / 13 in ALL 8 windows.
* Primary, per stress arm (base and stress 0.03 R): the paired difference arm - control in mean R per trade, on the full walk-forward span of window 0 / seed 7:
  (i) difference >= +0.02 R; (ii) **lb95 of the paired difference > 0** in each stress arm, i.e. also on the stressed arm (7-day block bootstrap, 2000 draws, seed 20261205); (iii) MTM maxDD at 0.35 % not worse by > 1 point; (iv) difference > 0 in all but one half-year; (v) not negative on longs and on shorts; (vi) trades per month not reduced by > 30 %; (vii) the arm beats the control in >= 6 of 8 windows; seeds 11 / 13: the 8-window mean difference has seed 7's sign.
* PASS needs base AND stress; base only = FRAGILE (not a pass); a significantly negative difference (diff <= -0.02 R and t <= -2) = WORSE. One trial; no Holm correction is needed for a single test.
* Printed NEXT TO the verdict (not a criterion, Ahmed 2026-12-08): the arm's own stressed lb95 of mean R and the control's (the 12-20 live-review metric).
* Report only: gain share of the G-PANEL columns in both models; the signal-count change per month.

## 5. Cost (estimate, not measured)
* 8 windows x 3 seeds x 2 arms = 48 S0 walk-forwards + 3 shuffled refits; lab4 measured ~80-110 s per walk-forward with pinned threads -> **~70-95 min**, plus fetch (~5 min) and the panel build (< 5 min). MAX_RSS_MB 5300 (the arm's feature matrix is a second copy of X with 12 more float32 columns: about +0.5 GB on top of the 3.3 GB peak seen in the entry checks).
* Build: G-PANEL builder + tests + the arm wiring in the report-only job (Lane B, LOW: trainer / research only, flag default off), then the no-lookahead review, then one report-only run.

## 6. What a pass means
A SCREEN. A pass goes to the sealed forward holdout and SHADOW (the arm's model scored next to the live model, >= 150 trades and 20 signal days) before Ahmed sees it as a result; promotion only via /promote (Ahmed's decision), with the bot-side columns built and parity-tested first (HIGH, Lane A). The SL rule is never touched; RISK_PCT, MAX_OPEN_LIVE, leverage and the loss limits are unchanged.

## 7. Open points for Ahmed
1. The 12 columns of section 2 exactly (no search over other horizons or EMAs; any other set = a new counted trial) - OK? In particular: ETH 24 h / 168 h included, and breadth over 1 h / 4 h only?
2. Control = the same recipe refitted without G-PANEL in the same windows / seeds (not the live champion file) - OK?
3. Primary gate = the stressed lb95 of the paired DIFFERENCE > 0 plus (i), (iii)-(vii) - OK, or do you want the gate on the arm's own stressed lb95 of mean R (> 0) as the 12-20 review uses?
4. Order: after R-model v3's study run (which needs the futarchive download now running) - OK? **Superseded 2026-12-09: G-PANEL first, before R-model v3 (Ahmed).**

## Ahmed's answers 2026-12-08 (section 7)
1. The 12 columns of section 2: OK (exactly these; any other set = a new counted trial).
2. Control = the same S0 recipe refitted without G-PANEL in the same windows / seeds: OK.
3. Gate on the PAIRED DIFFERENCE: stressed lb95 of the paired difference > 0 plus the usual improvement criteria (i), (iii)-(vii) and the seeds rule; the arm's own stressed lb95 of mean R is printed next to it.
4. Order: after R-model v3's study run.
Freeze: after the no-lookahead review of the G-PANEL builder (built on an rm/B branch, flag default off), by a dated commit; no number of this test exists before it.
