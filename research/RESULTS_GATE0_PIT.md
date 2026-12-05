# RESULTS - Gate 0: PIT universe re-print (PREREG_GATE0_PIT, frozen 2026-12-03)
Runs (Railway futures-trainer, report only, MONTHLY_END_MS=1796169600000, stability 8, attr dump, stress 0.03): SV 2026-12-03 (15 min 35 s), PIT 2026-12-04 (1 h 52 m; the first PIT attempt of 12-03 stopped at fetch on the BTC lag guard, loader fix rm/B-pit-tail-fix). Logs: research/logs/gate0_sv_20261203.txt, gate0_pit_20261204.txt. Cut-off: `python pit_universe.py <sv log> <pit log>`.

## Verdict (section 5, CURRENT plan, taken trades, c2 off, unstressed)
**PARTLY SURVIVORSHIP**: PIT mean R +0.111 vs SV +0.153 (diff -0.042: below the -0.03 HOLDS bar, above the -0.05 SHRINKS bar); PIT day-block 95 % lower bound +0.015 (> 0); 5 of 5 half-years positive. Per the prereg: Step 1 (S0L label) next, the rest waits for its result.
Refit noise (8 shifted windows, CURRENT cap 5): SV +0.076 .. +0.137, PIT +0.064 .. +0.121 (range ~0.06): |diff| 0.042 is smaller than the spread -> "not distinguishable from refit noise" (information only; does not change the row).

| | SV | PIT |
|---|---|---|
| n (CURRENT, taken) | 2258 | 2290 |
| mean R | +0.153 | +0.111 |
| day-block SE / lb95 | 0.048 / +0.059 | 0.049 / +0.015 |
| 2024H2 / 2025H1 / 2025H2 / 2026H1 / 2026H2 | +0.42 / +0.19 / +0.13 / +0.11 / +0.15 | +0.01 / +0.06 / +0.12 / +0.12 / +0.17 |
| STRESS 0.03 R: mean R, lb95, halves+ | +0.137, +0.042, 5/5 | +0.095, **-0.002**, 4/5 |
| c2 off 0.35 %, decision table WITH the 0.03 R stress (both runs carried it): return, MTM maxDD (peak to trough), worst vs START | +186 %, -16.6 %, -4.6 % | +107 %, -19.7 %, -7.1 % |
| PORTFOLIO line (WF label plan) | n 2610, +0.141, maxDD(MTM) -13.3 % | n 2630, +0.113, maxDD(MTM) -15.3 % |

* The gap sits in the OLD folds (2024H2 +0.42 -> +0.01, 2025H1 +0.19 -> +0.06), where L0 showed the 64-list covered only ~22 % of eligible coin-hours and dead pairs ~21-26 %; from 2025H2 on PIT >= SV. As expected from the L0 scan.
* Under the stress cost the PIT lower bound is just below 0 (-0.002), which would be the SHRINKS row; the stress column is descriptive, not the verdict.
* Correction 2026-12-04: the c2-off 0.35 % row comes from the decision table, which carries the 0.03 R stress in both runs (its CURRENT mean R is the stressed +0.137 / +0.095), so SV vs PIT is like for like but it is NOT the unstressed book. The -19.7 % is peak to trough; the bot's equity stop is measured from the START baseline (execution.live_equity_baseline), and the worst equity vs the start over the full period was -7.1 %, so the stop never fired. The unstressed book at 0.25 / 0.30 / 0.35 % and the 6-month-start stop frequency are in the equity-stop study (rm/B-eqstop-study, MONTHLY_EQSTOP_STUDY).
* Forced closes of dead pairs: 0 taken trades in the PIT arm (25 member pairs ended inside the window), so S-5 / S-30 equal the base. Most dying pairs had left the top-64 before their last bar; not yet checked per pair.
* PIT population: 193 pairs ever a member, 25 ended inside the window, 2 dropped by the SV data rules (TOMO 2023Q3/Q4, STRAX 2024Q1); overlap with today's 64-list 21 (2023-07) rising to 41 (2026-04); turnover 9-20 pairs per quarter.
* Memory: PIT peak container 4887 MB of 7629 (MAX_RSS_MB 5300 needed; 3000 would have stopped it); SV 2564 MB.
