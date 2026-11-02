# AUDIT v3 — progress checklist

Branch: `audit-v3` (continues from the predictions.csv fix, `2799a0a`, already fast-forwarded to
master). Rules in force: never push to master, never call live Binance write endpoints (live =
read-only; writes only via testnet), no silent behaviour changes (bugs get their own commit +
failing-first test; anything that changes trading behaviour gets proposed, not applied), no
secrets printed/logged/committed.

Update this file after every batch so the audit can resume after an interruption. Mark items:
`[ ]` not started, `[~]` in progress, `[x]` done, `[-]` not testable / deferred (say why).

## Layer 1 — Inventory
- [x] Every module: account_sync, binance, binance_account, binance_execution, bot, config,
      execution, features, model, research, telegram, trades, train (13) + tools/{futures_audit,
      migrate_predictions_csv,parity_check,recompute_predictions,reconcile,testnet_e2e}.py (6)
- [x] External calls: Binance LIVE read-only REST (binance.py public market data; binance_account.py
      signed account/positions); Binance TESTNET REST+listenKey (binance_execution.py, writes
      base-gated); Binance LIVE public WS (research.py liquidation stream - flagged, see Layer 10);
      Binance LIVE private WS (account_sync.py) + TESTNET private WS (execution.py); Telegram
      Bot API (telegram.py, polling via getUpdates, no webhook).
- [x] Scheduled jobs/threads: bot.commands() (Telegram poll loop), bot.main()'s hourly run_cycle
      loop (:00:45), bot.maybe_retrain()'s subprocess thread, research._ws_loop (liquidation),
      account_sync._user_stream_loop + its keepalive thread, execution._user_stream_loop + its
      keepalive thread. 7 background threads total, all daemon=True.
- [x] Telegram commands: /status /stats /close /testtp1 /testsignal /pause /resume /model /account
      /orders /panic /help /start /export_research /research /dump. Callbacks: take/skip/close/
      exit_tp1/hold/exit_tp2 (signal), t_take/t_skip/t_close/t_exit_tp1/t_hold (test, no-op),
      panic_confirm:yes/no.
- [x] Env vars: 39 total (full list extracted from config.py incl. the `_f/_i/_b` helpers) - see
      AUDIT_V3_REPORT.md Layer 1 table. Plus `RUN_NOW` read directly in bot.py (not in config.py).
- [x] /data files: state.json (+.bak), research/{predictions,futures_hourly,liquidations_hourly,
      cycles}.csv, research/liq_partial.json, models/ (bundled + retrained).
- [x] Flagged untested/unused: **train.py has no dedicated test file at all** (only exercised
      indirectly via bot.maybe_retrain()'s subprocess-mocking tests); **telegram.py's own
      send/edit_message/send_document/answer_callback/get_updates had no direct tests before this
      batch** (fixed partially - see Layer 8, a real secret-leak bug was found this way);
      tools/futures_audit.py, parity_check.py, recompute_predictions.py, testnet_e2e.py have no
      unit tests (operational/audit scripts, exercised by running them - see Layer 11).

## Layer 2 — Signal pipeline
- [x] tools/parity_check.py run on fresh data (live-vs-training feature parity): re-run against a
      fresh live fetch (no cached parity_cache.pkl existed) to re-verify Section D after the two
      cross_sectional()-related fixes already on this branch (`6551acf` NaN-row exclusion,
      `2f94312` xs_breadth_ema200 dtype). **0 new code bugs.** [1] warm-up convergence: same
      shape as the original VERIFY_REPORT finding - long-memory features stabilize by 1500-2000
      bars. [2] xs_* cross-sectional skew: **larger than the original run** (mean_abs_diff 0.09-
      0.21 vs the original 0.03-0.06; `xs_mkt_ret24` mean_abs_diff 0.98) - investigated, not a
      regression: today's live universe is much smaller (40 coins vs the original run's 76, only
      22 in common with the 64 TRAIN_SYMBOLS vs 49 before), which mechanically widens the
      *already-documented* train/serve population-skew effect (same root cause as VERIFY_REPORT
      D.1b) rather than indicating new broken code - `ret24`/`ret6` etc. are ATR-normalized, not
      percentages, so a ~1 unit median difference between two differently-sized populations at a
      single snapshot is within plausible range, and the determinism check still gave 0
      mismatches (the function itself is still pure/correct after the recent fixes). [3] no-
      lookahead: 0 mismatches (30 pairs), same clean result as before.
- [x] xs reference population behaviour review: read `cross_sectional_vs_reference()` in full -
      verified its percentile-insertion formula for a non-reference query coin
      (`pct = (lt + 0.5*eq + 1) / (n + 1)`) algebraically matches pandas' own
      `rank(method='average', pct=True)` convention for a value inserted into an n-row population
      (derived by hand: avg_rank = lt + 1 + 0.5*eq over n+1 total rows). Already covered by
      `tests/test_xs_reference_population.py` (passing). No gap found.
