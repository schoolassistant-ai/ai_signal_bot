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

## How early S7 (futures-data strategies) research could start (estimate, to be confirmed by L0 part two)
* `metrics` daily files give OI, long/short account and position ratios and the taker ratio from 2020-09 (BTC) / 2021-12 (SOL), current to the day: for a coin listed 2021 or earlier that is more than the 3-year walk-forward window; funding (monthly), premium / mark / index klines likewise. So S7a (features added to the S0 model) is NOT data-limited for older coins and the "shadow-only" rule of section 10 can be replaced by a walk-forward screen + shadow, IF L0 part two shows per-coin metrics files covering >= 24 months before each fold for most tier-eligible coin-hours (proposal for the evidence bar, Ahmed decides; the 12-month figure was the cautious default).
* Earliest start: after Gate 0 (PIT universe) and Step 1; the S7 PREREG can be drafted in parallel. Work needed first: a paced downloader for the metrics daily zips (64 coins x ~1100 days ~ 70k small files, a few GB at most, to be measured on 3 coins first), an as-of join to the 1 h bar close (a 5-minute row counts only if its time <= the bar close; no lookahead), and a train/serve parity check: live reads of OI / ratios come from REST (history 30 days) or the recorder, so the archive value and the live value must be the same quantity (verify on a sample of days).
* Live-only items stay: liquidations (no archive), spread / depth at order time (bookTicker archive ended 2024-04).

## L0 part two - first result (2026-12-02): `metrics` coverage of the 64-coin list (per COIN, not yet per coin-hour)
* 61 of 64 coins have daily `metrics` files; PEPEUSDT, SHIBUSDT, BONKUSDT show none because the perpetuals are named 1000PEPEUSDT / 1000SHIBUSDT / 1000BONKUSDT (name mapping to add; to be confirmed).
* Months of history up to 2026-12-01: >= 24 months for 43 of 64 coins, >= 36 months for 34; the youngest are FFUSDT and ASTERUSDT (14 months), WLFIUSDT / XPLUSDT (15). Only AIUSDT (997 of 1059 days) and RAYUSDT (388 of 1827) have more than 5 missing days.
* Against the S7 bar ("24 months before each fold"): only 23 coins already had 24 months before the first fold's test start (2024-09-03), so the EARLY folds are the weak point; the real test is the share of tier-eligible COIN-HOURS (large old coins dominate), still to be computed.
* The spot volume-tier scan of the 677 pairs alive in the window (eligible hours by half-year, dead vs alive-outside-the-64) was killed at 650 / 677 pairs by the harness's low-memory guard before it wrote its result (the results were held in memory until the end); NOT restarted, to be re-run when memory allows, with per-pair results written incrementally.
