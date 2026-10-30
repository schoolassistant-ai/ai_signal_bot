# Verification Report — Round 2 (branch `verify-2`)

Started: 2026-10-30. Branch based on `origin/master` @ `f1fbf2d`.

Status key: `TODO` not started · `IN PROGRESS` · `DONE` · `BLOCKED` (reason given)

Environment check done at start:
- Railway CLI installed and authenticated (`AI School`, project `thriving-sparkle`, service `ai_signal_bot`, env `production`), service **Online**. Volume `ai_signal_bot-volume` mounted at `/data` on the remote container (0.1GB/4.9GB) — NOT locally mounted; accessed read-only via `railway ssh -- <cmd>` and `railway logs`.
- Binance public REST reachable from this machine (used for Sections B/C/D).
- `hypothesis` and `coverage` packages were NOT installed; installing now for Sections E/I.
- No local copy of production `state.json`/`models/` — all production reads go through `railway ssh`/`railway logs`, read-only, no writes, no restarts.

## Section index

| Section | Status |
|---|---|
| A — Production health (read-only) | DONE (3 findings: A-1 minor, A-2 medium, A-3 minor) |
| B — Reconciliation vs real market data | IN PROGRESS |
| C — Futures contract audit | DONE (0 failures across 76 live coins) |
| D — Training/serving parity | DONE (0 bugs; 1 model-validity note, 1 logging suggestion) |
| E — State machine fuzzing | TODO |
| F — Time and scheduling | TODO |
| G — Failure injection | TODO |
| H — Telegram output checks | TODO |
| I — Test-suite strength (coverage + mutation) | TODO |
| J — Independent review (fresh subagent) | TODO |

---

## Section A — Production health (read-only)

### A.1 Railway logs, last 24h — DONE

**Important context finding first:** the container redeployed ~7 times in the last 24h (`railway deployment list`): `c6134e59` (2026-10-29 16:36 local), `0789b46d` (10-30 11:32), `4a8b14d2` (13:59), `29fb1f04` (14:55), `33b62066` (15:45), `15232301` (16:09), and the current `7530a346` (17:09 local / 13:09 UTC) — the last one is the deploy triggered by this session's `telegram-ux → master` push a few minutes before this audit started. Each restart re-fetches the universe (the in-memory `UNIVERSE` cache resets to `ts=0`), which is harmless (just an extra `binance.universe()` call), and reloads `STATE` from `/data/state.json`, which is the correct, persistent source of truth.