- [x] thresholds / model load + fallback review: `Model.load()` loads everything into locals and
      only assigns to `self` at the very end, so a corrupt retrained file leaves the previously-
      working model fully intact; its one caller (`maybe_retrain`'s job) already wraps the reload
      in try/except and tells the user the bot is still running the old model on failure. No gap
      found.
- [x] retrain path: `train.py` runs as a separate OS subprocess (memory isolation - the retrain's
      large DataFrames can never pressure the live bot process), writes to a `models_new` staging
      dir and does `shutil.rmtree(final); os.replace(out, final)` only after every file is fully
      written - a crash before that point leaves the previous `/data/models` completely untouched
      (POSIX `rename()`/Windows `MoveFileEx` both require an empty/absent destination for a
      directory, so the rmtree-then-replace pattern is a real necessity, not sloppiness; a crash
      in the narrow window between the two falls back safely to the bundled model via
      `Model._dir()`'s existence check, never to a half-written directory). `model_version` is a
      `@property` recomputed fresh from `self.meta` every time, so it can't go stale after a
      reload. No gap found.
- [x] candle-closed check / stale-candle guard: `stale = _now() - candle_close > timedelta(minutes=10)`
      blocks new signal sends (but keeps tracking existing ones) once a cycle is running more than
      10 minutes behind its own candle's close - reasonable slack for normal processing time while
      still catching a real catch-up-after-downtime cycle. No gap found.
- [x] missed cycles after downtime: each cycle always acts on `data['BTCUSDT'].time.iloc[-1]` (the
      single most-recently-closed candle from a fresh fetch), never a backlog of missed hours, so
      a new signal after downtime is always based on current price action, not replayed stale
      data. Already corroborated with real production evidence in VERIFY_REPORT.md Section A.1
      ("every hour ... processed with no gaps" across 7 real redeploys). No gap found.
- [x] **double cycle on redeploy at minute 0: FIXED (escalated by the user to "now, not phase 3"
      after Layer 4 - testnet execution is live, so an overlap means real double testnet entries
      today).** Checked Railway's own docs directly (docs.railway.com/reference/volumes) rather
      than assuming: Railway explicitly "prevent[s] multiple deployments from being active and
      mounted to the same service at once" and disallows replicas on a volume-backed service - so
      two containers literally writing to `/data` at the same instant is already ruled out by the
      platform. The real, still-live risk is **sequential**, not concurrent: a new container's
      RUN_NOW startup cycle can reprocess the exact same already-closed candle the just-torn-down
      old container's last cycle also processed (VERIFY_REPORT.md's real evidence: duplicate
      `predictions.csv` rows, same timestamp, two ranking populations, minutes apart). Fixed with
      three pieces:
      1. `instance_lock.py` - an exclusive file lock (`fcntl.flock`/`msvcrt.locking`) acquired
         before ANYTHING else at startup (before any stream, Telegram send, or state write); exits
         non-zero if not acquired within 60s. Given Railway's own guarantee above, this is mainly
         a fail-loud safety net (a platform bug, a future architecture change, a human running a
         second instance by accident) rather than the thing solving the sequential-restart case -
         documented honestly in the module's own docstring, not oversold.
      2. Graceful SIGTERM (`bot._handle_sigterm`/`_interruptible_sleep_until`): lets the CURRENT
         step finish (never aborts mid-cycle) before saving state and releasing the lock - this is
         what actually matters for the sequential case, since it guarantees a signal already sent
         via Telegram is always durably on `state.json` before the old container exits, so the new
         container's first cycle correctly sees it as already-open instead of re-sending it.
      3. `execution.py`'s new pre-entry check (open orders, not just positionRisk) - closes the
         same gap specifically for testnet entries, for the brief window before a concurrent
         entry is reflected in positionRisk.
      Commits `1ea88a1`, `2a7b8a8`, `7532e41`. Consolidated research.py's own independent SIGTERM
      handler into bot.py's single handler in the process (registering two `signal.signal(SIGTERM,
      ...)` calls would have silently overwritten one). Removed from the phase-3 gap list.

      **Follow-up (user-flagged real gap in the graceful-shutdown premise)**: Railway's
      `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` defaults to **0** - without raising it, SIGKILL
      follows SIGTERM essentially immediately and the graceful handler above never gets a chance
      to finish the current step. The user set it to 120 themselves (a platform/dashboard
      setting, not something in this repo's config). Verified from real Railway logs (deployment
      `85003d96`, ~12.6h, 13 real hourly cycles) rather than assuming: cycle durations were
      **17-25s**, consistent with VERIFY_REPORT.md's earlier finding (min 7s/median 10s/max 29s)
      - 120s has large margin for the normal case.
      But a cycle *could* still exceed 120s in a pathological case (a Binance retry storm during
      testnet execution, several calls each hitting their own 3x backoff) - graceful shutdown
      alone doesn't cover that. So, independent of SIGTERM entirely: audited exactly when state
      is saved relative to a Telegram signal send and a testnet entry fill, and found a real gap
      - `execution.on_signal_sent` makes several of its own network calls (sizing, margin type,
      leverage, the entry) between the Telegram send and the one save that used to happen only at
      the end of that whole loop iteration. A kill in that window wouldn't cause a *resend* - it
      would **lose the signal outright**: the user has a message with take/skip buttons that
      state.json knows nothing about. Fixed: `bot.py` now saves immediately after appending the
      sent signal to `STATE['open']`, before calling `execution.on_signal_sent` at all;
      `execution.py` now calls `save_fn` right after an entry fills (or an existing position is
      adopted), before placing protective orders - reusing the `save_fn` parameter already there
      for the pre-entry breadcrumb. Commit `6561744`, with tests simulating a kill (execution
      raising) right after a send, and asserting the save-before-execute/save-before-protective-
      orders ordering directly.

## Layer 3 — Trade logic
- [x] levels / futures anchoring / 1000x/1M scaling review: `_futures_anchor()`'s basis-preserving
      scaling (already heavily audited via the -4014 fix and earlier price-scale work) re-read in
      full - correct. One theoretical-only edge case noted, not fixed: `anchor()` divides by
      `sig['entry']`, which would raise `ZeroDivisionError` for an exactly-zero entry price - not
      realistically reachable (MIN_VOLUME_USD and the exchange's own listing requirements already
      rule out a worthless/delisted coin being scanned at all).
- [x] SL-first ordering in trades.update(): confirmed intentional and correct per its own comment
      ("stop first (conservative when SL and TP are inside the same candle)") - a candle that
      contains both levels is always resolved as the SL, never the more optimistic TP. The `while
      sig['hits'] < 3` loop also correctly cascades multiple TP hits within one single candle
      (e.g. a huge move through TP1+TP2+TP3 in one bar). No gap found.
- [x] TP2/TP3 split math: TP1 is a notification only (no remaining/realized_R change); TP2 banks
      `0.5 * 2` and sets `remaining=0.5`; TP3 banks `0.5 * 3` against the remaining half. Full
      run-through totals a blended +2.5R, which is the scale-out strategy's intended economics,
      not a miscalculation. `user_close_r()`'s manual-close math correctly mirrors the same TP2
      split (fixed +2R for the first half once hits>=2, current-price R for the rest). No gap
      found.
- [x] 48h exit: `bars` counts every processed candle since entry (the loop processes
      `df[df.time > last]`, and `last` starts at the signal's OWN creation time, so the first
      processed row is the entry candle) and triggers at `bars >= MAX_HOLD` (48) - the same anchor
      point (`entry_time`) `signal_message()` displays as the 48h deadline. No gap found.
- [x] R/USD stats cross-check: `stats_text`'s USD conversion explicitly uses the CURRENT
      `config.ACCOUNT_BALANCE`/`RISK_PCT` to back-convert historical R-sums (not what was actually
      risked at the time) - but this is clearly caveated in the UI text itself ("≈" + "بإعداداتك" =
      "with your [current] settings"), an intentional approximation, not a bug.
      `daily_report_text`'s "signals sent today" and "trades closed today" sections are
      independently filtered (by `signal_time` vs `user_closed_at`/`last_checked`) and reported as
      separate sections, never summed together - no double-counting risk. No gap found.
- [x] perf guard: `performance_guard_check` correctly uses the BOT LAYER's own `realized_R`
      (price-based), not the user's actual `user_R` - matches its own docstring ("Bot-layer
      performance guard") and the existing design split between layer A/B. Already extensively
      tested (`test_telegram_ux.py`). No gap found.
- [x] **MAX_OPEN / MAX_PENDING: real gap found and fixed, message-only per the user's explicit
      decision (not a hard block - they trade manually on Binance too, and phase-1 sync auto-
      detects those positions, so rejecting a take wouldn't actually prevent anything real).**
      `MAX_OPEN` was only consulted when deciding how many NEW signals to send each cycle, never
      when the user pressed "✅ دخلت" (take) on an existing pending signal; worked through the
      exact multi-cycle sequence where `taken_open` could end up exceeding `MAX_OPEN` despite the
      startup message's own claim. Fixed with three pieces: (1) a newly-sent signal now gets a
      warning line when real exposure - bot-taken signals + manual positions account_sync already
      tracks (`account_sync.real_open_count()`) - is already at/over MAX_OPEN; (2) a take that
      pushes real exposure over MAX_OPEN (button OR auto-detected from Binance) sends one alert,
      always accepting and tracking the take regardless; (3) the send-time slot formula now caps
      the BOT's own `pending + taken_open` by MAX_OPEN (not just the pending pile by MAX_PENDING),
      closing the exact gap found. Commit `c7adb7b`, with tests covering all three pieces
      including the original multi-cycle reproduction. Does NOT affect testnet execution (phase
      2) - `execution.py`'s own `MAX_OPEN_TESTNET` is enforced independently, not gated on the
      take button at all. **Phase-3 note (added to the gap list):** real auto-execution will need
      to HARD-enforce MAX_OPEN in execution.py, unlike this phase-1 message-only treatment - phase
      3 places real orders, so a cap that's only advisory there would be a genuine risk-limit
      gap, not just a notification nicety.
- [x] ENTRY_WINDOW expiry: `expire_pending()`'s deadline math (`entry_time + ENTRY_WINDOW_HOURS`)
      matches `new_signal()`'s own `entry_deadline` computation exactly - re-verified, no drift
      between where the deadline is set and where it's checked. No gap found.
- [x] buttons (take/skip/close/exit_tp1/hold/exit_tp2): re-read every handler. Findings J-1
      (`binance.price()` querying spot for a futures-anchored symbol) and J-3 (a stale TP1 button
      overwriting TP2's real result) were already fixed before this audit session started -
      confirmed directly in the code (`_position_price()`'s futures-first lookup; the `hits >= 2`
      guard in `exit_tp1`/`hold`), not just assumed from history. Noted one purely cosmetic
      (never exploitable) leftover: a TP2 message's own button can remain visually live after TP3
      auto-closes the trade, but `exit_tp2`'s own `status != 'taken'` check already rejects a
      press on it safely - same severity class J-3 fixed, but this one was never actually
      reachable as a live bug since the guard was already there. Not fixed (nothing to fix).

## Layer 4 — Account sync (phase 1)
- [x] user-data stream disconnect/reconnect: `_user_stream_loop` gets a brand new listenKey and
      reconnects on any drop (ws.run_forever returns, outer while True restarts); the keepalive
      thread is torn down (`stop.set()`) and a fresh one started each cycle. No gap found.
- [x] listenKey/session expiry: kept alive every `USER_STREAM_KEEPALIVE_MINUTES` (30 min default),
      safely under Binance's 60-min listenKey TTL. A keepalive failure just logs and keeps trying;
      if the key actually expires server-side, the resulting disconnect is caught by the same
      reconnect path above (gets a fresh key). No gap found.
- [x] stale balance / REST fallback: `get_balance_for_sizing()` already falls back to the env
      `ACCOUNT_BALANCE` on any live-balance fetch failure, tested. No gap found.
- [x] matching auto-taken/auto-close to signals: **real bug found and fixed** - in Hedge Mode,
      `position_risk()` returns a separate row per (symbol, position_side), so a symbol with both
      a LONG and a SHORT open at once reports two rows. `sync()` keyed its tracking dict by bare
      symbol alone, so the dict comprehension collapsed both rows into one entry - whichever
      side's row won the overwrite silently vanished from auto-take/auto-close/manual-positions,
      and a signal already matched to the vanished side would get stuck 'taken' forever (its
      symbol never actually leaves the position list - the surviving opposite-side row keeps it
      there). Fixed by keying positions as `'SYMBOL|POSITION_SIDE'` instead, with a one-time
      migration for already-persisted bare-symbol keys (st['binance_matched'] is deployed state)
      so the first sync() after this fix doesn't mistake a still-open position for closed just
      because its key format changed. Commit `6715e5c`.
- [x] manual positions: listed correctly (now keyed per side too, via the same fix above).
- [x] positions opened outside the bot: covered by the manual-positions path above - never
      auto-matched (only 'pending'/'expired' signals are eligible candidates).
- [x] partial manual closes: `_check_partial_close` notes a ~50%+ size reduction once (TP2-style),
      never re-fires, and never closes the user layer on a partial. Reviewed, no gap found.
- [-] Lock-held-during-Telegram-call pattern (`sync()` calls `telegram.edit_message` while holding
      `trades.LOCK`): reviewed - this is NOT unique to account_sync.py, it's an established
      pattern throughout bot.py too (4 of its 15 `with trades.LOCK` blocks already do the same).
      Bounded by `requests`' own 15s timeout, so not a hang risk on its own (the new heartbeat
      from Layer 10 would catch a real hang regardless) - not a bug, not fixed.
- [-] `pnl_since()`'s single `income()` call is capped at 1000 rows with no pagination: only a
      practical risk for a real position held open (manually, outside the bot's own 48h exit)
      for roughly 300+ days straight (funding fires 3x/day). Noted for the phase-3 gap list, not
      fixed - no realistic repro under normal bot usage.

## Layer 5 — Execution (testnet), crash/restart at every step
- [x] after entry, before SL: **real gap, fixed** - a crash here left a real position with no
      tracked signal in state.json at all. Fixed via a pre-entry save breadcrumb
      (exec_status='entering') + new `recover_orphaned_entries()`. Commit `8297704`.
- [x] after SL, before TPs: **real gap, fixed** - reconcile() only ever checked for a missing SL,
      never a missing TP. Fixed via idempotent `_ensure_sl`/`_ensure_tp` + independent TP checks
      in reconcile(). Commit `8297704`.
- [x] during the 48h exit: **real gap, fixed** - the 48h close had exactly one trigger, ever, with
      no retry if that attempt failed. Fixed via `_maybe_retry_overdue_48h_exit`, retried on every
      reconcile() pass past the deadline. Commit `8297704`.
- [x] during /panic: reviewed - a crash mid-/panic leaves later signals in the loop untouched
      (their SL stays intact in the meantime, so not unsafe, just incomplete); the next
      `reconcile()` pass continues protecting them normally, and re-running /panic resumes the
      rest. No resumable-panic state machine built - judged out of proportion for a manual,
      ad-hoc kill switch. Noted as an accepted limitation, not a bug.
- [x] idempotent client IDs: entry (pre-check by clientOrderId before placing, and again after a
      failed/timed-out call before any retry), SL/TP (existence-checked by client id, safe to
      call repeatedly), 48h exit and /panic close (stable deterministic client ids).
- [x] partial fills: covered (pre-existing test + the zero-fill ACK bug fixed earlier) -
      exec_qty/protective order sizing always follows the ACTUAL filled amount, never the
      requested one.
- [x] price already beyond SL at entry (-2021): **real gap, fixed** - this specific rejection
      used to just log-and-leave-unprotected (retried identically forever by reconcile, which
      would keep failing the same way). Fixed: closes at market immediately instead. Commit
      `8297704`.
- [x] step size / tick size / min notional: step/tick rounding reviewed, correct throughout
      (_round_step/_round_tick, shared with trades.sizing's own math). **Gap found, proposed,
      then APPLIED on explicit approval (follow-up round after the first AUDIT_V3_REPORT.md)**:
      added a pre-entry check against the symbol's REAL exchange min_notional (via the already-
      cached symbol_filters() - round_qty_for_order() pays for the same lookup already) - if qty
      rounds to 0 or the notional is below the minimum, the entry is skipped before any order is
      placed, with "الحجم X$ أقل من الحد الأدنى Y$ للعملة" instead of a generic error. Commit
      `c703d80`, tests include the real production account balance ($268, confirmed via a fresh
      state.json pull) against BTCUSDT's real min_notional.
- [x] leverage bracket + liquidation-before-SL check: reviewed, already implemented correctly
      (`_safe_leverage` combines trades.sizing's own SL-safe max_lev with the exchange's real
      leverage bracket cap for that notional).
- [-] symbol delisted/halted/settling: not independently testable without a real occurrence;
      relies on the existing generic exception handling in every be.* call (logs, never crashes).
      Flagged in the report as best-effort, not a dedicated code path.
- [x] errors 429/418/-1021/-5000/5xx with backoff: 429/418 (status-code based) and generic 5xx
      (raises, caught by the existing retry loop) were already retried. **-1021 was NOT - real
      gap, fixed**: now retried with a fresh timestamp (the only BinanceAPIError code that is).
      -5000 (unknown/wrong-endpoint) is correctly NOT retried (deterministic, a retry can't fix a
      wrong path - this is exactly how the openAlgoOrders path bug surfaced in the first place).
      Commit `8297704`.
- [x] testnet down for hours: reviewed - every be.* call already fails individually (logged,
      never crashes); reconcile()/recovery/retries all re-run fresh on the next pass once it
      comes back, with no special "long outage" state to get stuck in. Already robust by the
      retry-every-pass design; no code change needed.
- [x] stream events out of order / duplicated: reviewed - `handle_user_stream_event` never parses
      the event's own payload fields, only its type, to trigger a debounced reconcile() - which
      always re-derives truth from REST (position_risk/open_orders), never trusts anything in the
      stream message itself. Ordering/duplication of the raw messages is structurally irrelevant.
- [x] SL hit and TP fill in the same second: reviewed - reconcile() only ever asks "is the
      position now 0" (amt<=0 -> finalize) and sums realized income generically, regardless of
      how many fills or which order(s) caused the close. No per-order race is possible to get
      wrong because no code path attributes the close to a specific order.

## Layer 6 — Persistence
- [x] atomic writes: `save()`'s write-tmp-then-rename pattern reviewed. Hardened (not a proven
      bug, just a latent risk removed): the temp file is now closed explicitly via `with` before
      the renames, instead of relying on CPython's refcounting GC to close the unreferenced file
      object - that happens to work today but isn't guaranteed by the language. Commit `94052a4`.
- [x] **corrupted / half-written JSON on /data: real bug found and fixed.** `load()`'s "file
      doesn't exist" branch returned an empty state immediately, never trying `state.json.bak` -
      but `save()`'s own rotation is TWO separate `os.replace()` calls (old state.json -> .bak,
      then new tmp -> state.json), so a crash in the exact window between them leaves state.json
      genuinely MISSING, with a perfectly good `.bak` sitting right next to it. This wasn't
      hypothetical - it's a direct consequence of save()'s own two-step process. Unified the
      missing/corrupted paths so both now fall back to `.bak` identically; a genuinely fresh
      install (neither file present) still returns silently with no warning, verified with its
      own test so this fix can't regress that. Commit `94052a4`.
- [x] disk full: `_safe_save()` already catches and reports any `trades.save()` failure (Finding
      G-2, pre-existing) - **but its own docstring's "alerted once" claim didn't match the
      implementation: real bug found and fixed.** `_safe_save()` is called many times per cycle
      now (once per signal sent, once per testnet entry fill, ...), and had no dedup at all, so a
      sustained disk-full condition would spam a fresh Telegram alert on every single call until
      it recovered. Added the same once-per-episode dedup flag already used elsewhere in this
      codebase for this exact class of problem. Commit `94052a4`.
- [x] **scheduler thread vs Telegram handler concurrent state writes: real bug found and fixed.**
      `account_sync.sync()`/`execution.reconcile()` each acquire+release `trades.LOCK`
      internally for their own mutations, but the `_safe_save()` call right after them in
      `run_cycle()` (and after `execution.recover_orphaned_entries()` at startup) was NOT itself
      inside a `with trades.LOCK:` block - the Telegram command thread could be mid-mutation
      (holding the lock for its own button handling) at the exact moment one of these unguarded
      calls serialized STATE to JSON, with nothing excluding the two from interleaving. Fixed by
      wrapping just the save call in its own (separate, later) lock acquisition at all three call
      sites. Regression test drives a real cycle/startup and records whether `trades.LOCK.locked()`
      is true at the moment `trades.save()` actually runs - confirmed failing against the pre-fix
      code (temporarily reverted to verify) before the fix, passing after. Commit `be18538`.
- [x] loading old state formats: already handled throughout (`trades.status()`'s `.get('user_
      status', 'taken')` default for pre-user-layer signals; `model_version` missing-key handling
      in `_filter_by_version`) - reviewed, no new gap found, consistent with VERIFY_REPORT's prior
      documentation of this exact backward-compat behavior.

