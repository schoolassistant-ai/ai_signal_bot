# Review pack, built 2026-12-10

A crypto futures signal bot (1 h candles, LightGBM, 2 ATR stop, holds up to 48 h). Facts and results only.

| Path | Content |
|---|---|
| definitions/ | strategy, label and exit definition; feature code; signal selection code; training parameters |
| universe/ | live and training universe rules; point-in-time research universe rule |
| champion/ | meta.json (65 features, thresholds); feature_importance.csv (gain share and splits per side) |
| data/signals_all.csv | 212 signals 2026-10-29T11:00:00 .. 2026-12-07T17:00:00 UTC (125 traded live with real money, the rest tracked on paper only); 176 have the logged scores of their cycle |
| data/journal_export.csv | trade journal export of 2026-12-09, 132 rows; date_local is UTC+4 and is the close time |
| data/predictions.csv | every coin scored every hour (pL, pS, thresholds, side, sent, atrp, ret24), to 2026-12-06 23:00 UTC |
| data/futures_hourly.csv, liquidations_hourly.csv, cycles.csv | open interest, funding, long/short ratio; liquidations; coins per cycle |
| ledger/ | everything tested, with its verdict or result |
| report/ | the full report of the latest trainer run |
| autopsy/ | per-trade and winners-vs-losers tables for recent live shorts |

## Limits of the data
* The 65-feature vector at entry is NOT logged; only scores, thresholds, ATR % and 24 h return. Features can be recomputed from public klines with definitions/features_and_label_code.py.txt.
* Shadow (challenger) books are on the server and are not in this pack. "Paper" means signals the bot tracked but did not trade.
* No money amounts, balances, order ids or message texts are included.
