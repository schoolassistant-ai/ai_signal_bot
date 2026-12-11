# Cross-sectional coin selection (I-017): results of the 2026-12-11 run

Prereg PREREG_DRAFT_COINSEL.md (frozen 2026-12-11). Trainer run on 027d332, report only. The report is copied from the trainer log (interleaved universe-build lines removed).

## Reading
- Test 0: MIXED, no claim (plain D +0.028 R, t 1.18: INCONCLUSIVE; ATR-matched D +0.019: NEUTRAL). No sign that S0's coin is worse than a random one of the same hour.
- Stage A: no signal x side passed. X2 long and X4 long meet the IC criteria and Holm but their top 5 earns no more R than the pool.
- X1: the shuffled-target check FAILED on the short side (IC -0.046, tolerance 0.030). X1's verdicts are STOP. X1 also fails criterion 4 (top 5 minus pool) on both sides on its own numbers.
- DECIDED (Ahmed, 2026-12-11): the stop rule applies. Coin selection for holding periods of 1 to 48 h is CLOSED. X1: leak check failed (tolerance likely too tight), did not pass anyway.
- Likely cause of the failed check (NOT verified): the tolerance's SE counts only hour-to-hour noise, not the randomness of one shuffled-target model, whose predictions can by
  chance follow lasting coin traits that move R on both sides (they correlate positively with long AND short R). A flaw in the check as written in the prereg.