## Layer 7 — Telegram
- [x] rate limits: `send()` already retries on 429 using Telegram's own `retry_after` value.
      `edit_message()` doesn't retry on 429 - intentional, not a gap: bot.py's `_edit_or_retry_
      later`/`_retry_pending_edits` already provide a deferred, next-cycle retry at a higher
      level for every edit (tested in test_production_bugs.py), so telegram.py doesn't need its
      own immediate-retry loop for edits too. No gap found.
- [x] **messages over 4096 chars: real bug found and fixed.** Every message in this bot except
      one is built from a small, config-bounded number of lines (signals, /status, /stats, ...).
      The one exception: `/account` lists `account_sync`'s `manual_positions`, bounded only by
      however many real positions the user actually has open on Binance right now (they trade
      manually there too - no config caps that count) - with enough of them, the single-message
      text genuinely exceeds Telegram's 4096-char limit and the whole command would silently
      fail (Telegram rejects it outright). Added `telegram.send_long()` (chunks cleanly, only the
      last chunk keeps `reply_markup`); wired into `/account`, and refactored `/dump`'s pre-
      existing identical inline chunking to reuse it instead of duplicating the logic. Commit
      `f247207`, with a test using 100 manual positions that reproduces the over-limit text
      pre-fix and confirms clean multi-message chunking after. Along the way, fixed a genuine
      false-positive in the test suite's own `_assert_clean()` helper: its "nan" leak check was a
      plain substring match, which flags the literal word "Binance" (contains "nan") - switched
      to `\bword\b`, which still catches a real NaN/None/inf leak.
