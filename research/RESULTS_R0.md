# R0 - Feasibility of a market-relative model (T1.7r step R0)   (2026-11-19, futures-trainer run, JOB_MODE=rel, stage L)

## Pre-registered criteria
research/DESIGN_T1.7r_MARKET_RELATIVE.md, section "R0 - exact definition", FROZEN 2026-11-19 before any number. Label y = clip((r - m)/atr%, -5, +5), r = C(t+24)/O(t+1) - 1, m(t) = the equal-weight mean of r over the eligible coins of that hour (vol24 >= 10M$, at least 10); one LightGBM regression per walk-forward fold on the live futures features; per hour one cohort = top decile minus bottom decile by prediction, NET of 2 x 0.0008; 24-hour-block standard errors. **STOP rule: R0 passes only if (1) the mean NET decile spread is > 0 with a block t >= 2 AND (2) it is > 0 in at least 4 of 5 half-years; the hourly rank correlation is reported, not gated; otherwise STOP and no trading study.**

## How this file was made
Every line below is copied verbatim from the Railway JSON export (research/logs/r0_rel_railway.json). The INTEGRITY 2 / L / SURVIVORSHIP lines appear twice in the export (printed by the stage and again at the head of the report) and are shown once. Nothing is edited. Not in the log: the run's peak memory; the run took 09:34:49 -> 09:40:33 (about 5.7 minutes); the contents of rel_results.json / rel_hourly.csv beyond what was printed.

## Integrity and walk-forward (verbatim)
```
INTEGRITY 2 (control): taken n 2320 (T1.1d 2320), mean +0.137 (+0.137), maxDD -9.3 % (-9.3 %) -> OK
SURVIVORSHIP (inherited from the T1.1d build, reported): the shards keep a row only if no synthetic bar lies in [t-300, t+48] and 48 further bars exist; 3579 of 6339768 candidate rows (0.1 %) were dropped by those forward filters, so the ranked population and m(t) exclude future-gap / delisting coins
INTEGRITY L (relative label): 6336189 of 6336189 rows carry a label, 4720535 eligible rows (vol24 >= 10M$), horizon 24 h, purge 48 h >= horizon -> OK
  fold 1/8 train 640143 test 617869
  fold 2/8 train 846602 test 566644
  fold 3/8 train 1034363 test 608142
  fold 4/8 train 1237038 test 631330
  fold 5/8 train 1448344 test 520811
  fold 6/8 train 1623401 test 448471
  fold 7/8 train 1771912 test 393506
  fold 8/8 train 1904554 test 408489
```

## Results (verbatim)
```
R0 FEASIBILITY of a market-relative model (frozen 2026-11-19, research/DESIGN_T1.7r_MARKET_RELATIVE.md): label = (r - m)/atr% with r = C(t+24)/O(t+1) - 1, m = equal-weight mean of the eligible coins; one cohort per hour = top decile minus bottom decile by prediction, net of 2 x 0.0008
folds 8, test span 17472 h; the label of every row uses bars t+1..t+24 and the same hour's eligible rows only
hours evaluated 17472, mean eligible coins per hour 171.1
GROSS decile spread: mean +13.1 bp per hourly cohort (mean of the 24 h blocks +13.1 bp, block SE +13.3 bp, t +0.984, 728 blocks, positive blocks 57 %); by half-year: 2024H2 +31.0 bp | 2025H1 +4.9 bp | 2025H2 +2.3 bp | 2026H1 -18.7 bp | 2026H2 +75.9 bp
NET decile spread (the gate): mean -2.9 bp per hourly cohort (mean of the 24 h blocks -2.9 bp, block SE +13.3 bp, t -0.215, 728 blocks, positive blocks 54 %); by half-year: 2024H2 +15.0 bp | 2025H1 -11.1 bp | 2025H2 -13.7 bp | 2026H1 -34.7 bp | 2026H2 +59.9 bp
hours per half-year: 2024H2 1158 | 2025H1 4344 | 2025H2 4416 | 2026H1 4344 | 2026H2 3210; sensitivity (report only): t of the NET decile spread with 48 h blocks -0.174 (the cohorts overlap 24 h)
NET decile spread in ATR units of the legs: mean -0.033 (t -0.613)
HOURLY rank IC prediction vs the relative label y: mean +0.059 (day-block t +13.850, positive days 71 %); by half-year: 2024H2 +0.052 | 2025H1 +0.034 | 2025H2 +0.074 | 2026H1 +0.049 | 2026H2 +0.090
HOURLY rank IC prediction vs the plain excess return r - m: mean +0.075 (day-block t +21.145, positive days 79 %); by half-year: 2024H2 +0.048 | 2025H1 +0.042 | 2025H2 +0.097 | 2026H1 +0.072 | 2026H2 +0.106
NET spread top-1 minus bottom-1 (reported, not gated): mean +69.8 bp (t +1.642); by half-year: 2024H2 -0.4 bp | 2025H1 +5.4 bp | 2025H2 +24.9 bp | 2026H1 +199.0 bp | 2026H2 +69.4 bp
NET spread top-2 minus bottom-2 (reported, not gated): mean +43.3 bp (t +1.358); by half-year: 2024H2 +8.3 bp | 2025H1 -14.5 bp | 2025H2 +7.6 bp | 2026H1 +130.3 bp | 2026H2 +65.6 bp
STOP RULE: mean NET decile spread > 0 with t >= 2: NO; NET > 0 in 2 of 5 half-years (need 4): NO
R0 STOP (NEEDS DECISION): mean net decile spread not > 0 with a day-block t >= 2, net decile spread > 0 in only 2 of 5 half-years (need 4)
CAVEATS: cohorts overlap (one per hour, 24 h holds): the day-block standard error is used; the spread is a price spread of equal-weight baskets (no stop, no exit plan, no portfolio cap); costs = 0.0008 per leg round trip, no spread / slippage model beyond it; a backtest.
```

