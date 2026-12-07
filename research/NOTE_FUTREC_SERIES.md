# NOTE - futures series (funding, basis, open interest): which model could use which, and how much history a test needs

2026-12-07, Lane B. A planning note, not a prereg; no data has been looked at for it. Sources: docs/DESIGN_FUTURES_RECORDER.md, futrec.py (A20 first slice, 31f77a6 on master), PREREG_DRAFT_S7_FUTURES_DATA.md.

## 1. Two sources, two jobs
 * **The public archive** (data.binance.vision: `futures/um/monthly/fundingRate`, `futures/um/daily/metrics` 5-min OI / long-short / taker, 1 h `premiumIndexKlines`, `markPriceKlines`, `indexPriceKlines`) gives HISTORY now: it is what a walk-forward test can use. Funding goes back to each contract's listing; `metrics` coverage on the 64-list per the L0 scan: 65-89 % of coin-hours per half-year 2023H2-2026H2.
 * **futrec** (the live recorder: hourly universe snapshot, premiumIndex = mark / index / last funding / next funding time, openInterest; ratios, taker, basis endpoint, liquidations and depth are later build steps) gives what the archive cannot: (a) the LIVE values the bot would see at the bar close (train / serve parity, S7 section 5), (b) the PIT futures universe going forward, (c) series with no archive at all (liquidations, depth / spread). The live API keeps OI / ratio history for ~30 days only, so for live OI features futrec is the only history there will be.
 * Consequence: tests run on the archive; futrec decides whether a feature that passes can be served live (parity), and it is the only source for liquidation / depth ideas.

## 2. Series -> model
| Series | Feature form (no absolute levels) | R-model (market direction) | S0 coin model (S7a) | Exit reviewer X1 | I-002 direction-only | Live source |
|---|---|---|---|---|---|---|
| Funding rate | last settled, mean of last 3, own 90-day rank; cross-sectional mean and dispersion | YES: tier-mean funding and dispersion (crowding of the whole market) - the most natural new market-level column | G-FUND (coin rank vs the cross-section) | funding paid so far in R; funding rank at the review hour | as R-model (crowding filter); funding is also a COST of the book | futrec premium (hourly) |
| Basis / premium | premium index 1 h and 24 h mean, mark-index, perp-vs-spot | YES: tier-mean premium (leverage demand) | G-FUND | premium change since entry | as R-model | futrec premium (mark, index); spot basis from the bot's spot feed |
| Open interest | OI value change 1 / 6 / 24 h (log), OI value / 24 h quote volume, cross-sectional rank | YES: aggregate OI change of the tier (leverage build-up / flush) | G-OI | OI flush during the hold (S7b R3 as a feature) | as R-model | futrec oi (hourly) |
| Long / short, taker ratios | level rank, 24 h change | possible (aggregate taker imbalance) | G-CROWD | - | - | futrec build step 2 (not yet) |
| Liquidations, depth / spread | hourly counts / notional; spread bps, depth 0.25 % | no history -> no test | no history -> no test | later (cost of an early close) | - | futrec steps 3-4 (not yet) |

Priority, my proposal: market-level funding + OI change + premium as ONE added feature group to the R-model (v3, only if v2's Stage F-R shows skill or comes close; a feature group added after a failure is a new trial), before the coin-level S7a groups - the decomposition says the edge is market timing, so market-level crowding is the place where these series fit the evidence.

## 3. Minimum history before a test
 * **The rule the gates imply:** a walk-forward screen needs >= 365 days of train before the first test fold and enough out-of-sample time for "4 of 5 half-years" -> about 12 + 30 = **42 months** of the series. The archive has that for funding and premium on most tier coins and for `metrics` from roughly 2023 on the coverage rule already decided (a fold is screened if >= 50 % of tier coin-hours have >= 12 months of history before the fold start, else its arms are shadow-only; S7).
 * **Market-level (R-model) features:** the target is 48 h with ~360 independent windows over the PIT span. The AUC standard error at n independent windows is about 0.58 / sqrt(n): 2 years (~360 windows) -> SE ~0.030, so t >= 2 needs AUC >= ~0.56; 1 year (~180) -> SE ~0.043, AUC >= ~0.59. A market-level feature with only futrec history therefore needs **>= 2 years of recording** before a test can pass the R-model gate; with the archive it can be tested now.
 * **Coin-level (S7a) features:** the S7 coverage rule above; from the archive.
 * **Exit reviewer (X1) features:** the archive for funding / premium / OI; ~2300 trades x <= 48 review hours is enough rows; the limit is the trade count, not the series.
 * **futrec-only series (liquidations, depth):** no backtest possible. Minimum: a record-only period, then a frozen prereg; for an execution-cost or exit use **>= 6 months of recording AND >= 150 live / shadow trades** (the shadow rule) before any test; for a signal feature, 2+ years as above.
 * **Parity check before any live use** (S7 section 5): >= 30 days x >= 10 coins of futrec values against the archive values at the same timestamps (the difference distribution), so futrec must have run >= 30 days with clean manifests before any passing feature can be shadowed. Whether the recorder service is running (FUTREC_ENABLED) is Lane A / Ahmed's; I have not checked it.
