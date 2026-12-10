# Autopsy: live short trades closed 2026-12-03 .. 2026-12-09 (descriptive only)

**Not a test.** 21 trades, no hypothesis was fixed beforehand, many measures looked at, and trades cluster by day. Counted as a look (ledger I-015).

**Data:** the bot's journal export of 2026-12-09 14:22 UTC+4 (bot trades; closes after that are missing, open shorts are not included). Entry time = close time minus duration. Market data from public Binance: last funding settled before entry (futures), open interest 1 h series (at or before entry vs 24 h earlier), spot 1 h candles closed before entry.

## Winners vs losers
| Measure at entry | Winners (9): median [min, max] | Losers (12): median [min, max] |
|---|---|---|
| funding rate at entry, % | 0.004 [-0.007, 0.010] | -0.001 [-0.021, 0.006] |
| open interest change 24 h, % | 1.523 [-7.033, 5.003] | 0.962 [-5.148, 11.592] |
| BTC 1 h return, % | -0.291 [-5.122, 0.632] | -0.315 [-5.122, 0.669] |
| BTC 4 h return, % | -1.477 [-6.680, -0.216] | -0.122 [-6.680, 2.847] |
| BTC 24 h return, % | -7.159 [-12.711, 3.729] | -0.793 [-12.711, 7.901] |
| coin 24 h return, % | -1.398 [-9.400, 11.015] | -0.734 [-9.930, 11.826] |
| entry vs 24 h high, % | -5.787 [-12.181, -1.729] | -3.804 [-10.541, -0.247] |
| entry vs 24 h low, % | 2.503 [0.637, 11.763] | 2.694 [0.997, 12.228] |
| position in 24 h range (0 = low, 1 = high) | 0.518 [0.054, 0.850] | 0.326 [0.083, 0.952] |
| other live shorts open at entry | 2.000 [1.000, 4.000] | 2.000 [0.000, 4.000] |
| other live shorts entered in the same hour | 0.000 [0.000, 2.000] | 1.000 [0.000, 2.000] |
| hours held | 30.400 [1.700, 36.800] | 4.200 [1.200, 42.200] |

## What stands out
* **Funding:** negative at entry (shorts paying longs, a crowded short) in 8 of 12 losers and 2 of 9 winners.
* **Day and regime:** winners were entered 12-01 .. 12-04 (several during the BTC fall of 12-03/04); the losers of 12-07 .. 12-09 came when BTC was flat to rising over 4 h. This confounds every comparison above.
* **No clear separation** in open interest change, distance from the 24 h high / low, or number of open shorts.
* Losers stop out fast (median 4 h) while winners ran about 30 h (expected from a stop at 1R and targets at 2R / 3R, not a finding).

