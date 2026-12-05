# PREREG addendum - batch-1 (B1 / B2 / B3) re-run on the PIT spot baseline

**STATUS: FROZEN 2026-12-05 (v2; Ahmed's answers to the three open items folded in, section 7).** The rules, thresholds, criteria and Holm families of PREREG_B1_SL_MANAGEMENT (frozen 2026-11-18), PREREG_B2_MACRO_EVENTS (frozen 2026-11-18, event file sha256 3fe48645...) and PREREG_B3_CONCENTRATION (frozen 2026-11-19) are NOT changed. This addendum lists only what the move from the futures T1.1d build to the point-in-time spot walk-forward forces, plus the stress column Ahmed asked for on 2026-12-04. Frame: DESIGN_STRATEGY_LAB section 11 order ("batch-1 tests on PIT"); run together with S0L (PREREG_S0L_LABEL section 9) in ONE report-only run; batch-1 is never read by the S0L verdict and S0L never enters a batch-1 family.

## 1. Data (replaces "Baselines and data" / "Data / protocol" of each prereg)
 * Signals: the walk-forward signals of the Gate-0 PIT run (PREREG_GATE0_PIT, frozen 2026-12-03): spot xs1 recipe, point-in-time universe, `MONTHLY_END_MS=1796169600000`, train_q95, quarterly folds, 365 d minimum train, purge >= 48 h, tier **vol24 >= 5M$** (the live spot filter; the futures studies used 10M$). Expected about 89 000 tier signals (the Gate-0 PIT log: 89 035).
 * Plans, SL, 48 h exit, label cost, cap 5, one position per coin, priority, **risk 0.25 % compounding**: exactly as frozen. Every verdict number is the frozen one at 0.25 %.
 * Bars: the study modules expect a contiguous hourly array with a "filled bar" flag in column 7 (the futures cache format). The spot arrays (7 columns, holes allowed up to 0.5 % by the monthly fetch) are re-indexed onto a contiguous hourly grid: a missing hour becomes a flat bar at the previous close with zero volume and flag 1 (the futures convention; B2's event ratio already ignores flagged bars). The dead-pair padding of the PIT run (52 flat bars after the last real close) is kept as is. The report prints how many taken trades have a filled bar inside their 48-bar window.
 * Signals that the run's decision-table simulator could not simulate (data end inside 48 bars / no ATR) are removed before the studies, so every study sees the same signal set as the decision table.

## 2. Integrity gates (replace the T1.1d / T2.1 reference numbers; every other gate of the three preregs runs unchanged)
 * **G-PIT-1 (replaces T1.1d control and RESULTS_T2_1 regression, unstressed arm):** the study's CURRENT baseline reproduces the Gate-0 PIT arm: n 2290 (+-1) and mean R +0.1111 (+-0.002). Otherwise batch-1 STOPS and reports why (S0L is not affected).
 * **G-PIT-2 (stressed arm):** CURRENT and TP1 baselines reproduce the same run's decision table (which carries the 0.03 R stress): n within 0.5 %, mean R within 0.002 (the tolerance covers only the filled bars above; the count of differing trades is printed).
 * B1 integrity 3 / 4 / 5, B2 3b / 3c / 4, B3 3 / 4b: unchanged (they are internal to the code).
 * B2 event coverage: the PIT data ends 2026-12-02 00:00 UTC, before the first release not in the file (2026-12-04 13:30 UTC): OK by construction; the stage still checks it.
 * B3 integrity 4 (reproduce the futures sigdump: 17 472 hours, 9.9 % burst hours) is futures-specific and is replaced by: the hourly table's entries == the label-plan portfolio's entries per hour and side (B3's own 4b). The burst-hour count and share at X = 25 % are printed (no target number).

## 3. Fixed parameters kept (no re-tuning on spot)
 * B1: s1..s5, triggers +1R / +2R, both tie rules (pessimistic = verdict, optimistic = bracket).
 * B2: e1a [-2 h, +3 h], e1b [-12 h, +3 h], e2 rho >= 1.0 with >= 6 prior events of the type, e3 half size; >= 40 affected trades else "underpowered"; event file unchanged (sha256 checked).
 * B3: N = 2, **X = 25 % kept from the futures dump** (fixed before any outcome; re-deriving X from a spot dump would be a new experiment); the eligible coins of an hour = rows with vol24 >= 5M$; c2 recomputed as the reference in the same run. B3's futures-era SECONDARY (live spot, 64 survivors, TP1, c2 on) is not run: the primary is now spot itself.

## 4. Stress and lower bounds (Ahmed 2026-12-04: the stress-adjusted lower bound next to every result)
 * Each study runs twice in the same process: **base** (no extra slippage: the frozen convention, the verdict) and **STRESS** (0.03 R extra stop-market slippage on every stop-loss exit, original or moved stop; `XR.STOP_SLIP_R`, restored afterwards). A verdict that changes under the stress is reported as "fragile" (P-series 0.7 convention), not a pass.
 * Next to every baseline and every rule / strategy row: mean R, the frozen per-trade SE, the **day-block SE** (cluster sums by UTC signal day, P-series 0.4) and the 95 % lower bound from the day-block SE, unstressed AND stressed.
 * Verdicts use the frozen statistics (paired per-trade t, Holm per baseline). Decided (section 7a): a pass whose paired difference has a day-block t < 2 is printed as "not robust to day clustering" and does NOT count as a screen pass.

## 5. What a pass means
The PIT walk-forward has been looked at (Gate 0, L0), so any pass is a SCREEN (P-series 0.3): it becomes a shadow candidate (B1: a shadow exit plan; B2 / B3: a shadow entry rule), and a live change is Ahmed's decision after the shadow evidence. Nothing here changes risk settings, the SL rule (B1 moves an SL only toward profit) or the live plan.

## 6. Run
Flag `MONTHLY_BATCH1_PIT=true` (new, default off), report-only, in the same run as `MONTHLY_S0L=true` (variables in PREREG_S0L_LABEL section 9). Order inside the run: S0L block first, then batch-1 (B1, B2, B3; each isolated: a failing study never stops the others or S0L). Cost: about 89 000 signals x (B1 ~ 12 specs, B2 4 rules, B3 3 rules) x 2 arms, the same order as the batch-2 SL-variants block (12 specs on 89 035 signals) times about 4; memory: paths are kept only for taken trades. The no-lookahead reviewer checks the adapter (re-indexing, signal filter, locate) before the run.

## 7. Decisions (Ahmed 2026-12-05, closed at this freeze)
 a. Day-block robustness: a pass with day-block t < 2 = "not robust", not a screen pass: YES ( the frozen B-series used per-trade SEs, which the P-series replaced because signals cluster by day).
 b. B3's X = 25 %: KEPT (the futures value; a spot-derived X would be a new experiment and would need a descriptive spot dump first).
 c. Risk: verdicts at 0.25 % as frozen; the 0.35 % cells printed descriptively next to them, never a verdict: YES.
