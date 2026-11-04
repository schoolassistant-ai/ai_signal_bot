# Handoff — trades-plans branch, 2026-11-04

## Current state

- Branch: `trades-plans`
- Last commit: `3973d84` — "Correct the ownership-execution gate and fix two deeper real-money safety bugs it exposed"
- Working tree: clean (everything described below is committed)
- **Not pushed.** Do not push until the outstanding items below are resolved and the user says so. Push command when ready: `git push origin trades-plans:master` (run by the user, not by Claude).

## The 4 fixes in this session (chronological)

1. **Ownership-execution gate placement (correction of commit `c421bcd`).** The original fix wrongly
   gated *signal creation* on symbol ownership. Corrected per explicit feedback: the gate must only
   block the real testnet/live *execution* call, never the signal/Telegram message/bot-layer
   tracking. `bot.py`'s candidate loop now matches `origin/master` exactly again; ownership is
   checked only around the `execution.on_signal_sent` / `execution.live_on_signal_sent` calls via
   `_execution_blocked_by_ownership`, setting `exec_status`/`live_status = 'skipped_symbol_occupied'`
   with a reported reason line.

2. **Duplicate-order resurrection bug** (found via 10%-fault-rate stress run). `_ensure_tp`/
   `_ensure_sl`'s existence checks are "fail open" — if the check itself errors, they attempt to
   place anyway, trusting that Binance's own clientOrderId de-duplication (`-2010`, "Duplicate
   order sent") would safely reject a genuine duplicate. That rejection was never actually modeled
   anywhere (not in production code, not in the long-run simulation's `FakeExchange`), so a
   transient existence-check failure right after a leg had **already filled for real** silently
   resurrected it as a fresh order, able to fill a second time — over-committing past the real
   remaining position, in one case flipping it short. Fixed: added `ERR_DUPLICATE_ORDER = -2010`
   to `binance_execution.py`/`binance_live_execution.py`; `_ensure_tp`/`_ensure_sl` now treat that
   specific rejection as "already handled"; `FakeExchange.new_order`/`new_algo_order` now actually
   raise it for a reused client id, matching real Binance.

3. **Stale-`amt` 48h-retry bug** (found immediately after fixing #2, same stress run).
   `_reconcile_one` reads the position size once at the top of its pass, then calls
   `_ensure_protective_orders_present` — which can itself fully close the position for real (e.g.
   `_ensure_sl`'s `-2021` "trigger already passed" branch, via `_market_close_now`) — **before**
   calling `_maybe_retry_overdue_48h_exit` with that same now-stale size. Fixed: the 48h retry now
   re-fetches `position_risk` itself instead of trusting the caller's value.

4. **`_cancel_all_bot_orders` id-clearing precision.** From the original commit: only the client-id
   of a leg that was **actually still open** at cancellation time gets cleared/regenerated. A leg
   that had already filled for real keeps its id untouched (otherwise bug #2's pattern re-opens
   from this angle too).

New test file: `tests/test_duplicate_order_safety.py` (deterministic repros for #2 and #3,
including one driven through the real `FakeExchange`/`tick()` mechanics). Updated
`tests/test_execution.py`'s two `_maybe_retry_overdue_48h_exit` tests for the new re-fetch
contract (`position_risk` must now be mocked) plus a new "already flat" case.

## Verified so far

- Full suite in chunks: all green (includes the new/updated tests above).
- Long-run simulation at **normal fault rate (3%)**: passes cleanly, run twice, deterministic.
  Bot-layer signals closed: ~348–350 (vs. `origin/master`'s 317 on the same 62-day data —
  see "outstanding" below for why exact parity isn't the right bar anymore).

## Outstanding — do before pushing

1. **Re-run the 10%-fault-rate stress test and confirm it actually passes now.** It was run twice
   after fix #2 alone (still failed — that's what led to finding fix #3), and had **not yet been
   re-run after fix #3** when the host killed the process for system memory pressure (not a test
   failure — see `ScheduleWakeup`/background-task notification from that run). Re-run with:

   ```
   cd "C:\Users\ahmed\OneDrive\Desktop\ai_signal_bot\ai_signal_bot"
   ```
   Temporarily edit `tests/test_long_run_simulation.py`, in
   `test_long_run_simulation_with_fault_injection`: change `fake = FakeExchange(prices, fault_rate=0.03)`
   to `fault_rate=0.10` and `_patch_fake_telegram(monkeypatch, fault_rate=0.03, ...)` to `0.10`
   (two lines, both currently at `0.03` — committed state is the normal rate). Then:
   ```
   python -m pytest -m replay -s tests/test_long_run_simulation.py -q
   ```
   **Revert both lines back to `0.03` afterward** — the committed/default rate must stay at 3%;
   10% is a manual stress-only override, never meant to land in the committed test.
   User's explicit instruction: **do not change the grace window or the test's invariants to make
   it pass** — if it still fails, that's a real bug to find and fix, not a test to loosen.

2. **Signal-count side-by-side table vs. `origin/master`**, requested but not yet delivered. Needs:
   - `origin/master` baseline: already captured earlier this session (via the `tg-fixes` git
     worktree at `origin/master`'s tip, same 62-day cached data) — 55 fault injections, 317
     bot-layer closed, 272 testnet-closed, 85/85 live-executions closed. (Re-derive from this
     session's transcript if needed, or re-run against the worktree again — it should still be at
     `origin/master`'s tip under `.claude/worktrees/tg-fixes`.)
   - `trades-plans` normal-rate: captured above (348–350 bot-closed, 272 testnet-closed, ~17/115
     live-closed).
   - `trades-plans` stress-rate: pending item 1 above.
   - **Key point to explain to the user, not just a number**: exact parity with master is not
     achievable or meaningful anymore. Candidate *generation* is 100% deterministic (fixed-edge
     fake model keyed off cycle count + symbol hash, no RNG), so the symbol/cycle set offered a
     signal is identical to master's. But the actual *count sent* depends on how many `MAX_OPEN`/
     `MAX_PENDING` slots are free at any given time, which depends on how fast prior signals close
     — and that close-timing is exactly what these fixes changed (correctly). A branch that closes
     positions more correctly than master did will legitimately send a different number of total
     signals over the same 62 days. The +10%-ish difference (348 vs 317) is a sane, explainable
     consequence of real bug fixes, not a sign of a remaining defect — unlike the original ownership
     bug's blowout (148 vs 330, a 55% undershoot), which *was* a sign of one.

3. **Two questions from the user not yet fully answered in writing** (partially answered via the
   investigation but never written up as a clean final statement):
   - *"Why was a LINKUSDT signal alive for multiple weeks when MAX_HOLD=48h?"* — Answered in
     substance: `MAX_HOLD` only governs the **bot-layer's own candle-based R-bookkeeping**
     (`trades.py`'s `update()`), which fires its one terminal 'time' event and moves the signal to
     `STATE['closed']` right on schedule. It does **not** mean the real exchange position is closed
     — `exec_status`/`live_status` are a fully independent layer that only flips to `'closed'` when
     `position_risk` genuinely reports the position flat (see `execution.py`'s `_tracked_open`
     docstring: this independence is by design, not a bug). The signal stayed "alive" in the sense
     that mattered (`exec_status == 'open'`, still tracked by reconcile) because the REAL position
     never actually went flat — which was bugs #2 and #3 above: the reduceOnly retry kept getting
     silently defeated (over-committed/duplicated) rather than cleanly zeroing the position. With
     both fixed, this should no longer happen — confirm via the stress re-run in item 1.
   - *"Why didn't the SL watchdog force a close after 60s/3 attempts?"* — Answered: the dedicated
     SL watchdog (`execution.start_sl_watchdog`/`sl_watchdog_tick`, real cadence
     `SL_WATCHDOG_INTERVAL_SECONDS` = 10s in production) is **never started in the long-run
     simulation at all** — grep confirms zero references to it in `tests/test_long_run_simulation.py`.
     The simulation only exercises the hourly `reconcile()` path, so in-test, the *only* enforcement
     of `MAX_SL_RESTORE_ATTEMPTS`/`SL_PROTECTION_DEADLINE_SECONDS` (60s) is however many hourly
     cycles pass — meaning the simulation is systematically slower to escalate to a forced market
     close than production would be (in production, the watchdog ticks every 10s, so the 60-second
     deadline is reached within ~6 ticks regardless of the hourly cycle). This is a **test-fidelity
     gap worth flagging to the user**, not a bug in `execution.py` itself — the watchdog code path
     is simply untested by this particular harness. Worth asking the user whether to (a) leave it
     as documented-and-known, or (b) add a minimal watchdog-tick call into the simulation loop so
     this escalation path gets exercised too. Not yet decided — raise with the user before doing
     either.

## Re-running the simulations (exact commands)

Normal rate (committed/default — what CI-equivalent chunked runs use):
```
cd "C:\Users\ahmed\OneDrive\Desktop\ai_signal_bot\ai_signal_bot"
python -m pytest -m replay -s tests/test_long_run_simulation.py -q
```

Stress rate (10% — manual-only, requires the temporary 2-line edit described in item 1 above,
revert after):
```
cd "C:\Users\ahmed\OneDrive\Desktop\ai_signal_bot\ai_signal_bot"
python -m pytest -m replay -s tests/test_long_run_simulation.py -q
```

Both take several minutes (62 simulated days, hourly cycles) and can exceed the default 600s
foreground timeout — expect it to move to background automatically; wait for the completion
notification rather than polling.

## Reminders carried over from earlier in this session

- Test in chunks — never `pytest tests/` in one invocation (memory constraint on this machine).
- Push command is `git push origin trades-plans:master`, run by the **user** between :10 and :50
  past the hour — never by Claude.
- No `/loop`.
