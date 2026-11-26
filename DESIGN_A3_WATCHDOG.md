# Branch 3 design note: rm/A3-watchdog (LOW tier, read-only, flag default off) - PROPOSAL, no code yet

Written 2026-11-26. Ahmed's ask: a 5-minute heartbeat that lives OUTSIDE the bot process, plus an "every live position has an SL" check; propose the cheapest robust design first.

## 1. What is watched today, and what is not

| Failure | Caught today by | Gap |
|---|---|---|
| Process crashes | Railway restart policy (Always) | none |
| Process hangs (alive, stuck) | healthchecks.io ping after each hourly cycle (`healthcheck.ping_ok/ping_fail`, bot.py `_run_hourly_cycle`) | noticed only after about 1 h + the check's grace |
| A live position loses its SL | the bot's own SL watchdog thread (10 s) and the hourly reconcile | both live INSIDE the process: if the process is hung or the logic is wrong, nobody else looks |
| Binance key revoked / IP changed / exchange unreachable from the bot | errors in the logs, an hourly degraded ping | slow, and no independent check of the account |

Important fact for the risk picture: the SL is a `closePosition` STOP_MARKET order that Binance itself holds. A dead or hung bot does NOT remove it. What a dead bot cannot do is restore an SL that vanished, run the 48 h exit, move TPs or alert. So the watchdog's job is to make "the bot is not looking" and "a position has no SL" visible within minutes, on a channel that does not depend on the bot.

## 2. Options

| | Option 1 (recommended): 5-min in-bot verifier + healthchecks.io schedule | Option 2: separate Railway cron service | Option 3: GitHub Actions schedule |
|---|---|---|---|
| Who looks at the exchange | a new thread inside the bot (read-only GETs) | a tiny second service with its own read-only key | a runner |
| Who raises the alarm | healthchecks.io, by silence or by `/fail`, through ITS OWN alert channel (not the bot's Telegram) | healthchecks.io or its own Telegram bot | same |
| Catches bot hang / crash loop / Railway outage | yes (the pings stop) | yes only if the bot also pings something; otherwise no | same |
| Catches "position without SL" | yes (direct exchange read) | yes (independent of the bot's code) | yes |
| Independent of the bot's code and process | the alarm is; the check is not | fully | fully |
| New moving parts | 1 thread, 1 env var (a second check URL) | a new service, a new API key, IP whitelist (needs its own static IP), a cron that cold-starts every 5 min | none, BUT runner IPs change so the key could not stay IP-restricted: rejected |
| Cost | 0 (the free tier of the check; I have not verified the current plan limits, Ahmed checks on his account) | extra service + static IP (not priced by me) | free but unacceptable security |

Recommendation: Option 1 now. It meets "out-of-process heartbeat": the party that decides "the bot is dead" is healthchecks.io, outside Railway. A later Option 2 is an add-on only if Ahmed wants the SL check itself to be independent of the bot process; with SLs held by the exchange, I do not think it pays for its extra key and static IP today.

## 3. Option 1 design

New module `watchdog.py` (about 100 lines) + one daemon thread started next to the SL watchdog threads; flag `EXTERNAL_WATCHDOG` (default off) and env `WATCHDOG_URL` (a SECOND healthchecks.io check, secret like HEALTHCHECK_URL, never logged, redacted exactly as `healthcheck.py` does). The existing hourly check stays as it is.

Every `WATCHDOG_INTERVAL_S` (default 300) it runs ONE pass, read-only (GET only, through the guarded read-only account client, so a write verb raises by construction):
1. `positionRisk` account-wide (1 call) -> the non-zero positions.
2. For each position, `openAlgoOrders` for the symbol (1 call each; today at most 5 positions) -> is there a STOP_MARKET closePosition on the side that closes it?
3. Freshness of the bot's own loops: age of the last finished hourly cycle (in-memory timestamp, alarm above 75 min) and of the last SL watchdog tick (alarm above 120 s). A thread that is alive but stuck cannot fake these.
4. Verdict:
   - all positions have a stop, loops fresh -> GET `WATCHDOG_URL` (ok).
   - otherwise POST `<url>/fail` with a short reason: symbol names and the failed condition only, never a number that identifies the account.
   - exchange unreadable: POST `/fail` "cannot read the account" (that is itself an incident: key, IP, ban).
5. To avoid false alarms: a position younger than 3 minutes (the SL is being placed, `SL_PROTECTION_DEADLINE_SECONDS` is 60 s) is not judged yet; a symbol must lack a stop in TWO consecutive passes (10 min) before `/fail`, except "cannot read" after 2 consecutive failures too. Manual positions: judged like any other position (a position with no stop at all deserves a look), with `WATCHDOG_IGNORE_SYMBOLS` (names only) for positions Ahmed leaves unprotected on purpose.
6. The thread never places, cancels or edits anything and never takes `trades.LOCK` (it reads bot memory only through plain attribute reads of two timestamps). A failed pass is logged and the next one runs on schedule; an exception can never stop the thread.

healthchecks.io settings (Ahmed creates them, I never see the URL): schedule period 5 min, grace 10 min, alert channel of his choice that is not the bot's Telegram (the point is independence).

API cost: about 6 GETs per 5 minutes = about 72 per hour, weight a few units each; negligible against the limits and the existing 10 s watchdog.

## 4. What it does NOT do (honest limits)
- It cannot restore an SL (that stays the SL watchdog's job; this only says the SL is missing).
- If the whole of Railway or Binance is down, the alarm is "silence" or "cannot read": it tells you, it fixes nothing.
- It watches the account as Binance reports it; a wrong stop PRICE is not checked, only that a closing stop exists.

## 5. Tests and rollout
- Unit tests with a fake read-only client: all protected -> ok ping; one position without a stop for one pass -> still ok, second pass -> `/fail` naming the symbol; young position not judged; unreadable exchange -> `/fail` after two passes; stale cycle/tick timestamp -> `/fail`; ignored symbol; the URL never appears in a log line or an exception text; a write attempt through the client raises (the guard); the thread survives an exception; flag off -> no thread, no call.
- Local gate (LOW). A safety review anyway, because it adds a thread to the bot.
- Rollout: deploy with the flag off. Ahmed creates the check and sets `WATCHDOG_URL`, then `EXTERNAL_WATCHDOG=true`. Proof it works: the check turns green within 5 minutes with the current positions; a drill that never touches a live SL: stop the bot service for 15 minutes on a quiet moment and see the alert arrive on the independent channel (the exchange keeps the SLs meanwhile).

## 6. Decisions I need from Ahmed
1. Option 1 now (recommended), Option 2 later or never?
2. Which alert channel on healthchecks.io (it must not be the bot's own Telegram)?
3. Manual positions: alert on any position without a stop (my default), or only on bot positions?