## Per trade
| id | symbol | entry_utc | r | hold_h | funding_pct | oi_24h_pct | btc_1h | btc_4h | btc_24h | coin_24h | below_24h_high | above_24h_low | range_pos | open_shorts | same_hour_shorts |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ZECUSDT-2026120116 | ZECUSDT | 12-01 17:05 | 2.51 | 36.8 | 0.0015 | -7.0326 | -0.5221 | -0.8065 | 3.0032 | 9.1145 | -2.2797 | 11.7632 | 0.8186 | 1 | 0 |
| PUMPUSDT-2026120120 | PUMPUSDT | 12-01 21:04 | 2.49 | 33.2 | 0.005 | -3.0838 | -0.2817 | -0.3738 | 3.7288 | 11.0154 | -1.7287 | 11.0861 | 0.8501 | 2 | 0 |
| HYPEUSDT-2026120122 | HYPEUSDT | 12-01 23:05 | 2.48 | 30.4 | 0.005 | -1.0515 | -0.8702 | -1.4772 | 0.9117 | 1.7871 | -5.9022 | 2.3005 | 0.2639 | 4 | 0 |
| AAVEUSDT-2026120123 | AAVEUSDT | 12-02 00:04 | 2.2 | 33.4 | 0.0037 | -1.3296 | -0.2914 | -1.5901 | 0.1402 | 1.4104 | -2.1472 | 2.5026 | 0.5267 | 4 | 0 |
| MMTUSDT-2026120220 | MMTUSDT | 12-02 21:05 | -1.07 | 42.2 | -0.0172 | 11.592 | -0.2443 | -0.1654 | -1.3756 | -1.6835 | -9.9537 | 5.6109 | 0.3246 | 4 | 0 |
| QNTUSDT-2026120309 | QNTUSDT | 12-03 10:04 | -0.97 | 3.7 | 0.0027 | 4.8152 | -5.1216 | -6.6804 | -11.1713 | -9.9302 | -10.5413 | 2.7599 | 0.1856 | 1 | 2 |
| GRAMUSDT-2026120309 | GRAMUSDT | 12-03 10:05 | 2.43 | 31.9 | -0.0005 | 2.6422 | -5.1216 | -6.6804 | -11.1713 | -9.1282 | -12.1807 | 1.9384 | 0.1206 | 2 | 2 |
| AVAXUSDT-2026120309 | AVAXUSDT | 12-03 10:05 | -0.94 | 4.5 | -0.0213 | 1.5707 | -5.1216 | -6.6804 | -11.1713 | -7.2983 | -7.5855 | 2.6271 | 0.2377 | 3 | 2 |
| QNTUSDT-2026120314 | QNTUSDT | 12-03 15:03 | 1.05 | 26.6 | 0.0027 | 5.0029 | 0.632 | -0.2157 | -11.3954 | -5.5276 | -5.7874 | 7.0559 | 0.5176 | 2 | 0 |
| POLUSDT-2026120318 | POLUSDT | 12-03 19:04 | 2.49 | 27.7 | -0.0072 | 3.9318 | -1.8086 | -1.8163 | -12.7109 | -9.3997 | -9.9483 | 0.6374 | 0.0542 | 3 | 1 |
| XRPUSDT-2026120318 | XRPUSDT | 12-03 19:05 | -1.0 | 2.3 | 0.0062 | 3.5033 | -1.8086 | -1.8163 | -12.7109 | -9.4958 | -10.3529 | 1.0511 | 0.0826 | 4 | 1 |
| LINKUSDT-2026120406 | LINKUSDT | 12-04 07:04 | 2.0 | 15.4 | 0.01 | 2.8946 | -0.0936 | -1.0233 | -9.6763 | -1.3977 | -3.5467 | 4.4161 | 0.5349 | 4 | 0 |
| GRAMUSDT-2026120420 | GRAMUSDT | 12-04 21:05 | 2.44 | 1.7 | 0.005 | 1.5233 | 0.0108 | -3.7617 | -7.1591 | -8.6857 | -10.1351 | 2.3077 | 0.1667 | 2 | 0 |
| GRAMUSDT-2026120700 | GRAMUSDT | 12-07 01:05 | -1.01 | 3.7 | -0.0016 | -5.1478 | -0.489 | -1.2493 | 7.1408 | 1.1583 | -4.2735 | 2.2164 | 0.3269 | 0 | 0 |
| BCHUSDT-2026120704 | BCHUSDT | 12-07 05:04 | -1.07 | 10.6 | -0.0004 | -2.2542 | 0.6686 | 2.8473 | 7.9011 | 11.826 | -1.5281 | 12.2277 | 0.8753 | 0 | 0 |
| BCHUSDT-2026120717 | BCHUSDT | 12-07 18:03 | -1.02 | 14.8 | -0.0106 | -2.5045 | -0.3147 | 1.4964 | 1.8478 | 3.7598 | -3.1778 | 4.7306 | 0.5792 | 1 | 2 |
| AAVEUSDT-2026120717 | AAVEUSDT | 12-07 18:04 | -0.94 | 14.7 | -0.0005 | 6.0193 | -0.3147 | 1.4964 | 1.8478 | 1.3188 | -4.1213 | 1.7102 | 0.2812 | 2 | 2 |
| PUMPUSDT-2026120808 | PUMPUSDT | 12-08 09:04 | -1.02 | 1.5 | -0.0031 | 0.3533 | 0.3967 | 1.0392 | -1.5949 | -2.4512 | -2.5248 | 2.4358 | 0.4786 | 2 | 1 |
| ENAUSDT-2026120808 | ENAUSDT | 12-08 09:04 | -0.92 | 3.9 | 0.0017 | -2.571 | 0.3967 | 1.0392 | -1.5949 | -3.3262 | -3.4866 | 2.779 | 0.4281 | 3 | 1 |
| PUMPUSDT-2026120810 | PUMPUSDT | 12-08 11:04 | -1.05 | 1.2 | -0.0031 | 2.5772 | 0.085 | -0.0788 | -0.09 | 2.3295 | -0.2474 | 5.2197 | 0.9524 | 3 | 0 |
| XRPUSDT-2026120823 | XRPUSDT | 12-09 00:04 | -1.06 | 10.3 | 0.0024 | -3.3698 | -0.4965 | -0.7468 | -0.2108 | 0.2159 | -2.034 | 0.9973 | 0.3223 | 2 | 0 |