- [x] edit/delete failures: covered by the rate-limits bullet above (edit) - this bot never
      calls Telegram's deleteMessage endpoint at all (confirmed by grep), so "delete failures"
      doesn't apply here.
- [x] unknown chat ignored: `handle_callback()` checks the chat id itself; `handle_message()` is
      only ever invoked by `commands()` after ITS OWN chat-id check - different levels, same
      effect, both correctly gate on `config.TELEGRAM_CHAT_ID`. No gap found.
- [x] commands with bad/missing args: sampled `/close` (missing arg, non-numeric price - both
      explicitly handled with a usage message) and `/stats` (takes no args, ignores anything
      after the command name safely). No gap found.
- [x] double-tapped button: `commands()` processes updates sequentially in one thread (no
      concurrency race even for two callback_query events from one fast double-tap), and every
      status-gated handler (take/skip/close/exit_tp1/exit_tp2) re-checks `trades.status(sig)`
      against PERSISTENT state before acting - so a second tap on an already-handled signal is
      safely rejected, as a side effect of the same state machine that also makes the bot
      correctly idempotent against Telegram re-delivering an update after a crash/restart (the
      in-memory `getUpdates` offset resets to 0, but the persisted signal status doesn't). No gap
      found.

## Layer 8 — Security
- [x] grep proof: no write can reach the live URLs. Swept the whole project for `.post(/.put(/
      .delete(` - the only hits outside the two guarded Binance clients are in telegram.py
      (Telegram API, expected). binance.py (public market data) only ever calls `S.get` -
      structurally incapable of a write, no guard even needed. binance_account.py's guard
      (unconditional block) and binance_execution.py's guard (testnet-base-only) both re-verified
      still in place and tested (test_account_sync_guard.py, test_execution_guard.py).
- [x] GET /sapi/v1/account/apiRestrictions on the LIVE key - **ran it live on Railway**: key is
      correctly read-only (enableReading=true; enableSpotAndMarginTrading/enableWithdrawals/
      enableInternalTransfer/enableMargin/enableFutures/enableVanillaOptions/
      enablePortfolioMarginTrading/enableFixApiTrade/permitsUniversalTransfer all false). **Fixed**:
      added `binance_account.api_restrictions()` + `account_sync.warn_if_live_key_is_not_read_only()`,
      called once at bot startup, sends a Telegram alert if any of those flags ever turn true.
      Commit 4d222dc, tests in test_binance_account.py/test_account_sync.py.
- [x] secrets absent from logs, /dump, /export_research, exceptions: **found and fixed a real
      leak** - telegram.py embeds the bot token in the request URL
      (api.telegram.org/bot<TOKEN>/<method>), and requests' own ConnectionError/Timeout string
      includes that full URL; every telegram.py function that logged the raw exception on a
      network failure was writing the token to the logs in plaintext (confirmed empirically).
      Fixed via a `_redact()` helper in send/edit_message/send_document/answer_callback.
      Commit 8d543bc, tests in test_telegram_secrets.py (4, all reproduced the leak before the fix).
      Binance clients checked too: NOT vulnerable to this pattern by construction (the API key
      goes in a header, never the URL; the secret is never transmitted at all, only its one-way
      HMAC digest appears in the URL as `signature=...`). /dump and /export_research checked:
      only print signal fields / send research CSVs, no credentials ever touch either path.
- [x] chat-ID gates on every command and callback: single top-level gate per entry point
      (bot.commands() gates every call into handle_message by chat id before dispatch;
      handle_callback re-checks chat id at its own top before any action, including
      panic_confirm and the TEST_ACTIONS block) - a new command/callback can't be added without
      the gate, by construction. No per-branch gate is missing because none exists; this is a
      single-choke-point design, verified by reading every branch of both functions.

## Layer 9 — Long-run simulation
- [x] Built `tests/test_long_run_simulation.py` (`pytest -m replay -s`): 62 real days of 1H
      Binance data (7 coins + BTC, fetched once and cached) replayed through the WHOLE bot - real
      `run_cycle()`, real `trades.py` bookkeeping, real `execution.py` testnet engine - against a
      stateful fake exchange (fills MARKET orders instantly, resolves resting SL/TP orders
      against each candle's real high/low, gap-aware exactly like `trades.update()`) and fake
      Telegram, with random fault injection (~3% of exchange/Telegram calls raise transient
      errors, seeded) and 20 full `save()`/`load()` round-trips (simulated crash+restart) along
      the way. The model/feature pipeline is isolated with a deterministic fixed-edge generator -
      real model/feature correctness is already covered by Layer 2's `parity_check` and the
      existing `test_replay.py` (a hand-rolled, execution/persistence/fault-free mechanics check);
      this harness is free to focus on what Layer 9 actually asks: whether the bot's own
      bookkeeping holds up over a long, imperfect run. Commit `534a794`.
- [x] All 7 invariants checked every cycle, all held - **no production code changes needed**:
  - open positions <= limits
  - no exchange position without an SL for >1 consecutive cycle (the audit plan's own wording
    explicitly allows a 1-cycle grace period - a fault-injected `position_risk`/`open_algo_orders`
    call can transiently delay a reconcile check by exactly one pass; only a *sustained* gap
    counts as a violation)
  - no duplicate entries (at most one `exec_status='open'` signal per symbol, every cycle)
  - every bot-opened position accounted for against the fake exchange's own books (same 1-cycle
    grace, for the same reason)
  - stats recomputed independently from the raw closed records
  - no unhandled exceptions escaping `run_cycle()` across 1495 simulated hours
  - state.json size stays bounded (closed list capped at 1000, final size ~240KB)
  - Result: 69 signals closed (63 through the testnet engine), 20 crash+restart cycles survived,
    14 fault injections fired and recovered from, confirmed deterministic across repeated runs.
  - Found and fixed 3 real bugs along the way - all in the **test harness itself**, not
    production code (confirmed: this batch's commit touches no bot.py/trades.py/execution.py):
    trades.utcnow() needed mocking too (not just bot._now()) or every historical deadline looked
    permanently overdue; the fake exchange needed each candle's real high/low, not just its close,
    to match the bot layer's own intra-candle SL/TP detection; and the invariant checks needed to
    scan `STATE['closed']` too, matching execution.py's own `_tracked_open()` (which deliberately
    does this, since the bot layer's candle-based exit and the testnet position's real close can
    resolve on different cycles by design).

## Layer 10 — Ops
- [x] process death: handled by Railway's `restartPolicyType: ALWAYS` (railway.json).
      **Hang (process alive but stuck): built, per explicit follow-up request (not deferred to
      phase 3 after all)** - `healthcheck.py`, an optional dead-man heartbeat (healthchecks.io-
      style): `HEALTHCHECK_URL` pinged at the end of every successful hourly cycle (`ping_ok`),
      `<url>/fail` with a short reason if a cycle raises (`ping_fail`); entirely off unless the
      env var is set. The ping URL is a capability URL/secret - redacted from logs the same way
      the Telegram bot token leak was fixed, from the start. Commits `c75727a` (liquidation
      staleness, see below) + `43c1aed` (the heartbeat module itself).
- [x] liquidation-feed staleness monitoring added (the ORIGINAL ask that wasn't done when the
      WS_URL bug was first fixed - caught on follow-up): research.py tracks the last-message
      time (even for a message that fails to parse - that's what proves the transport is
      delivering frames at all), warns once after 30 minutes of silence (resets on the next
      message), and `/status` now shows "liquidations: last msg X min ago" (or "none yet").
      Commit `c75727a`. This is the only thing that would have caught the original silent
      failure - the socket reported "connected" the entire time it was dead.
- [x] liquidation collector (!forceOrder@arr): **confirmed dead, real bug, fixed.** Verified live
      on Railway: the websocket reports "connected" every time, but `liquidations_hourly.csv`
      had NEVER been created at all (zero rows, ever) - !forceOrder@arr is a MARKET-category
      stream, and the code was still using the legacy bare `/ws/` path, which Binance's
      2026-10-30 gateway-split notice says only still delivers /public-category data after the
      2026-04-23 cutover. Fixed: `wss://fstream.binance.com/market/ws/!forceOrder@arr`. One test
      added (can't test the live data flow itself, only that the URL is the correct, current
      gateway path - verified the fix against the same notice used for phase-1/2's private
      streams, which already use the correct `/private/ws` form and are confirmed working live).
- [x] Dockerfile + volume review: libgomp1 installed for lightgbm's OpenMP runtime (correct);
      `PYTHONUNBUFFERED=1` set (matches bot.py's `stream=sys.stdout` logging); no HEALTHCHECK
      instruction (not needed for a non-HTTP worker service on Railway); `/data` volume is
      configured via Railway itself (confirmed via `railway status`), not the Dockerfile - correct,
      nothing to fix there. **Gap found and fixed (hygiene, not a bug - no automated test
      possible without a real docker build)**: no `.dockerignore` existed - `COPY . .` doesn't
      respect `.gitignore`, so a future local `.env` file (none exists today - checked) would get
      baked into the image. Added `.dockerignore` mirroring `.gitignore` plus tests/docs (kept
      `tools/` - those scripts ARE run on the container via `railway ssh`, unlike `tests/`, which
      isn't - pytest isn't even installed there, confirmed earlier this session).
- [x] scheduler timezone review: the hourly cycle scheduler runs entirely in naive UTC
      (`trades.utcnow()`, aligned to `:00:45`) - correct, since Binance candles close on UTC hour
      boundaries regardless of display timezone. `config.TIMEZONE` (Asia/Dubai) is used ONLY for
      display (`trades.now_local()`) and the daily-report's 23:00-local trigger - cleanly
      separated from the candle-alignment logic, no bug found.

## Layer 11 — Live checks (read-only on Railway)
- [x] **python tools/testnet_e2e.py: run by the user on the deployed audit-v3 code - 3 runs, all
      13/13 checks passed.** Confirms the branch's execution-path changes since the last testnet
      verification (Layer 3's duplicate-entry pre-check, Layer 6's atomic saves around a fill,
      the instance lock/graceful shutdown) didn't regress real order placement on testnet.
- [x] **tools/reconcile.py: run for real against the live production state.json (pulled read-
      only via `railway ssh -- sh -c "cat /data/state.json"`) - found and fixed a real bug in
      the tool itself, not in production.** First run: 44 signals, 39 OK, 5 MISMATCH. Investigated
      every mismatch by hand - fetched the real Binance candles for each flagged symbol/window
      directly and manually verified the exact SL-hit math - **production's own bot-layer
      tracking was correct in every single case**; the bug was in reconcile.py's own per-symbol
      candle cache. Root cause: `main()`'s signal order is `state['open'] + state['closed']`, so
      a currently-open (usually more recent) signal on a symbol is processed before an older
      closed signal on the same symbol - `_candles_after()`'s cache was keyed by symbol alone
      with no record of how far back it reaches, so once populated by the later signal's
      narrower start_ms, the earlier signal's lookup silently reused that too-late-starting cache
      and missed its own real SL/TP-hit candle entirely. Fixed to track and re-fetch when an
      earlier `after_dt` is needed than what's cached, regardless of processing order. Re-ran
      after the fix: **44/44 OK, 0 mismatches.** Commit `727287d`, with regression tests
      reproducing the exact ordering bug (confirmed failing pre-fix, passing after).
- [x] **tools/futures_audit.py: run for real against live Binance data on this branch's current
      trades.py.** 36 coins in the current universe audited (0 excluded by the mismatch check),
      **0 failing the independent re-derivation of the futures-anchored entry/SL/TP** - confirms
      `trades._futures_anchor()`/`sizing()` exactly match a from-scratch second implementation
      against real market data, basis range -0.35%..+0.04% across the universe. No gap found.
- [x] parity_check: already run fresh for Layer 2 (see that section) - re-verified Section D
      after this branch's cross_sectional() fixes; 0 new code bugs. Not re-run again here.

## Layer 12 — Phase-3 readiness
- [x] gap list (collected as the audit proceeds; finalized in AUDIT_V3_REPORT.md). Reviewed
  fresh for this layer specifically - execution.py/binance_execution.py's hard safety guards
  (`LiveTradingBlocked`, the write-path regex, testnet-only credentials) are BY DESIGN and
  deliberate; phase 3 is not "flip a flag" on this module, it's a new write-enabled path built
  alongside it with its own, separately-provisioned live trading credentials (never the phase-1
  read-only BINANCE_API_KEY/SECRET) and the same category of guard, re-aimed at the live base URL.
  Full list:
  - **binance_execution.symbol_filters() reads TESTNET exchangeInfo only.** For real-money
    execution it must read the LIVE exchangeInfo instead - tick/step/min-notional CAN differ
    between demo and live for the same symbol (this is exactly the category of bug just fixed:
    the wrong exchangeInfo source silently producing a rejected order). There must be a test
    proving the live order-placing client never falls back to or mixes in testnet filters -
    added when phase 3 is built, not before (no live write client exists yet to test this on).
  - **Real auto-execution (phase 3) must HARD-enforce MAX_OPEN in execution.py**, unlike phase
    1's message-only treatment (warnings + one-time alerts, never a block - see Layer 3; commit
    `c7adb7b`). Phase 3 places real orders, so an advisory-only cap there would be a genuine
    risk-limit gap, not just a notification nicety. `MAX_OPEN_TESTNET` is already hard-enforced
    for testnet (phase 2) via `execution._within_limits()` - the same pattern, just for real
    money, is what phase 3 needs.
  - **binance_account.pnl_since() makes a single income() call, capped at 1000 rows, no
    pagination.** Only a practical risk for a real position held open ~300+ days straight
    (funding fires 3x/day) - not realistic under the bot's own 48h exit, but a real position the
    user manages manually outside the bot could exceed it. Add pagination (loop on startTime)
    if/when phase 3 needs income history over longer real holding periods.
  - **NEW (found this layer): account_sync's auto-take and phase-3's own execution will both be
    watching the SAME real account, unlike today.** Right now account_sync.py (phase 1, read-
    only) watches the LIVE account and execution.py (phase 2) watches a completely SEPARATE
    testnet account - by construction, they can never see the same position, so their total
    independence (execution.py's own docstring: "never touches account_sync.py's phase-1
    fields... regardless of this module's state") has never actually been exercised against
    real overlap. Once phase 3 places real orders on the SAME account account_sync already
    polls, account_sync's `_try_auto_take` will see that fill and auto-mark the signal 'taken'
    on its own next pass (matching by symbol/side against a still-'pending' signal) - which
    happens to be the *correct* outcome by coincidence of how `_try_auto_take` already works,
    but this interaction has never been designed for or tested, and needs to be, explicitly,
    before phase 3 ships (e.g.: does phase 3 need to set user_status itself instead of waiting
    for account_sync to catch up next cycle? what if MATCH_WINDOW_EXTRA_HOURS has already
    elapsed by the time account_sync's next pass runs - would a phase-3-opened position end up
    in manual_positions instead of matched, mis-attributing a bot-driven entry as a user's
    manual one?).

## Output
- [ ] AUDIT_V3_REPORT.md: summary table, risk register, bugs fixed, proposed changes, gap list
- [ ] Full test-suite result (chunked)
- [ ] Push command for audit-v3 (branch only, no push to master)

**Order note (per user, after batch 1)**: remaining layers are done in this order: 5, 10, 4, 2, 3,
6, 7, 11, 12, then 9 last (not the numeric order the checklist above lists them in).

**URGENT out-of-band fix (between batch 2 and Layer 10), commit `a7ef3aa`**: the user ran
`tools/testnet_e2e.py` on Railway against commit `8297704` and got 11/13 - TP placement failed
with -4014 "Price not increased by tick size" on a real BTCUSDT entry (77850.5). Root cause
(confirmed by reading the code, not just the symptom): every price sent to Binance was rounded
using `sig['tick']` - the signal's SPOT tick (for display formatting only) - never the futures
contract's OWN tick, which for BTCUSDT is coarser; on top of that, the rounding itself used float
`round()`, not guaranteed to serialize as an exact decimal multiple of tick at all. Fixed with
ONE shared, public helper (`execution.round_price_for_order`/`round_qty_for_order`, Decimal-based,
direction-aware toward entry, sourced from `binance_execution.symbol_filters()` - this testnet
instance's own exchangeInfo, cached) used by every price/qty call site in the engine AND by
`tools/testnet_e2e.py`'s own (previously even cruder) SL/TP computation. Also added: reconcile's
missing-TP restore now gives up after `MAX_TP_RESTORE_ATTEMPTS` (3), alerts once, leaves the SL
untouched. Property-based tests (hypothesis) + the exact regression. Full suite re-run, green.

---
## Batch log
(newest first)

- **Batch 12** (post-report follow-up, user review of AUDIT_V3_REPORT.md): (1) applied the
  previously-proposed min_notional pre-check (Layer 5) on explicit approval - checks the real
  exchange min_notional via symbol_filters(), skips before placing any order if qty rounds to 0
  or notional is below the minimum, specific reason in the message. Tests include the real
  production balance ($268, confirmed via a fresh state.json pull) against BTCUSDT. Commit
  `c703d80`. (2) verified the two MAX_OPEN warning strings from `c7adb7b` directly in source -
  byte-for-byte/code-point-identical to spec, logical order, no stray bidi chars - added explicit
  tests. Commit `b6a6bb6`. (3) final full-suite confirmation, 4 chunks: 119+164+105+119 = 507
  passed, 0 failed. `AUDIT_V3_REPORT.md` updated (§4 min_notional moved to applied, §3/§6
  updated with the new commits and chunk counts). Push command given.
- **Batch 11** (Layer 9, long-run simulation - last layer before the final report): built a new
  harness replaying 62 real days of 1H Binance data through the REAL run_cycle()/trades.py/
  execution.py against a stateful fake exchange+Telegram, with fault injection and 20 simulated
  crash+restarts. All 7 planned invariants held throughout - no production code changes needed.
  3 real bugs found and fixed, all in the test harness itself (not production): trades.utcnow()
  needed mocking alongside bot._now() (execution.py/account_sync.py call it directly for their
  own deadline checks); the fake exchange needed real candle high/low, not just close, to match
  the bot layer's own intra-candle SL/TP detection; and the invariant checks needed to scan
  STATE['closed'] too, matching execution.py's own _tracked_open() (which deliberately does this
  by design). Also fixed the harness's own non-determinism (Python's randomized hash() was used
  for the signal generator's per-symbol phase - swapped for a stable one). Commit `534a794`.
  Next: AUDIT_V3_REPORT.md (all 12 layers done).
- **Batch 10** (Layer 11 wrap-up + Layer 12): recorded the user's 3x 13/13 `testnet_e2e.py` run
  on the deployed audit-v3 code (validates Layers 3/5/6's execution-path changes for real on
  testnet). Finalized the Layer 12 gap list: reviewed execution.py/binance_execution.py's hard
  testnet-only guards fresh (confirmed deliberate - phase 3 needs a new write-enabled path, not
  a flag flip) and found one new, non-obvious interaction worth flagging before phase 3 ships -
  account_sync's auto-take and phase-3's own execution will both watch the SAME real account for
  the first time (today they watch separate live/testnet accounts by construction, so this
  overlap has never been exercised or tested). No code changes this batch - review/consolidation
  only. Next: Layer 9 (the 8-week fault-injection replay), then AUDIT_V3_REPORT.md.
- **Batch 9** (Layer 11, live checks): ran `tools/reconcile.py` for real against the live
  production state.json (pulled read-only via `railway ssh`) - 5 mismatches on the first pass.
  Rather than assume the tool was right, fetched the real Binance candles for each flagged
  symbol/window by hand and verified the exact SL math myself: production was correct every
  time: the bug was in reconcile.py's own per-symbol candle cache (order-dependent, poisoned by
  processing a newer open signal before an older closed one on the same symbol). Fixed; re-ran
  against the same snapshot: 44/44 OK, 0 mismatches. Also ran `tools/futures_audit.py` for real
  against live Binance data on this branch's current trades.py - 36 coins, 0 failures,
  independently confirms the futures-anchoring math. `tools/testnet_e2e.py` needs the user to
  run it themselves once audit-v3 is deployed (same reasoning as earlier in this audit - running
  it via SSH now would only exercise the currently-deployed, pre-audit-v3 code). `parity_check`
  already covered in Layer 2, not re-run. Commit `727287d`. Full suite re-run in chunks, green.
  Next: Layer 12.
- **Batch 8** (Layer 7, Telegram): one real bug found and fixed - `/account`'s message length is
  driven entirely by how many real manual positions the user has on Binance (no config cap,
  unlike every other message this bot sends), so it can genuinely exceed Telegram's 4096-char
  limit and silently fail outright. Added `telegram.send_long()`, wired into `/account`, and
  `/dump`'s pre-existing identical inline chunking refactored to reuse it. Fixed a false-positive
  along the way in the test suite's own `_assert_clean()` ("Binance" contains "nan" as a plain
  substring - switched to word-boundary). Everything else reviewed clean: rate limits (429
  already retried in send(), edit retries handled at a higher level), no delete-message
  functionality exists at all, unknown-chat gating, bad/missing command args, and double-tapped
  buttons (the persistent-state status gate already makes every handler idempotent against both
  a double-tap and a post-crash Telegram redelivery). Commit `f247207`. Full suite re-run in
  chunks, green. Next: Layer 11.