## Reading (against the frozen criteria)
- Integrity: the T1.1d control reproduces (n 2320, +0.137, maxDD -9.3 %), all 6 336 189 rows carry a label (4 720 535 eligible), the 48 h purge is >= the 24 h horizon: OK. 17 472 hours were evaluated with 171 eligible coins per hour on average.
- **NET decile spread: -2.9 bp per hourly cohort, block t -0.215; > 0 in only 2 of 5 half-years (2024H2 +15.0, 2026H2 +59.9 bp; 2025H1 -11.1, 2025H2 -13.7, 2026H1 -34.7 bp).** Both frozen criteria fail. The GROSS spread is +13.1 bp (t +0.98), about the size of the 16 bp round-trip cost of the two legs, so almost nothing is left after costs. The 48-hour-block t (-0.174) agrees.
- The hourly rank correlation is real but small: +0.059 with the relative label (day-block t +13.9, positive days 71 %) and +0.075 with the plain excess return (t +21.1, 79 %), positive in every half-year. The model ranks coins better than chance, but the decile baskets do not pay for their costs.
- Survivorship check (inherited from the build): 0.1 % of the candidate rows were dropped by the forward filters, so it does not explain the result.

## Verdict
**R0 STOP, as frozen: the net-of-cost decile spread is not clearly positive. Decision (Ahmed, 2026-11-19): accept the STOP; T1.7r is parked; no trading study is written or run.**

## NOT tested, descriptive only (not part of the verdict, no decision rests on it)
- The top-1 minus bottom-1 and top-2 minus bottom-2 NET spreads: **+69.8 bp (t +1.64)** and **+43.3 bp (t +1.36)** per cohort. Not significant, not gated, and driven mostly by 2026H1 (top-1: +199.0 bp; top-2: +130.3 bp) and 2026H2 (+69.4 / +65.6 bp), while 2024H2 is -0.4 / +8.3 bp and 2025H1 +5.4 / -14.5 bp. These few extreme coins could be a real tail effect or one regime; with t 1.4-1.6 and one dominant half-year it cannot be told apart from noise here.
- **A possible forward test** (parked): the top-K / bottom-K idea would need its own pre-registration and could only be tested on data AFTER 2026-11-19 (the data used here is spent), i.e. not before about February 2027, with a fixed K, cost model (including spread / slippage for the extreme, thin coins) and the same stop rule.

## Caveats
As printed in the log: overlapping cohorts (24 h holds) with block standard errors, a price spread of equal-weight baskets (no stop, exit plan or portfolio cap), costs of 0.0008 per leg and no spread / slippage model beyond it; a backtest. The K = 1 / 2 numbers in particular would be the first to shrink under realistic fills.
