# G-PANEL and windowed parity (L2): results

**Run:** report only, Railway futures-trainer, code 4f41149b (train 20261209i, contains rm/B-gpanel 737f9f7), 2026-12-09 18:22 UTC to about 20:00 UTC (estimated from stage times), peak RSS 4310 MB, 0 OOM. PIT + exclusion, END_MS 1796169600000.

## G-PANEL verdict: IMPROVEMENT NO EVIDENCE - CLOSED (Ahmed accepted 2026-12-10)
Prereg research/PREREG_DRAFT_S0_BTC_PANEL.md (FROZEN v2, 737f9f7). Paired difference arm - control in mean R: base -0.1159 (t -1.78), stress -0.1172 (t -1.78); all 24 window x seed differences negative (overlapping windows, not independent). The 12 columns took 53 % (long) / 51 % (short) of the arm's gain. Not "WORSE" by the rule (t > -2). One counted trial.

## L2 windowed parity: small at the live 2500 bars, zero score difference at 4000
Low-priority Lane A item (Q-021): raise WINDOW_BARS 2500 -> 4000 (candle input = HIGH tier, behind a flag that defaults off). Extra fetch time and memory not measured. The cause is the 12 h features (2500 hourly bars = about 208 12 h bars). Rows with less history than W are identical by construction, so the shares are slightly diluted.

## Log (verbatim)
```
WINDOW PARITY (report only; Lane Q L2 / Lane A live parity check 2026-12-09): 600 random training rows of 143 coins, features recomputed on the last W bars ending at the row (W = 1500, 2500, 4000; live = 2500) vs the full-history row; "differs" = relative difference > 0.001; the cross-sectional columns are taken from the training row
W = 1500: 5 of 57 features differ on at least one row:
  h12_dist_ema50 differs on 94.8% of 600 rows, max rel diff 0.522, p99 0.131
  h12_st_age     differs on 24.7% of 600 rows, max rel diff 0.4339, p99 0.294
  h12_adx        differs on 28.3% of 600 rows, max rel diff 0.03788, p99 0.0096
  h12_ret6       differs on 0.2% of 600 rows, max rel diff 0.0033, p99 0.00023
  h12_rsi14      differs on 0.2% of 600 rows, max rel diff 0.001366, p99 0.00048
  champion score |p(window) - p(full)|: long median 0.0000, p95 0.0139, max 0.0374, 18 rows > 0.02; short median 0.0000, p95 0.0129, max 0.0782, 18 rows > 0.02; above-threshold flips: long 1 of 600 rows, short 1 of 600 rows (thr L 0.177, S 0.240)
W = 2500: 2 of 57 features differ on at least one row:
  h12_st_age     differs on 4.3% of 600 rows, max rel diff 2.614, p99 0.106
  h12_dist_ema50 differs on 25.7% of 600 rows, max rel diff 0.0229, p99 0.00392
  champion score |p(window) - p(full)|: long median 0.0000, p95 0.0000, max 0.0359, 6 rows > 0.02; short median 0.0000, p95 0.0000, max 0.0426, 2 rows > 0.02; above-threshold flips: long 0 of 600 rows, short 0 of 600 rows (thr L 0.177, S 0.240)
W = 4000: 1 of 57 features differ on at least one row:
  h12_st_age     differs on 0.5% of 600 rows, max rel diff 0.02131, p99 4.55e-08
  champion score |p(window) - p(full)|: long median 0.0000, p95 0.0000, max 0.0000, 0 rows > 0.02; short median 0.0000, p95 0.0000, max 0.0000, 0 rows > 0.02; above-threshold flips: long 0 of 600 rows, short 0 of 600 rows (thr L 0.177, S 0.240)
WINDOW PARITY: done in 146 s
G-PANEL (report only; PREREG_DRAFT_S0_BTC_PANEL): S0 + 12 market columns (btc_ret1, btc_ret2, btc_ret6, btc_d_ema50d, btc_d_ema200d, eth_ret1, eth_ret2, eth_ret6, eth_ret24, eth_ret168, xs_up1, xs_up4) vs the same recipe refitted WITHOUT them; F0x (PIT + exclusion), 8 windows x seeds 7, 11, 13, stress 0.03 R; full walk-forward span of window 0 / seed 7 for the paired gate
  NaN share of the daily-EMA columns over the training rows (the early rows have no 200 completed days yet): btc_d_ema50d 3.2%, btc_d_ema200d 15.8%
  base: arm mean R -0.0165 (n 1682, lb95 -0.1197) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff -0.1159 (SE 0.0653, t -1.777, lb95 -0.2414, hi95 0.0143)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: NO | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: NO | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 (7-day block bootstrap): NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
  stress: arm mean R -0.0344 (n 1682, lb95 -0.1386) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff -0.1172 (SE 0.0659, t -1.779, lb95 -0.2436, hi95 0.0143)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: NO | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: NO | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 (7-day block bootstrap): NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
  seed 7 per window (arm - control mean R, base): -0.1159 -0.1271 -0.1461 -0.0956 -0.1277 -0.1334 -0.0560 -0.1335
  seed 11 per window (arm - control mean R, base): -0.1957 -0.1206 -0.1408 -0.1036 -0.0828 -0.1257 -0.0565 -0.1177
  seed 13 per window (arm - control mean R, base): -0.0940 -0.1486 -0.1190 -0.0981 -0.1039 -0.1838 -0.1493 -0.1275
  per window seed 7 (stress): -0.1172 -0.1283 -0.1474 -0.0965 -0.1288 -0.1346 -0.0564 -0.1347
  report only: share of the total gain on the 12 G-PANEL columns (all arm fits, summed): long model 0.5332, short model 0.5065
  R-0 shuffled-target refit 1/3: arm(shuffled) - control -0.1472 (SE 0.0575), tolerance 0.1725 -> OK
  R-0 shuffled-target refit 2/3: arm(shuffled) - control -0.1983 (SE 0.0555), tolerance 0.1665 -> OK
  R-0 shuffled-target refit 3/3: arm(shuffled) - control -0.1849 (SE 0.0579), tolerance 0.1737 -> OK
G-PANEL VERDICT: IMPROVEMENT NO EVIDENCE
```