## Report
```
FUNDING / PREMIUM DATA: funding for 186, premium for 186 of 188 contracts; new 102, cached 12204, not published 5199; 0 missing month(s) inside a coin's history (kept missing)
COIN SELECTION (report only; PREREG_DRAFT_COINSEL, frozen 2026-12-11): PIT + exclusion, control F0x, 8 windows x seeds 7, 11, 13; window 0 / seed 7 decides; stress 0.03 R; funding charged to neither side
  == TEST 0: S0's coin against random pool coins of the same hour and side (not already held) ==
  trades 2288; candidates per draw: median 48, min 13, max 63 (100 or fewer = all of them: no randomness)
  plain draw, base: D = +0.0275 R (t day +1.18, 7-day +1.18) | by half-year 2024H2 +0.0013 (t +0.01) 2025H1 -0.0202 (t -0.52) 2025H2 -0.0375 (t -0.69) 2026H1 +0.1287 (t +2.88) 2026H2 +0.0138 (t +0.27) | long +0.0090 (t +0.25) short +0.0428 (t +1.43)
  plain draw, stress: D = +0.0278 R (t day +1.18, 7-day +1.19) | by half-year 2024H2 +0.0019 (t +0.02) 2025H1 -0.0203 (t -0.52) 2025H2 -0.0372 (t -0.68) 2026H1 +0.1298 (t +2.87) 2026H2 +0.0139 (t +0.27) | long +0.0095 (t +0.26) short +0.0431 (t +1.42)
  ATR-matched, base: D = +0.0186 R (t day +0.81, 7-day +0.79) | by half-year 2024H2 -0.0050 (t -0.05) 2025H1 -0.0200 (t -0.53) 2025H2 -0.0458 (t -0.88) 2026H1 +0.1117 (t +2.60) 2026H2 +0.0049 (t +0.09) | long +0.0110 (t +0.31) short +0.0249 (t +0.84)
  ATR-matched, stress: D = +0.0190 R (t day +0.82, 7-day +0.80) | by half-year 2024H2 -0.0043 (t -0.04) 2025H1 -0.0200 (t -0.53) 2025H2 -0.0455 (t -0.86) 2026H1 +0.1126 (t +2.60) 2026H2 +0.0052 (t +0.10) | long +0.0115 (t +0.32) short +0.0253 (t +0.84)
  all 24 runs, D plain: +0.027 +0.040 +0.048 +0.041 +0.036 +0.032 +0.059 +0.035 +0.061 +0.018 +0.042 +0.047 +0.007 +0.033 +0.049 +0.062 +0.031 +0.031 +0.027 +0.012 +0.056 +0.056 +0.026 +0.065
  all 24 runs, D ATR-matched: +0.019 +0.035 +0.046 +0.038 +0.020 +0.030 +0.047 +0.020 +0.049 +0.011 +0.035 +0.037 -0.003 +0.020 +0.042 +0.045 +0.021 +0.023 +0.014 +0.011 +0.049 +0.045 +0.016 +0.055
TEST 0 VERDICT: MIXED (no claim) (plain: INCONCLUSIVE; ATR-matched: S0's coin choice is NEUTRAL)
  == STAGE A: within-hour rank of the pool coins, S0-active hours of each side (window 0 / seed 7), pool >= 10 (BTCUSDT has no residual against itself: no X2 / X3 / X4 value for it) ==
  X1 shuffled-target check, long: IC +0.0235 (SE 0.0159), tolerance 0.0476 -> OK
  X1 shuffled-target check, short: IC -0.0461 (SE 0.0098), tolerance 0.0295 -> FAILED (a leak?)
  X1 long (R0 relative model): IC -0.0791 (t 7-day -4.25, day -6.26, 3234 hours, pool median 53) | by half-year 2024H2 -0.0181 2025H1 -0.0183 2025H2 -0.0815 2026H1 -0.0721 2026H2 -0.1264 | top 5 - pool -0.0165 R (stress -0.0164) | p 1.0000, Holm 1.0000
    criteria: mean IC >= 0.02: NO | t (7-day blocks) >= 2.5: NO | IC positive in >= 4 of 5 half-years: NO | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: NO
    report: IC vs forward return 6h +0.0286 12h +0.0286 24h +0.0160 48h -0.0043 | top-bottom quintile 24 h net -31.4 bp | side-relative R by decile (low -> high) -0.001 -0.014 +0.000 +0.003 +0.007 +0.015 -0.002 +0.014 -0.004 -0.018
    all 24 runs, mean IC: min -0.0917, median -0.0827, max -0.0686
X1 long VERDICT: STOP (shuffled-target check failed: NEEDS DECISION)
  X2 long (residual momentum (composite of 8)): IC +0.0570 (t 7-day +3.98, day +4.91, 3234 hours, pool median 53) | by half-year 2024H2 +0.0202 2025H1 +0.0356 2025H2 +0.0377 2026H1 +0.0877 2026H2 +0.0504 | top 5 - pool -0.0069 R (stress -0.0070) | p 0.0000, Holm 0.0003
    criteria: mean IC >= 0.02: yes | t (7-day blocks) >= 2.5: yes | IC positive in >= 4 of 5 half-years: yes | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: yes
    report: IC vs forward return 6h -0.0428 12h -0.0423 24h -0.0366 48h -0.0314 | top-bottom quintile 24 h net -7.6 bp | side-relative R by decile (low -> high) -0.000 -0.025 -0.010 -0.005 +0.013 +0.017 +0.021 +0.003 +0.002 -0.013
    all 24 runs, mean IC: min +0.0542, median +0.0599, max +0.0643
X2 long VERDICT: NO PASS
  X3 long (residual reversal (composite of 4)): IC -0.0108 (t 7-day -1.25, day -1.37, 3234 hours, pool median 53) | by half-year 2024H2 +0.0427 2025H1 -0.0066 2025H2 +0.0020 2026H1 -0.0272 2026H2 -0.0066 | top 5 - pool -0.0127 R (stress -0.0125) | p 0.8952, Holm 1.0000
    criteria: mean IC >= 0.02: NO | t (7-day blocks) >= 2.5: NO | IC positive in >= 4 of 5 half-years: NO | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: NO
    report: IC vs forward return 6h +0.0413 12h +0.0393 24h +0.0312 48h +0.0260 | top-bottom quintile 24 h net -15.9 bp | side-relative R by decile (low -> high) -0.027 -0.009 +0.000 +0.011 +0.026 -0.002 -0.001 +0.008 +0.005 -0.007
    all 24 runs, mean IC: min -0.0184, median -0.0135, max -0.0096
X3 long VERDICT: NO PASS
  X4 long (volume shock x residual return): IC +0.0289 (t 7-day +5.59, day +4.77, 3234 hours, pool median 53) | by half-year 2024H2 +0.0128 2025H1 +0.0403 2025H2 +0.0162 2026H1 +0.0303 2026H2 +0.0312 | top 5 - pool -0.0036 R (stress -0.0036) | p 0.0000, Holm 0.0000
    criteria: mean IC >= 0.02: yes | t (7-day blocks) >= 2.5: yes | IC positive in >= 4 of 5 half-years: yes | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: yes
    report: IC vs forward return 6h -0.0042 12h -0.0054 24h -0.0046 48h -0.0063 | top-bottom quintile 24 h net -10.4 bp | side-relative R by decile (low -> high) +0.009 -0.001 -0.007 -0.002 -0.004 +0.001 +0.014 -0.003 -0.005 +0.002
    all 24 runs, mean IC: min +0.0224, median +0.0256, max +0.0293
X4 long VERDICT: NO PASS
  X5 long (funding / premium rank): IC -0.0139 (t 7-day -1.20, day -1.49, 3234 hours, pool median 53) | by half-year 2024H2 +0.0677 2025H1 -0.0139 2025H2 -0.0127 2026H1 -0.0023 2026H2 -0.0332 | top 5 - pool +0.0361 R (stress +0.0369) | p 0.8848, Holm 1.0000
    criteria: mean IC >= 0.02: NO | t (7-day blocks) >= 2.5: NO | IC positive in >= 4 of 5 half-years: NO | top 5 minus pool >= +0.03 R (base and stress): yes | Holm over the 10 tests: NO
    report: IC vs forward return 6h +0.0016 12h +0.0055 24h +0.0131 48h +0.0332 | top-bottom quintile 24 h net +0.1 bp | side-relative R by decile (low -> high) -0.025 -0.015 -0.022 +0.006 -0.001 -0.013 +0.000 +0.009 +0.037 +0.025
    all 24 runs, mean IC: min -0.0226, median -0.0161, max -0.0129
X5 long VERDICT: NO PASS
  X1 short (R0 relative model): IC +0.2065 (t 7-day +10.53, day +13.89, 3712 hours, pool median 45) | by half-year 2024H2 +0.0050 2025H1 +0.1020 2025H2 +0.2806 2026H1 +0.2355 2026H2 +0.2327 | top 5 - pool +0.0187 R (stress +0.0189) | p 0.0000, Holm 0.0000
    criteria: mean IC >= 0.02: yes | t (7-day blocks) >= 2.5: yes | IC positive in >= 4 of 5 half-years: yes | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: yes
    report: IC vs forward return 6h +0.0542 12h +0.0635 24h +0.0729 48h +0.0847 | top-bottom quintile 24 h net +10.3 bp | side-relative R by decile (low -> high) -0.100 +0.019 -0.003 -0.004 +0.018 +0.011 +0.023 +0.019 -0.003 +0.019
    all 24 runs, mean IC: min +0.1928, median +0.2045, max +0.2173
X1 short VERDICT: STOP (shuffled-target check failed: NEEDS DECISION)
  X2 short (residual momentum (composite of 8)): IC -0.0190 (t 7-day -1.57, day -2.11, 3712 hours, pool median 45) | by half-year 2024H2 -0.0456 2025H1 -0.0351 2025H2 -0.0043 2026H1 +0.0093 2026H2 -0.0453 | top 5 - pool +0.0216 R (stress +0.0218) | p 0.9418, Holm 1.0000
    criteria: mean IC >= 0.02: NO | t (7-day blocks) >= 2.5: NO | IC positive in >= 4 of 5 half-years: NO | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: NO
    report: IC vs forward return 6h -0.0383 12h -0.0392 24h -0.0333 48h -0.0282 | top-bottom quintile 24 h net -15.6 bp | side-relative R by decile (low -> high) +0.026 -0.006 -0.016 -0.020 -0.014 +0.001 +0.012 +0.009 +0.023 +0.015
    all 24 runs, mean IC: min -0.0211, median -0.0190, max -0.0162
X2 short VERDICT: NO PASS
  X3 short (residual reversal (composite of 4)): IC +0.0028 (t 7-day +0.38, day +0.44, 3712 hours, pool median 45) | by half-year 2024H2 +0.0120 2025H1 +0.0233 2025H2 -0.0228 2026H1 -0.0024 2026H2 +0.0085 | top 5 - pool -0.0084 R (stress -0.0085) | p 0.3515, Holm 1.0000
    criteria: mean IC >= 0.02: NO | t (7-day blocks) >= 2.5: NO | IC positive in >= 4 of 5 half-years: NO | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: NO
    report: IC vs forward return 6h +0.0310 12h +0.0275 24h +0.0211 48h +0.0186 | top-bottom quintile 24 h net -16.9 bp | side-relative R by decile (low -> high) -0.010 -0.003 +0.020 +0.000 +0.009 +0.005 +0.006 -0.001 +0.006 -0.002
    all 24 runs, mean IC: min -0.0001, median +0.0024, max +0.0047
X3 short VERDICT: NO PASS
  X4 short (volume shock x residual return): IC -0.0211 (t 7-day -3.48, day -3.76, 3712 hours, pool median 45) | by half-year 2024H2 -0.0376 2025H1 -0.0068 2025H2 -0.0231 2026H1 -0.0199 2026H2 -0.0300 | top 5 - pool +0.0173 R (stress +0.0178) | p 0.9998, Holm 1.0000
    criteria: mean IC >= 0.02: NO | t (7-day blocks) >= 2.5: NO | IC positive in >= 4 of 5 half-years: NO | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: NO
    report: IC vs forward return 6h +0.0040 12h +0.0008 24h -0.0013 48h -0.0042 | top-bottom quintile 24 h net -14.4 bp | side-relative R by decile (low -> high) -0.019 +0.006 +0.001 +0.012 +0.003 -0.001 -0.010 +0.004 +0.011 +0.023
    all 24 runs, mean IC: min -0.0221, median -0.0199, max -0.0152
X4 short VERDICT: NO PASS
  X5 short (funding / premium rank): IC +0.0021 (t 7-day +0.18, day +0.24, 3711 hours, pool median 45) | by half-year 2024H2 +0.0248 2025H1 +0.0351 2025H2 -0.0258 2026H1 -0.0369 2026H2 +0.0368 | top 5 - pool -0.0573 R (stress -0.0579) | p 0.4266, Holm 1.0000
    criteria: mean IC >= 0.02: NO | t (7-day blocks) >= 2.5: NO | IC positive in >= 4 of 5 half-years: NO | top 5 minus pool >= +0.03 R (base and stress): NO | Holm over the 10 tests: NO
    report: IC vs forward return 6h +0.0008 12h -0.0009 24h -0.0065 48h +0.0021 | top-bottom quintile 24 h net -6.3 bp | side-relative R by decile (low -> high) -0.001 -0.011 +0.016 -0.016 +0.012 +0.004 +0.027 +0.024 -0.006 -0.050
    all 24 runs, mean IC: min +0.0021, median +0.0083, max +0.0146
X5 short VERDICT: NO PASS
  report, single X2 variants, long: btc_12h +0.0250 (t +2.47), btc_168h +0.0739 (t +3.91), btc_24h +0.0571 (t +4.27), btc_6h +0.0039 (t +0.52), pool_12h +0.0366 (t +3.25), pool_168h +0.0777 (t +3.43), pool_24h +0.0716 (t +4.80), pool_6h +0.0098 (t +1.08)
  report, single X2 variants, short: btc_12h -0.0055 (t -0.64), btc_168h -0.0462 (t -2.86), btc_24h -0.0174 (t -1.52), btc_6h -0.0045 (t -0.67), pool_12h -0.0061 (t -0.70), pool_168h -0.0357 (t -2.26), pool_24h -0.0160 (t -1.42), pool_6h -0.0061 (t -0.86)
  report, single X3 variants, long: 1h +0.0095 (t +2.71), 24h -0.0571 (t -4.27), 3h +0.0065 (t +1.23), 6h -0.0039 (t -0.52)
  report, single X3 variants, short: 1h -0.0049 (t -1.57), 24h +0.0174 (t +1.52), 3h +0.0016 (t +0.32), 6h +0.0045 (t +0.67)
STAGE A: nothing passed, but the X1 check failed: the stop rule waits for a decision
```