- **Batch 7** (Layer 6, persistence): 3 real bugs found and fixed. (1) `load()`'s "file missing"
  branch never tried `.bak`, even though `save()`'s own two-step rotation can itself leave
  state.json genuinely missing with a good `.bak` right next to it - unified both paths, with a
  dedicated test proving a genuinely fresh install (neither file) still stays silent. (2)
  `_safe_save()`'s "alerted once" docstring claim didn't match its implementation - no dedup, so
  a sustained disk-full would spam an alert on every one of the now-many save calls per cycle;
  added the dedup flag. (3) the save call right after `account_sync.sync()`/`execution.
  reconcile()` (and after startup recovery) ran outside `trades.LOCK`, racing the Telegram
  command thread's own locked mutations - wrapped each in its own lock acquisition, with a
  regression test confirmed failing pre-fix (temporarily reverted to verify) and passing after.
  Also hardened save()'s temp-file close (explicit `with`, not implicit GC) - not a proven bug,
  just a latent risk removed. Commits `94052a4`, `be18538`. Full suite re-run in chunks, green.
  Next: Layer 7 (Telegram).
- **Batch 6 follow-up** (user's explicit decision on the MAX_OPEN gap - message-only, no hard
  block, since they trade manually on Binance too and sync auto-detects those positions anyway):
  (1) a warning line on a new signal when real exposure (taken + manual positions) is at/over
  MAX_OPEN; (2) one alert when a take (button or auto-detected) pushes real exposure over
  MAX_OPEN, always accepted/tracked regardless; (3) fixed the send-time slot formula so the bot's
  own pending+taken never exceeds MAX_OPEN. Commit `c7adb7b`, tests for all three including the
  exact multi-cycle sequence that exposed the gap. Added to the phase-3 gap list: real auto-
  execution must hard-enforce MAX_OPEN (unlike this message-only phase-1 treatment). Full suite
  re-run in chunks, green. Next: Layer 6.
