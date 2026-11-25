# Branch 1 design note: rm/A1-safety-f1-f2-f3 (HIGH tier)

Written 2026-11-24 BEFORE any code. Source: the full system audit of 2026-11-24 (findings F1, F2, F3). Ahmed approved the three fixes.
Rules that apply: new behaviour behind flags that default OFF; G2 fingerprints unchanged at defaults
(3 %: d036afa4f5e601be / 456f98fd3620e2e0 n=360; 10 %: 3cc746d95a48036b / adcc9fc8c0408498 n=361); local cheap gate, then ONE full matrix on the final
commit; safety-reviewer on the full diff. The SL is never removed or widened; nothing here touches risk settings.

## 1. F1 - a second, later flat read before `_finalize_close` cancels SL/TPs

Problem (execution.py:1879-1883, 2365): one per-symbol `position_risk` that returns [] or amt 0 is treated as flat; `_finalize_close` flips the status to
`closed` and cancels the SL/TPs with `known_flat=True` (no re-read). If that single read was wrong, a live position is left with no SL and no tracking
(the SL watchdog only watches status 'open'); only the orphan alert fires.

Design - ONE choke point, `_finalize_close`, which both callers (`_reconcile_one_inner`, `flat_check_tick`) already use:
- Flag `FINALIZE_DOUBLE_FLAT` = off | testnet | live | both (default off, same `_mode` parser as FLAT_CHECK). Delay `FLAT_CONFIRM_DELAY_S` (default 2.5, floor 2.0).
- With the flag on, BEFORE the status flip: `_confirm_flat(sig, fsym, ctx)`: wait the delay (no lock held; the caller holds only the reconcile claim, max 30 s),
  then read BOTH the per-symbol position and the account-wide list. Flat only if both succeed and both show no position (symbol absent or amt 0).
  Any non-zero amount, or any failed read -> do nothing this pass (status stays 'open', SL/TPs untouched, `<p>_seen_amt` updated), log once, next pass retries.
- If the second read shows the position: log ERROR "first flat read was wrong", `health.record`, no cancel, no message spam (one alert per episode).
- Related hole, same flag: `_cancel_all_bot_orders` returns True when the open-orders pre-check itself FAILED (empty set -> nothing cancelled, "ran").
  With the flag on a failed listing returns False so the caller keeps the signal open and retries; a stale `closePosition` SL is never left behind silently.
- Cost: +2.5 s and 1 extra GET only on the rare flat path. No change to entry, SL placement, TP legs, or any open-position path.
- Tests: fake exchange returns [] once then the real position -> status stays open, SL/TPs not cancelled, no 'closed' message; both flat -> identical result to today
  (finalized once, one message); failed second read -> not finalized; flag off -> byte-identical behaviour (existing tests). Both engines.
  Sim: knob `SIM_DOUBLE_FLAT=1` (time.sleep patched to the sim clock) + one dispatch-only G2 leg like g2-flat-check; the default legs must keep their fingerprints.

## 2. F3 - `/stop_all` (alias `/panic_live`) that also covers entering signals and untracked bot positions

Today `panic` only walks `_tracked_open` = status 'open'. Missed: (a) 'entering' signals (entry sent, fill not confirmed), (b) a position the bot opened but
state no longer tracks. Manual positions stay untouched, always.

Design:
- Command rename: `/stop_all` is the main name, `/panic_live` stays as an alias, `/panic` stays testnet-only but its text says so and points to `/stop_all`.
  The rename itself is flag-free (same handler, same confirm button, same `_run_panic`).
- Flag `PANIC_EXTENDED` (default off). With it on, `live_panic` additionally:
  1. mode is already set to MANUAL first (existing `_run_panic`), so no new entry can start.
  2. 'entering' live signals: `_recover_entering_one` (existing: adopts and protects a real position, or settles a flat one by the T0.13 rules), then the normal
     `_close_flat_then_cancel`. An entry still in flight in this process is handled by the follow-up sweeps below; the entry path itself is NOT edited.
  3. untracked positions: one account-wide `position_risk`; a position is the bot's ONLY if it is not in `manual_positions`, not tracked, AND the symbol has an
     open order or algo order whose clientOrderId/clientAlgoId matches the bot id pattern `^[A-Z0-9]+-\d{10}(-|$)`. Those are closed through
     `_close_flat_then_cancel` (cancels only that prefix). A position with no bot-prefixed order is NEVER closed: it is listed in the reply as "not touched, check by hand".
  4. follow-up sweeps at +15 s and +45 s (reusing `_panic_followup`) catch an entry that was in flight; each reports only if it found something.
  5. the reply lists: closed, failed (SL/TPs left in place), untracked-not-touched.
- Tests: entering + position -> adopted then closed; entering + flat -> settled, nothing placed; untracked with bot orders -> closed; untracked without bot orders and a
  manual position -> untouched; a failed close keeps SL/TPs (T0.5); lock-busy path still works; flag off -> old behaviour exactly.

## 3. F2 - `/close SYMBOL` must not claim a close that did not happen

Problem (bot.py:2604-2630): `/close` closes only the signal-record (user layer) and replies "قفلت ... النتيجة +xR"; the real live position keeps running.

Design - flag `CLOSE_LIVE_COMMAND` = off | refuse | confirm (default off = today's behaviour):
- `refuse`: if the matched signal has `live_status` open/entering, reply "الصفقة دي حقيقية: القفل من هنا مش بيقفلها. استخدم /close SYM تاني بعد ما تفعّل التأكيد أو اقفلها من Binance / ‎/stop_all" and change nothing.
- `confirm`: reply with symbol, side, mark price, unrealised $, and buttons ✅ قفل / ❌. On tap (callback `close_live_confirm:<signal id>`, owner chat only), re-validate that the
  signal is still live-open, then run the standard path `execution._close_flat_then_cancel(sig, fsym, f"{id}-MANUAL", _LIVE_CTX)` without trades.LOCK (network).
  Only after it returns True (confirmed flat, orders cancelled) is the user layer closed (`_close_and_report`) and `live_close_reason='manual'` set; reconcile/flat-check then
  finalize with the real PnL from Binance. If the close is not confirmed: SL/TPs stay, the reply says so, the user layer is untouched.
- Signals with no live position (testnet-only, pending) keep today's behaviour in every mode.
- Small touch: `trades.classify_exit` gets a 'MANUAL' label for `close_reason == 'manual'` so the close message says "قفلتها يدوي" instead of a guessed TP/SL.
- Tests: refuse text; confirm button builds; stale confirm (already closed) -> no order; failed close keeps orders and does not touch the user layer; non-owner callback ignored.

## 4. Rollout and risks

- Merge via the daily train. After deploy, flags are switched on ONE AT A TIME in Railway by Ahmed (suggested order: CLOSE_LIVE_COMMAND=confirm, PANIC_EXTENDED=true,
  FINALIZE_DOUBLE_FLAT=live), each watched for a few cycles. `/flags` shows them (FEATURE_FLAGS gains the three names plus the flags the audit found missing).
- Residual risk accepted: with F1 on, a real close is announced about 3 s later; with PANIC_EXTENDED a position is closed only when the bot-prefix proof exists.
- Not in this branch: dashboard, help text, F5/F6 (branches 2 and 4).
- Verification plan: tools/cheap_gate.py (tell Ahmed "gate start" / "gate done", >= 3 GB free), one dispatch of the full matrix on the final commit,
  safety-reviewer on `git diff origin/master`. Nothing is pushed to master by me; the branch is pushed as rm/A1-safety-f1-f2-f3 only when Ahmed says so.
