# Turn-on plan: LIVE_DAILY_PROVISIONAL_R, LIVE_RISK_RECONSTRUCT, TELEGRAM_ASYNC_LIVE
2026-12-07. Plan only: nothing is turned on until Ahmed decides. All three are on master since train 20261207 (A30/A31), default OFF, and each is a Railway Variable on the bot service (`ai_signal_bot`).

## How to switch any of them (the same for all three)
- **On:** Railway → service `ai_signal_bot` → Variables → add `<FLAG>=true` → Deploy. A variable change restarts ONLY the bot, so the trainer is not affected. Use the same window as a master push: between :10 and :50 past the hour, so the restart misses the hourly cycle.
- **Check that it took:** `/flags` lists `<FLAG> = true (env)`. If it still says `false (default)`, the variable did not reach the bot.
- **Rollback:** delete the variable (or set it to `false`) → Deploy → `/flags` shows `false (default)`. No code change and no master push.
- **One flag at a time,** at least 24 h apart, so any change in behaviour belongs to exactly one flag.

## 1. LIVE_RISK_RECONSTRUCT (B10). Suggested first: smallest effect
- **What changes live:** only in the two recovery paths, which are adopting an existing position at startup and recovering an 'entering' trade. It applies only to a trade whose `live_risk_usd` is MISSING, which normally means an older backup or a record from before the field existed. In that case it sets `live_risk_usd` from `balance_at_entry`; if that is also missing, from the Binance wallet balance right now. If neither can be read, it does nothing; it never falls back to the env `ACCOUNT_BALANCE`. It runs AFTER the protective orders are placed and never overwrites a value that exists. Effect: that trade's $→R conversion, and so its R in /stats, the rolling average and the daily limit, uses the right wallet instead of the env fallback.
- **Risk:** low. No order, SL or size changes. Worst case: the wallet NOW is higher than the wallet the trade was sized on (after a winning day). The risk figure is then slightly too large, so a loss shows as slightly fewer R, which loosens the daily-limit count by a few percent for that one trade.
- **Verify after turn-on:** most days nothing happens, because the field is normally present. When it fires, the log has one line: `<SYMBOL>: risk_reconstructed live_risk_usd=<x> (<source> <balance> x <pct>%)`, plus a health event `risk_reconstructed`. A warning `live_risk_usd is missing and the wallet balance is unreadable - not reconstructed` means it was skipped on purpose.
- **Rollback:** as above. A value already written stays in the state, and it is the correct one, so there is nothing to undo.

## 2. TELEGRAM_ASYNC_LIVE (item 8 + the 3 follow-ups of A31). Suggested second
- **What changes live:** today, every live-engine Telegram message (SL placed, TP fill, close, SL-restore alerts) is sent on the thread that produced it: the SL watchdog, a reconcile pass or the user stream. A slow or blocked Telegram therefore delays those safety threads by up to the send timeout per message. With the flag on, these messages go into a bounded queue (200) and ONE sender thread (`live-alerts`) delivers them, so the safety threads never wait for Telegram. Order of messages is kept. If the queue is full, a quiet message is dropped first, and a loud message is never dropped: it is sent synchronously instead. A close message Telegram refused keeps its "pending" marker, and the hourly re-send pass sends it again. The pass skips messages the queue still holds (for up to 900 s). At shutdown the bot waits up to 8 s for the queue to empty.
- **Risk:** low to medium, in message delivery only. Orders and the SL are untouched. Possible effects:
  - A message can arrive a few seconds later than today.
  - If the bot is killed hard (not a normal redeploy), messages still in the queue are lost. A lost close message is re-sent by the pending pass after restart. A lost SL or TP notice is not, but /status and /orders still show the truth.
  - The sender thread writes the close-message markers under `trades.LOCK` with a 3 s limit, then lock-free. Follow-up 1 makes this safe.
- **Verify after turn-on:**
  1. At the next live event, the Telegram message arrives as usual.
  2. `/sendlog` shows the row with ok = true.
  3. The logs have NO `queued alert send failed`, `live alert queue full` or `queued alert on_fail failed` lines.
  4. After a redeploy, no duplicate close message arrives. If one does, roll back and report it: that is the 900 s hold rule failing.
- **Rollback:** as above. At the restart the bot first flushes the queue (up to 8 s), and any close message still pending is re-sent by the normal pass.

## 3. LIVE_DAILY_PROVISIONAL_R (B9). Suggested last: it changes when the daily loss limit trips
- **What changes live:** today, a closed live trade counts toward `DAILY_LOSS_LIMIT_R` (3R, unchanged) only once its Binance income has resolved, which can take minutes to hours. Until then the day looks better than it is, and new entries can be allowed after a loss that has not been counted yet. With the flag on, such a trade counts at once with a PROVISIONAL R:
  - The value is the share-weighted R of its real exit fills, and an all-SL exit counts at least −1R.
  - Only a provisional LOSS counts: the value is capped at 0, so a provisional win never loosens the limit.
  - When the final figure arrives, it replaces the provisional one.
  - Used ONLY by the daily limit. The rolling average, /stats and the journal never see the provisional value.
- **Risk:** this makes the limit trip EARLIER: the right direction, but it is a change to a risk control, so it is Ahmed's decision. Possible effects:
  - On a bad day the "no new entries until 00:00 UTC" block can come a few trades sooner than today.
  - If the provisional value is too pessimistic (fees aside, it should not be), the block could come one trade too early.
  - It can never block LESS than today.
- **Verify after turn-on:**
  1. After the next live close, `/s` shows today's R including that trade right away, not only after the income resolves.
  2. When the final figure replaces a provisional one and they differ by more than 0.1R, the log has `<SYMBOL>: provisional R <p> differed from the final <f> by more than 0.1R`, plus a health event `provisional_r_diff`. A few of these in the first week are worth reading. Many of them would mean the fills-based value is off, so roll back.
  3. `/reconcile` (A32, once on) reports `PNL_PENDING` for trades still on an estimate after 2 h.
- **Rollback:** as above. The daily count goes back to final figures only; the `live_prov_checked` markers left on trades are harmless.

## Suggested order and checks
Day 0: RECONCILER_ENABLED (read-only) first, so `/reconcile` is there as an independent check. Day 1: LIVE_RISK_RECONSTRUCT. Day 2: TELEGRAM_ASYNC_LIVE (watch one redeploy). Day 3 or later: LIVE_DAILY_PROVISIONAL_R. None of these needs a code change or a master push, and none changes RISK_PCT, MAX_OPEN_LIVE, leverage, DAILY_LOSS_LIMIT_R or the equity stop.
