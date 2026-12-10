# DESIGN NOTE (no code): futures data recorder (record-only, hourly)
Phase 0, 2026-12-01. Purpose: start collecting derivatives and execution-quality data that cannot be rebuilt later, so Lane B's research has history. It changes nothing in trading and feeds no model until a separate pre-registered research step says so.

## 1. What is recorded
**Universe (decided by Ahmed 2026-12-01):** every USDT-M perpetual that passes the live tier filter (24 h quote volume >= 5 M$, `MIN_VOLUME_USD`) AT THAT HOUR, plus BTCUSDT and ETHUSDT always. The membership is evaluated every hour from the recorder's own `/fapi/v1/ticker/24hr` read (one call, weight 40 for all symbols), so a coin enters and leaves the recorded set as its volume does; a symbol that leaves is simply not recorded for the hours it is out (explicit, not a gap).
**The universe itself is recorded daily, point-in-time** (fixes survivorship bias going forward): once per day at 00:05 UTC, and again at every hourly change (cheap), `universe/dt=YYYY-MM-DD/universe-HH.parquet` with: `ts`, every USDT-M perpetual symbol with its `status` (TRADING / SETTLING / delisted flags from exchangeInfo), `onboardDate`, 24 h quote volume, 24 h close price, `in_recorded_set` (bool), and the reason it was excluded (volume / BTC-ETH rule / not TRADING). Delisted and renamed contracts are therefore preserved with the day they disappeared, so later research can rebuild the exact tradable set of any past day instead of today's survivors.
Every other row is joinable to a model frame by (symbol, hour).

| Series | Source (public, no key) | Cadence | Row content |
|---|---|---|---|
| Funding | `/fapi/v1/premiumIndex` (ONE call returns all symbols: mark, index, lastFundingRate, nextFundingTime) + settled history `/fapi/v1/fundingRate` | hourly (+ 8 h settlements) | rate, next time, mark-index premium |
| Open interest | `/fapi/v1/openInterest` per symbol; history `/futures/data/openInterestHist` | hourly | OI contracts, OI value |
| Long/short ratios | `/futures/data/globalLongShortAccountRatio`, `topLongShortAccountRatio`, `topLongShortPositionRatio` | hourly | 3 ratios (+ long/short shares) |
| Taker buy/sell ratio | `/futures/data/takerlongshortRatio` | hourly | buy vol, sell vol, ratio |
| Basis | `/futures/data/basis` (perpetual vs index) and mark-vs-index from premiumIndex | hourly | basis, basis rate |
| Liquidations (coverage) | WS `!forceOrder@arr` (public, pushed; one event per symbol per second at most, so it UNDER-counts: recorded as a known limitation) | event stream, aggregated hourly per symbol: count, notional long/short, plus a per-hour `coverage` field (seconds the stream was connected) | events themselves kept raw for 30 days, then only the hourly aggregate |
| Spread and depth | WS `<symbol>@depth20@100ms` (and `@bookTicker`) for the universe, sampled once per minute in the recorder (the last message of each minute) | 1 min samples; hourly summary | best bid/ask, spread in bps, depth within 0.1 / 0.25 / 0.5 / 1 % each side in quote currency, imbalance |
| **Spread/depth at signal time and at order time** | NO hook in the bot. The recorder reads the signal times and order times from a read-only export of the bot's state (the daily backup archive, or a status export) and, after the fact, tags each signal/entry with the nearest 1-minute book sample and the hourly series above | joined offline, daily | `signal_id`, `signal_ts`, `entry_sent_ts` -> spread_bps, depth_0.25%, imbalance, OI, funding, ratios at those times, plus the real fill vs the planned entry (slippage) from the journal |
Each row stores `ts_exchange` and `ts_received` (the time WE could first have known it) so look-ahead is checkable. Gaps are explicit gap rows, never interpolated.

## 2. Size per month - my estimates for N = 160 symbols; EVERYTHING SCALES LINEARLY with N. The >= 5 M$ filter is looser than the 10 M$ shadow universe, so N is probably larger (say 200-300: to be MEASURED from the first universe snapshot, I have not counted it). Replace these numbers with measurements after week 1
| Series | Rows / month | Raw | Compressed (parquet, zstd) |
|---|---|---|---|
| Funding + OI + 3 ratios + taker + basis (hourly) | 160 x 24 x 30 = 115k rows x ~12 fields | ~11 MB | ~3 MB |
| Liquidations: raw events (30-day window) | ~100-200k/day (varies with volatility) x ~60 B | ~180-360 MB | ~40-80 MB; hourly aggregate only after 30 days: < 1 MB |
| Depth/spread 1-min samples | 160 x 1,440 x 30 = 6.9M rows x ~100 B (summarised, not the full 20 levels) | ~690 MB | ~150-200 MB |
| Signal/order-time join (small) | a few hundred rows | < 1 MB | < 1 MB |
**Total about 200-300 MB per month compressed at N = 160, i.e. roughly 1.3-2 MB per symbol per month (about 1.0-1.7 MB of it the 1-minute depth/spread); at N = 300 expect 400-560 MB/month, 5-7 GB/year.** The daily universe file is tiny (~600 rows). If the full 20-level book were kept it would be ~10x larger: not planned.