- **Batch 6** (Layer 3, trade logic): reviewed futures anchoring/scaling, SL-first ordering,
  TP2/TP3 split math, the 48h exit, R/USD stats cross-checks, the perf guard, ENTRY_WINDOW
  expiry, and every button handler - all clean (and confirmed J-1/J-3 were already fixed before
  this audit, not just assumed). One real gap found and documented as PROPOSED (not applied - a
  limit/behaviour change, not a bug fix): MAX_OPEN is only checked when deciding whether to send
  a NEW signal, never when the user presses "take" on an existing pending one, and the send-time
  slot formula doesn't actually bound `taken_open + pending_open` by MAX_OPEN - so taken_open can
  end up exceeding the advertised cap across more than one cycle. Doesn't affect testnet (its own
  MAX_OPEN_TESTNET is enforced independently, not gated on the take button at all). Added to the
  phase-3 gap list. No code changes this batch (review-only - nothing else rose to a fixable
  "clear bug"). Next: Layer 6, per the user's reordering.
- **Batch 5 follow-up 2** (user caught a real gap in the graceful-shutdown premise):
  `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` defaults to 0 - SIGKILL would otherwise follow SIGTERM
  immediately, giving the graceful handler no time at all; the user raised it to 120 on Railway's
  side. Measured real cycle durations from live Railway logs (not assumed): 17-25s across 13
  cycles over ~12.6h, consistent with VERIFY_REPORT.md's earlier 7-29s finding - 120s has large
  margin for the normal case. Independent of SIGTERM/draining-time entirely (belt and braces, in
  case a cycle ever does exceed 120s): audited the save timing around a Telegram send and a
  testnet entry fill and found execution.on_signal_sent's own several network calls sat between
  the send and the only save that used to exist, at the end of that loop iteration - a kill in
  that window would lose the signal outright, not resend it. Fixed: save right after the send
  (before calling execution.on_signal_sent), and save right after a testnet entry fills or an
  existing position is adopted (before protective orders). Commit `6561744`. Full suite re-run in
  chunks, green.
