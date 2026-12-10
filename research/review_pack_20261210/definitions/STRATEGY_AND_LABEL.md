# Strategy and label (as read from the code)

## Live strategy
* Timeframe: 1 h Binance SPOT candles; the model scores every coin of the universe after each candle closes, using the last 2500 candles (config WINDOW_BARS; MIN_BARS 1000).
* Two LightGBM regressions (long and short) predict the net R of a trade (see label). meta.json: trained_at 2026-10-30 17:00:00, thresholds thr_L 0.1768, thr_S 0.2402 (the 95% quantile of training predictions).
* Candidate: score above the side's threshold. edge = score - threshold; the side with the larger edge wins. Candidates are sent in order of edge; at most 5 open / pending; never a second one on a symbol that already has an open signal.
* Entry: market order after the candle close. Stop = 2 x ATR(14, 1 h) = 1R. Levels TP1/TP2/TP3 = 1R/2R/3R (2/4/6 ATR). Default plan CURRENT: 50 % at TP2 (2R), 50 % at TP3 (3R). The stop does not move. Anything still open is closed after 48 h.
* Execution: Binance USDT-M futures. Position size from a fixed risk fraction of balance at the stop; the research rule "c2" (half size when same-side positions are already open) appears as risk_scale in the data.

## Training label
* features.labels(): entry at the NEXT candle's open; stop 2 ATR; ONE target at 4 ATR (2R) for the whole position; max 48 candles (then close); stop checked before target inside a candle; gap fills at the open; cost 0.0008 x (entry + exit); result in R.
* The live default plan splits the exit between 2R and 3R.

## Research walk-forward
* Quarterly folds, purge >= 48 h, thresholds from training data only ('train_q95'), universe point-in-time (see universe/), vol24 >= 5 M USD tier, portfolio cap 5.

## In signals_all.csv
* virtual_R: the bot's own paper tracking of the signal on spot prices (CURRENT plan), available for signals whether or not they were traded.
* live_R: realised R of the real futures trade (traded_live = yes).