## 3. Rate-limit weight (Binance USD-M futures: 2,400 request weight/min per IP; the recorder budgets 5 %; N = 160 below, linear in N)
- premiumIndex (all symbols): weight 10, once per hour. Funding history: 1 call per 8 h.
- openInterest: 160 calls x weight 1 per hour. `/futures/data/*` endpoints (ratios, taker, basis): ~4 x 160 = 640 calls per hour with their OWN limit (1,000 requests per 5 min per IP) - spread over the hour, about 11/min.
- Depth/book/liquidations: WebSocket streams only, **zero REST weight** (160 depth streams + 1 forceOrder stream fit in one or two connections; limit is 1,024 streams per connection and 5 incoming messages/s per connection - split depth@500ms over 2 connections if needed).
- ticker/24hr (universe filter): weight 40, once per hour; exchangeInfo (universe snapshot): weight 1, a few times per day.
- Total REST at N = 160: about 800 calls per hour = ~13/min (at N = 300 about 1,500/hour = 25/min, still under 2 % of the weight limit, and the `/futures/data/*` limit of 1,000 requests per 5 minutes is not approached), well under 1 % of the weight limit. Backfill on first start (OI/ratios only exist for ~30 days): paced, at most 100 weight/min, runs once.
- The recorder reuses the futfeed weight tracker (pause at 50 % of the limit, 0.5 s gap, honours Retry-After / 418) and runs as its OWN process on its own service, so a ban never touches the bot's IP budget unless they share an IP (they do on Railway: keep the 5 % budget and stop on the first 418).

## 4. Where it is stored
- Written append-only to its own volume: `data/futrec/<series>/dt=YYYY-MM-DD/part-HH.parquet` (temp name -> fsync -> rename; a crash never leaves a half file) + a `manifest.json` per day (row counts, gaps, coverage, checksum).
- Finished days are uploaded once a day to the existing Railway Bucket (S3-compatible; `s3sigv4.py` already signs these requests) under `futrec/<series>/dt=.../`. The volume keeps the last 14 days; the bucket is the archive.
- Cost: the bucket is the same one the monthly job uses; ~3 GB/year is small. Budget guard `FUTREC_MAX_DISK_MB`, and an alert when the volume passes 80 %.

## 5. How Lane B reads it
- Read-only: a separate READ-ONLY bucket key (the recorder holds the write key; Lane B and the trainer hold only read). Lane B never touches the recorder's volume.
- Stable contract: the partition layout above, the `manifest.json` (so a reader can ask "is hour H complete?"), and column names/types fixed in a schema file `futrec_schema.json` with a version number; a schema change bumps the version and never rewrites old files.
- A small loader in the research code (`futrec_read.py`, Lane B's side): `load(series, symbols, start, end)` -> pandas frame indexed by (symbol, ts_exchange) with `ts_received` and a `complete` flag; it refuses a range whose manifests show gaps unless `allow_gaps=True`.
- Pre-registration rule (ROADMAP 0.5) applies: nothing from the recorder enters a model or a decision until a research note is frozen BEFORE looking at results; the recorder itself only guarantees the data is point-in-time (what was knowable at `ts_received`).

## 6. Safety and tier
LOW tier: new standalone file/service, no key at all (public endpoints only), imports no bot/execution/trades/telegram module, writes nowhere but its data dir, default off, its own healthchecks.io check; deleting its data changes nothing in the bot. Tests (each pinned): no trading-module import; no authenticated endpoint; atomic file writes; gap rows on a missed poll; the as-of join never uses a sample AFTER the order time.

## 7. Build order
0. The hourly universe filter + the daily point-in-time universe file (this is the part that cannot be recovered later, so it goes first).
1. Funding + OI + premium/basis + the upload and manifest (cheapest, most useful).
2. Ratios + taker.
3. Liquidation stream with coverage.
4. 1-min spread/depth sampling.
5. The signal/order-time join + `futrec_read.py`.
6. Backfill of the ~30 days Binance still offers.

## 8. Open questions for Ahmed (universe and 1-minute depth: decided 2026-12-01)
- OK that the ratio/OI history before the start date is limited to Binance's ~30 days?

## Known gaps (recorder's own files)
Open interest is missing for three hours; premium and universe were saved. Each time a master push redeployed the service in the first minutes of the hour, while the OI loop was running, and the new container waited for the next hour. The hour has no manifest entry (no gap rows).

| Hour (UTC) | Redeploy |
|---|---|
| 2026-12-08 09:00 | 09:03 |
| 2026-12-09 17:00 | 17:02 |
| 2026-12-10 06:00 | 06:02 |

Since A63 a startup catch-up records the current hour if it is not complete. `tools/futrec_backfill_oi.py` can fill the three hours into a separate `oi_backfill` series (5-minute point at HH:00 from openInterestHist, marked `backfill`, not the same measurement as the recorder's sample; a reader opts in). Binance serves about 30 days: run it before about 2027-01-07. Not run yet.