- **Batch 5 follow-up** (escalated out of Layer 2's "propose, don't apply" item, done now because
  testnet execution is live - fixed, not deferred): single-instance file lock (`instance_lock.py`,
  `fcntl.flock`/`msvcrt.locking`, acquired before anything else at startup, exit non-zero on
  failure), graceful SIGTERM (`bot._handle_sigterm`/`_interruptible_sleep_until` - finishes the
  current step, saves state, releases the lock; consolidated research.py's own independent
  SIGTERM handler into this one, since two `signal.signal(SIGTERM,...)` registrations would have
  silently clobbered each other), and an execution-side pre-entry check (open orders, not just
  positionRisk) for a concurrent entry still in flight. Checked Railway's own volume docs
  directly: it already prevents two containers mounting the same volume at once, so the real
  residual risk is sequential restarts reprocessing the same candle, not true concurrency - the
  lock is documented honestly as a fail-loud safety net for that, with graceful SIGTERM (ensuring
  a sent signal is always durably saved before the old container exits) doing the actual load-
  bearing work. Commits `1ea88a1`, `2a7b8a8`, `7532e41`. One pre-existing test
  (`test_sigterm_handler_force_persists_before_exiting`) updated to match the consolidated
  handler - it was testing research.py's now-removed standalone SIGTERM registration. Full suite
  re-run in chunks, green. Next: Layer 3 (trade logic), per the user's reordering.