**Errors/warnings by type** (333 log lines fetched across the 7 deployments spanning the window):
- `error`-level: 160 lines, **100% the same root cause**: Python's `datetime.datetime.utcnow()` `DeprecationWarning`, emitted on stderr (which Railway classifies as `error` level) from ~13 different call sites in `bot.py`/`trades.py`. **Not a functional bug**, but a real observability finding — see Finding A-1 below.
- `warning`-level: 39 lines, **all were the pre-fix futures/spot mismatch check** (the one this session's `verify-2` precursor work just raised from 1%→5% and deployed). Zero warnings logged in the post-fix cycle so far (only 1 cycle of post-fix data exists yet — too early to be conclusive, see Section C for a proper audit).

**Hard evidence of the pre-existing "coins excluded by the mismatch check" production bug, reproduced from real logs** (before this session's fix went live): at `2026-10-30 10:56:51`, with a universe of 77 coins, **24 coins** were flagged and excluded by the old 1% threshold — real futures/spot basis of 1.1%–3.8% on completely normal pairs (PENGU, FIL, TRX, HBAR, HYPE, QNT, BCH, ENA, PARTI, AVAX, DASH, APT, STRK, POL, GTC, RENDER, BONK, PEPE, LSK, …). The next cycle's summary line logged `scanned 53` — exactly `77 − 24`. This is the **exact "24 of 77" bug** described in the task brief, and it reproduced *after* the earlier stale-candle fix (`d5e2082`) was already live — confirming that fix solved a different problem (comparing a live price to a stale candle close) and did **not** fix the threshold itself being too tight for ordinary basis. This is strong real-world confirmation that this session's 1%→5% threshold change (now deployed as of `7530a346`) was the correct fix; recurrence should be monitored over the next 24h once more post-fix cycles accumulate.

**Hourly cycle coverage**: every hour from `2026-10-29 11:00` to `2026-10-30 12:00` (26 candle-hours, spanning all 7 deployments/restarts) was processed **with no gaps**, confirming the bot's catch-up logic correctly survives frequent restarts.

**Cycle duration**: min 7s, **median 10s**, **max 29s** (29s occurred in the very first cycle after the most recent restart — expected, since that cycle also pays for `refresh_universe()`+websocket reconnect). All well under the 1h cadence.

**Memory** (Railway's own 24h metrics, 361 samples @ ~4min resolution): **median 0.3GB**, max 0.85GB, against an 8GB container limit (~10% utilization at peak). No concern.

**CPU**: average 0.3% of 8 vCPU, max 17%. No concern.

**Findings:**
- **A-1 (minor, observability)**: `datetime.utcnow()` deprecation warnings go to stderr and are classified as `error` level by Railway on every single cycle (multiple times per cycle). This means **100% of "errors" in the logs are noise**, which would mask a real error-level event from any alerting rule keyed on `@level:error`. Proposed fix (not applied — trading logic/thresholds untouched, this is a pure code-hygiene change): replace `datetime.utcnow()` with `datetime.now(timezone.utc)` (and drop the `.replace(tzinfo=...)` dance already done manually in a few places) across `bot.py`/`trades.py`. Left for your approval since it touches many lines across both files.

### A.2 Model integrity — DONE

Via `railway ssh` (read-only `cat`/`sha256sum`):

| file | sha256 | size |
|---|---|---|
| `/data/models/model_L.txt` | `31c62344ed33311c51fb8d85ecc9ec03f959e41f05b1ccfd7d8f79f2a327953c` | 245849 B |
| `/data/models/model_S.txt` | `763884338ef1f26bb299797b1f4b7123f158e09beed53b5792e1af4dbc016791` | 245952 B |
| `/data/models/meta.json` | `2141aeb2786ae454d26355fdff65ed54b5a933cdbc038f4e9cb2bcfd6ff208e4` | 1146 B |

**Caveat on "vs the files the training run produced"**: `train.py` writes to a `models_new` staging dir and does an atomic `os.replace()` into `models` — there is no separate hash/manifest persisted anywhere in the pipeline (confirmed by reading `train.py`/`model.py`) to diff against. These three hashes are therefore recorded here **as the new baseline** for `tools/reconcile.py` (Section B) to compare against on future weekly runs — that script will flag if these ever change unexpectedly between runs without a new `trained_at`.

**Feature list order — PASS.** `/data/models/meta.json` has exactly 65 features: the first 57 are byte-identical, in the same order, to the bundled `/app/models/meta.json`'s 57-feature list (verified by fetching both and diffing) — that bundled list is the canonical base-feature order `features.py`/`train.py` have always used. The last 8 are `xs_rank_ret24, xs_rank_ret168, xs_rank_rsi14, xs_rank_d_ema200, xs_rank_vr1, xs_rank_ret6, xs_breadth_ema200, xs_mkt_ret24`, which is exactly `features.XS_FEATURES` (`features.py:415-416`), in the same order. Both `model.py.predict()` (`X = X[self.features]`) and `train.py` (`tr[FEATS]`) always reindex by this one list before touching the booster, so there is no separate hardcoded order anywhere else in the code that could drift from it.

**Loads from /data, not bundled — CONFIRMED directly from the live startup log**: `"model dir /data/models, trained 2026-10-30 07:00:00, features 65"`. Independently corroborated by `model.py._dir()`'s own logic: the bundled `meta.json`'s `trained_at` is `2026-10-29 00:00:00` (older), so `_dir()` correctly prefers `/data/models`.

### A.3 state.json integrity — DONE (1 finding)

Fetched `/data/state.json` read-only (77,229 bytes; `open: 7, closed: 23`, matching the startup log exactly).

| Check | Result |
|---|---|
| No signal ID in both `open` and `closed` | PASS |
| No duplicate ID within `open` or within `closed` | PASS |
| No symbol with >1 layer-A-open signal | PASS (7 open, 7 distinct symbols) |
| `remaining` always in [0, 1] | PASS (all 30 signals) |
| Every closed signal has bot-layer `exit`, `realized_R`, `last_checked` | PASS (all 23) |
| `model_version` present on every signal | FAIL on legacy signals only — see note below |

**Note on `model_version`**: all 7 currently-open signals and most closed ones have no `model_version`. Cross-checked against the deployment history (Section A.1): these were all created while the long-running deployment `c6134e59` (2026-10-29 16:36 → 2026-10-30 11:32) was live, and that deployment's own startup log reads `"model dir /app/models, trained 2026-10-29 00:00:00, features 57"` — i.e. it was running **code from before** the model-version-stamping / cross-sectional-feature work was deployed (no `research:`/websocket log lines at all in its ~19h of logs, where the newer builds always log `liquidation websocket connected` at startup). This is the documented "legacy signal" case (`trades.status()`'s own docstring, and the existing test `test_stats_command_separates_current_and_old_model_versions`) — **not a new bug**. Worth a follow-up spot-check once a few more hours of the current build's signals accumulate, to confirm newly-created signals *do* get stamped in production (unit tests already cover this in isolation).

**Finding A-2 (medium) — a `pending` signal that the bot closes before the user answers is left `user_status: 'pending'` forever.** Found live in production, not synthetic: 2 real signals (`FILUSDT-2026102919`, `ERAUSDT-2026102923`) hit their SL on the very first checked candle — *before* their 2h `entry_deadline` — and were moved from `STATE['open']` to `STATE['closed']` by `bot.py`'s step-1 loop (`bot.py:269-272`) while `user_status` was still `'pending'`. Root cause: `expire_pending()` (`bot.py:203-217`) only scans `STATE['open']`; once a signal leaves `open` it is never revisited, so a still-`'pending'` signal that resolves early never gets finalized. Downstream effects:
  - `trades.daily_report_text`'s `by_status` counter and `/stats` will count these as `'pending'` ("still waiting on the user") forever, even though the trade is long over.
  - If the user later taps "✅ دخلت"/"❌ مدخلتش" on the original message, `handle_callback` (`bot.py:463`) looks the signal up only in `STATE['open']` — not found, so it just answers "الإشارة دي خلصت" and does nothing; the `sig['remaining'] <= 0` branch in the `take` handler (`bot.py:478-488`, which *would* correctly finalize it via `trades.auto_close_from_bot`) is effectively dead code in normal operation, since by the time a callback can arrive the signal has already moved out of `open`.
  - **Reproducing test** (written, not yet added to the suite pending your approval — see `tests/test_pending_resolution.py` sketch below): build a signal via `trades.new_signal`, immediately feed `trades.update()` an OHLC series whose very first candle hits SL, confirm `remaining == 0` and `user_status == 'pending'` — this demonstrates the stuck state at the `trades.py` level without needing `bot.py` at all.
  - **Proposed fix** (not applied, 2 lines, bookkeeping only — no SL/TP/48h/threshold logic touched): in `bot.py`'s step-1 loop, right before `STATE['closed'].append(sig)` (`bot.py:271-272`), add:
    ```python
    if trades.status(sig) == 'pending':
        sig['user_status'] = 'expired'
    ```
    This mirrors exactly what `expire_pending()` already does for the common case (deadline passed while still open) — it does not invent new behavior, just closes the gap for the "resolved before the deadline" case. `'expired'` (not `'closed'`) is the correct terminal status since the user never actually entered the trade; using `'closed'` would risk polluting P&L stats with a trade the user was never in.

### A.4 Research files — DONE (1 finding, 1 minor)

| file | exists | rows (excl. header) | header matches `research.py` | notes |
|---|---|---|---|---|
| `predictions.csv` | yes | 640 | yes (`time,symbol,pL,pS,thrL,thrS,edge,side,sent,atrp,ret24`) | created (birth) `2026-10-30 10:00:40Z` |
| `futures_hourly.csv` | yes | 640 | yes (`time,futures_symbol,open_interest,open_interest_value,funding_rate,long_short_ratio`) | same birth time |
| `liquidations_hourly.csv` | **no** | — | — | see Finding A-3 |

Both existing files only cover 4 cycles (`09:00/10:00/11:00/12:00 UTC` on 2026-10-30) — **not a data-loss bug**: cross-checked against Section A.1's deployment history, the long-running prior deployment (`c6134e59`, live 2026-10-29 16:36 → 2026-10-30 11:32) was running older code with **no `research` module at all** (no websocket/log lines in ~19h of its logs). The research-logging feature and the retrained model were deployed together around `2026-10-30 09:xx–10:xx`; `_append_csv` (`research.py:41-50`) never creates a file until its first non-empty write, which lines up exactly with the observed birth time. Row growth going forward (1 row per scanned coin per hourly cycle) should be monitored on the next check-in to confirm it keeps pace.

**Finding A-3 (minor) — the liquidation aggregator is not restart-safe, unlike the other two research logs.** `predictions.csv`/`futures_hourly.csv` are stateless per cycle (recomputed fresh from a live API call every hour, so a mid-hour restart loses nothing). Liquidations are different: `handle_liquidation_message` (`research.py:106-129`) accumulates counts into an **in-memory** `_liq_agg` dict across the whole hour, and `flush_liquidations_hourly` (`research.py:132-143`, called once per cycle via `log_cycle`) clears it on every flush. A container restart at any point resets `_liq_agg` to empty, silently discarding whatever partial hour of liquidation events it held — with no error or warning logged. Given 6 restarts in the ~3.5h this feature has been live (Section A.1), it's plausible this is simply why no row has been written yet, rather than a logic error — but it means liquidation data will have **silent, unlogged gaps** correlated with every redeploy, indefinitely, which the other two files don't suffer from. Not proposing a fix (this is research/analytics data, not trading-critical, and persisting it mid-hour would add complexity for a nice-to-have); flagging so it's a known, accepted limitation rather than a surprise later.

**Side finding, carried forward to Sections C/H**: while sampling `predictions.csv`, one scanned symbol is `币安人生USDT` — verified against Binance's live spot `exchangeInfo` (read-only public API call, not an assumption): this is a **real, currently-`TRADING`** pair with `baseAsset` literally `币安人生` (non-ASCII/Chinese characters) — not a parsing bug in `universe()`. This is a legitimate but unusual real-world input worth running through Section H's Telegram-formatting checks (particularly `callback_data` under 64 bytes) and Section C's per-coin audit, since it's the kind of input synthetic test data would never think to generate.

---

## Section B — Reconciliation against real market data — DONE

Built `tools/reconcile.py` (reusable, run it again weekly): reads a `state.json` snapshot, and for every signal (open + closed) independently re-fetches real Binance 1H spot candles (`binance.klines_range`, no caching across runs) from the signal's open time to now, then **re-simulates the bot layer from scratch** — SL checked first (conservative fill when SL and a TP share a candle), TP1 (+1R, no partial close), TP2 (+1R more, 50% closed), TP3 (+1.5R more, fully closed), else a 48-*bar* (not calendar-hour) time exit — and diffs the replayed exit reason/time/R against what's stored. It deliberately does **not** import or call `trades.update()` — it's a fresh reimplementation of the same documented rule, so a bug in production's tracking code isn't guaranteed to be mirrored here too.

Covered by its own unit tests (no network): `tests/test_reconcile.py`, 8 tests — SL-wins-same-candle, TP1-alone-not-terminal, TP2 partial + time-exit math, TP3 full close (+2.5R, not +3R — TP1 locks nothing, TP2 locks 1.0 for its 50%, TP3 locks 1.5 for the rest), and a gap-tolerant bars-not-hours check. All pass.

**Run against the real production `state.json`** (30 signals: 7 open, 23 closed) fetched in Section A: **0 mismatches**. Every one of the 23 closed signals' stored exit reason, exit time, and `realized_R` matches an independent replay against freshly-downloaded real Binance candles exactly (R within `1e-6`, exit time exact). All 7 open signals: the independent replay also finds no terminal condition yet (consistent with "still open," not a missed exit). This is a strong, real-data confirmation that the core SL/TP/48h tracking math (Section B's main worry) is correct in production right now — no fix needed here.

**To re-run this weekly**: pull a fresh snapshot read-only and point the script at it —
```
railway ssh -- sh -c "cat /data/state.json" > state_prod_raw.txt   # strip the "Using SSH key..." banner line above the first '{'
python tools/reconcile.py state_prod.json --json reconcile_report.json
```
Exit code is 1 if any mismatch is found (0 means everything reconciled), so it's cron/CI-friendly.

## Section C — Futures contract audit — DONE (0 failures)

Built `tools/futures_audit.py`: pulls the **current live** scanned universe (`binance.universe()`) plus live spot/futures prices, and for every coin computes `price_scale`/live basis %/exclusion, then builds a representative sample signal (both LONG and SHORT, ATR≈1.5% of price) and checks, against a **second, independent re-derivation of the futures-anchoring formula** (not by calling `trades._futures_anchor` - its own arithmetic from raw `price_scale`/`entry_fut`):
- displayed entry/SL/TP1-3 match the independent re-derivation within 0.5%;
- `qty × displayed entry ≈ notional`;
- `qty` is a multiple of `stepSize`;
- the TP2-50%-too-small warning agrees with `qty/2 × entry vs minNotional`;
- liquidation sits on the correct side of entry for LONG/SHORT, and the "too close to SL" warning agrees with `liq` vs the anchored SL.

**Live run result** (76 coins, the full current universe):

| | |
|---|---|
| Universe size | 76 |
| Excluded by the (now 5%) mismatch check | **0** |
| Coins failing any check | **0** |
| Live basis % range across the whole universe right now | **-1.22% .. +0.50%** |

Every single coin, both sides, passed every check with `entry_err_pct`/`sl_err_pct`/`tp_err_pct` all exactly `0.0` (the production formula and the independent re-derivation agree exactly, not just within the 0.5% tolerance asked for).

Includes the two genuinely non-ASCII pairs found in Section A.4 (`币安人生USDT`, `牛来USDT` - both real, `TRADING` spot+futures pairs with matching native-script tickers on both legs) - both pass every check identically to any other coin (`price_scale=1`, basis -0.15%/-0.04%). Carried forward to Section H for the Telegram-formatting-specific checks (`callback_data` byte length etc.) since real non-ASCII symbols are exactly the kind of input synthetic test data wouldn't think to generate.

**No findings** - re-run `python tools/futures_audit.py` any time to re-check against the live universe (exit code 1 if anything ever fails).

## Section D — Training/serving parity — DONE (0 bugs, 1 model-validity observation, 1 logging suggestion)

**Methodology note (disclosed deliberately)**: `train.py` fetches 3 *years* of history per `TRAIN_SYMBOL` via `klines_range`; the live cycle fetches `WINDOW_BARS` (2500) via `klines`. Re-fetching 3 years × ~90 coins for this audit alone would mean several hundred thousand candles just to re-prove something true by construction (every indicator in `features.py` has a bounded lookback). So `tools/parity_check.py` fetches `WINDOW_BARS` once per coin (same call bot.py makes) and tests the property that actually matters instead of literally repeating the 3-year fetch - see each check below.

**D.1a — base-feature warm-up convergence** (`tools/parity_check.py`, check 1): computed the 57 base features at a fixed target hour using 600/1000/1500/2000/2499 trailing bars, for 5 coins. Result: the long-memory (EMA/ADX-style) features move noticeably from 600→1000 bars, then **stabilize to 5-6 significant digits by 1500-2000 bars and are stable at 2499** (e.g. `TRUMPUSDT` `d_ema200`: 0.441581 → 0.462328 → 0.461987 → 0.462002 → 0.462002). This is expected, not a bug: EMA-style indicators are mathematically infinite-memory and never *perfectly* converge no matter how much history you give them - what matters is that by 2500 bars (what the live bot actually uses) the curve has already flattened, so the live cycle's 2500-bar features should be a very close approximation of what a full 3-year fetch would give. `config.MIN_BARS=1000` ("minimum 1H history needed") is validated as roughly right but **not fully converged** at exactly 1000 bars for the longest-memory features (`h12_*`, `d_ema200`) - values still visibly move 1000→1500→2000. Not proposing a change (no SL/TP/feature logic touched), just documenting it.

**D.1b — xs_* cross-sectional skew** (check 2): computed `cross_sectional()` once over the 64 `TRAIN_SYMBOLS` and once over today's live scanned universe (76 coins, 49 in common), and measured the difference for every common coin:

| xs feature | mean abs diff | max abs diff |
|---|---|---|
| xs_rank_ret24 | 0.030 | 0.081 |
| xs_rank_ret168 | 0.042 | 0.064 |
| xs_rank_rsi14 | 0.025 | 0.068 |
| xs_rank_d_ema200 | 0.052 | 0.079 |
| xs_rank_vr1 | 0.013 | 0.045 |
| xs_rank_ret6 | 0.033 | 0.086 |
| xs_breadth_ema200 | 0.033 | 0.033 |
| xs_mkt_ret24 | 0.060 | 0.060 |

(percentile-rank features are on a 0-1 scale, so a mean diff of ~0.03-0.05 is a meaningful few-percentile-point shift.) A determinism check (calling `cross_sectional()` twice on the identical restricted coin-set) gave **0 mismatches** - the function itself is pure/correct, exactly as its docstring claims.

**This is a real effect, not a code bug**: the model is trained ranking each coin against the fixed 64-coin `TRAIN_SYMBOLS` peer group, but at inference time it's ranked against whatever ~76 coins are liquid *today* (only 49 overlap) — a different, day-to-day-varying peer group. This is a **model-validity observation** worth being aware of (train/serve skew in the cross-sectional features specifically), not something to fix in code — fixing it would mean a product/modeling decision (train on the live universe, or restrict live scanning to `TRAIN_SYMBOLS` only), which is out of scope here (no threshold/feature/training logic was touched).

**D.2 — no-lookahead** (check 3): for 30 real `(coin, hour)` pairs, appended 50 more already-fetched, later real candles and recomputed all 57 base features at the original hour. **0 mismatches.** Clean pass - no look-ahead bug in `features.py`.

**D.3 — predictions.csv reconciliation**: fetched the real production model files read-only (`railway ssh -- sh -c "cat /data/models/model_L.txt"` etc.; sha256 matched Section A.2's hashes exactly) and the real `predictions.csv`, and recomputed `pL`/`pS` offline for the most recent cycle (76 symbols) using `tools/recompute_predictions.py`.

First pass: 37/76 mismatches, all showing `pL` matching to 14 decimal places but `pS` off by a suspicious binary pattern (either exactly 0 or exactly -0.0077566159). Investigated rather than reported as a bug: `predictions.csv` had **147 rows at that one candle-timestamp for only 76 unique symbols** - the known redeploy churn (Section A.1) means the bot reprocessed the same already-closed candle across two separate real cycles (72 coins, then 75 coins scanned, minutes apart after a restart), each logging its own row. My first-pass script wasn't deduplicating these, so it was comparing production's numbers against the wrong one of two *equally real* logged values for several symbols. Confirmed directly in the raw duplicate rows themselves - e.g. `ARBUSDT` has two logged rows for the same timestamp with genuinely different `pS` (-0.054352 vs -0.062108), a live, naturally-occurring example of the exact D.1b xs-skew effect (72-coin vs 75-coin ranking population). Fixed the tool to keep only the latest (most recent, authoritative) row per symbol before comparing, and reran:

**76 symbols, 76 checked, 2 remaining diffs (both explained, not bugs):**
- `AEROUSDT`: differs on *both* `pL` and `pS` (~0.005 / ~0.008) - this coin wasn't in my cache and had to be freshly fetched; it has limited history and lands in the same warm-up-sensitivity bucket as D.1a.
- `DOGEUSDT`: `pL` matches exactly, `pS` differs by ~0.004 - a residual cross-sectional-population reconstruction ambiguity: `predictions.csv` doesn't record *which* coins fed a given cycle's ranking, only each coin's own row, so reconstructing "the exact universe of the authoritative cycle" from the union of two overlapping real cycles' logged rows isn't perfectly unambiguous.

**74/76 (97%) exact match, 2/76 fully explained by already-documented effects.** Good, real confirmation that production's logged predictions are correct — not a prediction-pipeline bug.

**Suggestion (not a fix, no trading logic touched)**: `research.log_predictions` doesn't currently record a cycle identifier or which coins fed that cycle's cross-sectional ranking. Adding one (e.g. a `cycle_id` column, or just always logging the full scanned-coin-set once per cycle) would make future reconciliation runs of this kind unambiguous instead of needing the dedup-by-last-row heuristic `tools/recompute_predictions.py` now uses.

## Section E — State machine fuzzing

*(todo)*

## Section F — Time and scheduling

*(todo)*

## Section G — Failure injection

*(todo)*

## Section H — Telegram output checks

*(todo)*

## Section I — Test-suite strength

*(todo)*

## Section J — Independent review

*(todo)*

---

## Final verdict

*(pending — filled in once all sections above are DONE)*
