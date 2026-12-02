# L0 listing probe (2026-12-02, Lane B, read-only, public S3 listing of data.binance.vision, no downloads)
Script: research/tools/l0_listing_probe.py. Raw: research/logs/l0_*_20261202.json. First half of L0 only (symbols + dataset coverage); per-coin checks for the 64-coin list and delisting dates are the next step.

## Datasets (USD-M perpetuals)
* monthly: aggTrades, bookTicker, fundingRate, indexPriceKlines, klines, markPriceKlines, premiumIndexKlines, trades. daily: the same without fundingRate, plus **bookDepth, metrics**.
* NOT in the archive: liquidationSnapshot (no files for BTC/SOL) -> liquidations must be recorded live (already are). bookTicker exists only 2023-05..2024-04 (useless for a standing spread history).
* fundingRate monthly to 2026-11 (BTC from 2020-01, SOL from 2020-09). Klines / mark / index / premium: monthly to 2026-10 + daily to 2026-11-30.
* **metrics (daily only)**: BTCUSDT 2020-09-01..2026-12-01, SOLUSDT 2021-12-01..2026-12-01 - current to the day, so the archive can supply OI and long/short ratios history; the live recorder is then a cross-check, not the only source (to be verified per coin for the 64-list). bookDepth daily from 2023-01-01 (BTC, SOL).
* Spot archive: aggTrades, klines, trades (monthly).

## Delisted symbols (1 h klines, last monthly file before 2026-10)
* UM perpetuals: 918 USDT symbols listed, **31 ended before 2026-10** (2020: 1, 2021: 2, 2022: 9, 2024: 14, 2025: 1, 2026: 4) - the archive keeps them, as futures_data.py assumed.
* Spot USDT pairs: 774 listed, **253 ended before 2026-10** (2018-2021: 43, 2022: 38, 2023: 24, 2024: 46, 2025: 51, 2026: 51) - the walk-forward window (from 2023-09) contains at least 148 spot pairs that ended inside it (2024: 46, 2025: 51, 2026: 51; plus part of 2023: 24), none of them in today's 64-coin list by construction.
* Caveat: "ended" = last MONTHLY kline file; a symbol still trading but with a stale listing, a rename or a re-list would be mis-marked. Delisting dates and reasons are still to be verified against announcements before the PIT rule is frozen.

## Consequence for the plan
The survivor bias on the SPOT line is large in count (hundreds of dead pairs); the futures line has only 31. Next: intersect with the 64-coin list and the vol24 tier by date (how many dead pairs were tier-eligible and would have been in the PIT universe), then write PREREG_GATE0_PIT.md.