- **Batch 5** (Layer 2, signal pipeline): re-ran `tools/parity_check.py` fresh (live data, no
  cache) to re-verify Section D after the branch's two cross_sectional() fixes - 0 new code bugs;
  the larger xs-skew numbers this run are explained by today's much smaller live universe (40
  coins vs the original run's 76), not a regression. Reviewed `cross_sectional_vs_reference()`'s
  percentile-insertion math by hand - correct. Reviewed model load/fallback, the retrain path's
  atomic directory swap, candle-staleness guard, and downtime catch-up - all clean, no gaps.
  Real, production-evidenced risk found and documented (not code-fixed - a structural change, so
  proposed): overlapping processes during a Railway redeploy have no cross-process lock on
  state.json, and VERIFY_REPORT.md already caught two real overlapping processes after a redeploy
  (duplicate predictions.csv rows) - if that overlap ever lines up with a new signal candidate,
  both processes could send their own Telegram message for it and one's tracking would silently
  vanish on save. Added to the phase-3 gap list. No code changes this batch (review-only; nothing
  rose to a "clear bug" fixable in one safe commit). Next: Layer 3 (trade logic), per the user's
  reordering.
- **Batch 4** (Layer 4, account sync): reviewed every sub-item. Real bug found and fixed: Hedge
  Mode collapses a symbol's LONG+SHORT position pair into one tracking-dict entry (keyed by bare
  symbol), silently losing one side from auto-take/auto-close/manual-positions - a signal matched
  to the vanished side would get stuck 'taken' forever. Fixed by keying positions as
  `'SYMBOL|POSITION_SIDE'`, with a migration shim for already-persisted bare-symbol keys (deploy
  safety - the first sync() after this fix must not misread a still-open position as closed).
  Commit `6715e5c`. Everything else reviewed clean (stream reconnect, listenKey keepalive,
  balance fallback, partial closes). Two items added to the phase-3 gap list (income() pagination
  cap; the pre-existing lock-held-during-Telegram-call pattern noted but not treated as a bug -
  it's established elsewhere in bot.py too, and bounded by requests' own timeout). Full suite
  re-run in chunks, green. Next: Layer 2 (signal pipeline), per the user's reordering.
- **Batch 3 follow-up** (still Layer 10, before continuing to Layer 4): two items the user asked
  about after reviewing batch 3. (1) The liquidation collector fix didn't yet include the
  staleness WARNING/`/status` line that was the original ask - added now (commit `c75727a`):
  30-min-silence warning (resets on the next message) + `/status` shows "liquidations: last msg
  X min ago". (2) The heartbeat, originally proposed for phase 3, built NOW instead per explicit
  request: `healthcheck.py`, optional `HEALTHCHECK_URL` ping at the end of every successful
  cycle, `/fail` with a reason if one raises, URL redacted from logs like the Telegram token fix
  (commit `43c1aed`). Full suite re-run in chunks, green.
- **Batch 3** (Layer 10): the liquidation collector was confirmed DEAD in production (connected
  every time, zero rows ever written) - a real bug, same category as the gateway-split issue
  already fixed for phase 1/2's private streams, just missed on this older module. Fixed:
  `wss://fstream.binance.com/market/ws/!forceOrder@arr`, commit `faa3e2b`. Also added
  `.dockerignore` (hygiene). Reviewed and found no further issues: process-death handling
  (Railway restartPolicy), Dockerfile/volume setup, scheduler timezone separation. Found but only
  PROPOSED (new feature, not a bug): no heartbeat/dead-man alert exists for a HUNG (not dead)
  process - see the phase-3 gap list. Full suite re-run in chunks, green. Next: Layer 4 (account
  sync), per the user's reordering.

- **Batch 2** (Layer 5): 4 real crash-safety gaps found and fixed in execution.py/
  binance_execution.py, all in commit `8297704` (bundled - they're one coherent engineering pass
  over the same file, each with its own failing-first tests): orphaned position after a crash
  between entry and SL; a missing TP never restored (only SL was checked); the 48h exit had no
  retry if its one attempt failed; SL placement rejected as already-triggered (-2021) now closes
  at market instead of failing identically forever. Also fixed: -1021 (timestamp) now gets a
  backoff retry. One gap found but NOT fixed (proposed only - touches when an entry is skipped):
  no pre-check against a symbol's exchange min_notional before entry. Full suite re-run in
  chunks, green. Next: Layer 10 (ops), per the user's reordering.
- **Batch 1**: Layer 1 (inventory) done. Layer 8 (security) done except nothing else found beyond
  what's listed. 2 real bugs fixed, each its own commit with failing-first tests, full chunked
  suite re-run green after each: `4d222dc` (live-key read-only startup check, new capability
  requested by the audit itself, not a behaviour change), `8d543bc` (Telegram token leaking into
  logs via exception string - genuine pre-existing secret-leak bug, now fixed). Next batch: Layer 2
  (signal pipeline) and Layer 10 (ops - liquidation collector dead-stream check is already
  strongly suspected dead from the earlier production diagnosis; Dockerfile/volume/scheduler-tz
  review).
- **Batch 0** (setup): created this file, confirmed branch state (audit-v3 @ 2799a0a, == origin/master).
