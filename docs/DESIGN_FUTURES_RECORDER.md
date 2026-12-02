# DESIGN NOTE (no code): futures data recorder (record-only)
Phase 0, 2026-12-01. Purpose: start collecting the derivatives data the klines do not carry, so a later research phase has history it cannot rebuild afterwards. It changes nothing in trading. It is NOT a feature input of any model until a separate pre-registered research step says so.

## 1. What to record, how, and how much
| Series | Source (public, no key) | Cadence | Notes |
|---|---|---|---|
| Funding rate (current, predicted, history) | REST `/fapi/v1/premiumIndex` (markPrice, lastFundingRate, nextFundingTime), WS `!markPrice@arr@1s` | every 1 min snapshot of all symbols from WS; 8 h settled rates from `/fapi/v1/fundingRate` | one REST call returns all symbols |
| Open interest | `/fapi/v1/openInterest` (per symbol, weight 1); history `/futures/data/openInterestHist` (5m..1d, ~30 days only) | every 5 min for the traded universe (about 160 liquid coins) | OI history is only kept ~30 days by Binance: recording it ourselves is the whole point |
| Liquidations | WS `!forceOrder@arr` (all symbols, pushed) | event stream, store every event | REST forceOrders needs a key and is account-only; only the WS stream is public. The stream is a snapshot-throttled (one event per second per symbol), so it under-counts: record that as a known limitation |
| Long/short ratio | `/futures/data/globalLongShortAccountRatio`, `topLongShortAccountRatio`, `topLongShortPositionRatio` (5m..1d, ~30 days) | every 5 min, traded universe | Binance rate limit for these is 1000/5 min per IP |
| Basis | `/futures/data/basis` (perpetual vs index) + mark vs index from premiumIndex | every 5 min | spot-futures basis can also be derived from the spot kline the bot already has |
| Taker buy/sell volume | `/futures/data/takerlongshortRatio` | every 5 min | optional |
Universe: the same liquid-futures list the futfeed already maintains (`SHADOW_MIN_VOL` universe), so every record can be joined to the model's frames by (symbol, hour). Rows store `ts_exchange`, `ts_received`, symbol, fields, and the endpoint's own timestamp so look-ahead is checkable later (record the time WE could first have known it).

Volume estimate: 160 symbols x (1 funding + 1 OI + 3 ratios + basis) every 5 min ~ 160 x 6 x 288 = ~280k rows/day (~15 MB/day compressed parquet); liquidation events are bursty, ~50-200k/day. About 6 GB/year compressed - fits a small volume or object storage.

## 2. Where it runs and safety
A new standalone process (`recorder.py`, own Railway service, or the futures-trainer service when idle). It imports no bot/execution/trades/telegram module, uses public endpoints only (no API key at all), keeps its own weight budget (reuse futfeed's weight tracker: pause at 50 % of the limit, REST gap 0.5 s, honour Retry-After / 418 bans), writes append-only partitioned files `data/futrec/<series>/<YYYY-MM-DD>.parquet` (write to a temp name, fsync, rename), and ships finished days to the bucket. A crash or a ban never reaches the bot: it is a different process on a different IP pool from the trading service. Its heartbeat is a third healthchecks.io check; it alerts only on "no data for 30 min" and on "disk > budget" (FUTREC_MAX_DISK_MB).
Record-only guarantees (each gets a test): no import of trading modules; no endpoint that needs a key; no write outside its data dir; deleting its data dir changes nothing in the bot.

## 3. Quality checks (so the data is trustworthy later)
Daily self-report: rows per series per symbol vs expected, gaps (> 2 missed polls), duplicate timestamps, values out of sane range (funding within +/-2 %, ratios > 0), clock skew. Gaps are recorded as explicit gap rows, never interpolated. A weekly spot check of 20 random rows against Binance's own history endpoints while they still cover the period.

## 4. Build order
1. Funding + OI + premium/mark (one WS + one REST poll) - cheapest, most useful.
2. Long/short ratios + basis + taker volume.
3. Liquidation stream (needs the WS reconnect/backoff already in futfeed).
4. Backfill what Binance still offers (30 days of OI/ratios, full funding history) on first start.
LOW tier (new separate file + service, default off, zero touch of the bot).

## 5. Open questions for Ahmed
- Universe: the ~160 liquid coins, or all ~500 perps (3x the calls)?
- Storage: the existing Railway Bucket (cost?) or a separate volume?
- Is a 30-day-only start acceptable for the ratio/OI history we cannot backfill beyond that?
