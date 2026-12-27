# DRAFT - written death conditions for the live champion (Lane B, 2026-12-27)

STATUS: DRAFT FILLED FROM THE RUN, not frozen, not a decision. Numbers: the report-only MONTHLY_STOPRULES run of 2026-12-27 (trainer cf5e07c; book of 2314 CURRENT-plan trades, 730 days, mean +0.097 R, BASE; STRESS 0.03 R in brackets only where it differs). Every limit, rule and action here is Ahmed's decision; this draft changes no setting. The companion memo is research/MEMO_STOPRULES_20261227.md.

## What a "death condition" is here
A written, numeric condition decided BEFORE the next bad stretch, with its action, so the decision in the bad stretch is not made on feelings. Three levels: (1) ALERT: a message, no action; (2) PAUSE / MANUAL: the bot stops sending or auto-trading NEW signals, open positions keep their SL and exits, reversible by Ahmed any time; (3) RETIRE / ROLLBACK: the champion or the new model is replaced, only on a written condition below, never on a number looked at once.

## What the run says about each candidate (edge TRUE = +0.097 R; "false" = a firing while the edge is true)
| rule | firings a year | years with >= 1 | days paused a year | detects a true 0.00 within 30 / 90 days | median days at 0.00 / -0.10 |
|---|---|---|---|---|---|
| a1 PERF_GUARD (last 50 < -0.15 R) | 17.3 | 100 % | 83 | 85 % / 100 % | 9 / 8 |
| a2 live guard (last 100 < -0.10 R) | 11.0 | 99.9 % | 72 | 64 % / 93 % | 20 / 15 |
| b alert (last 50 < -0.10 R) | 19.3 | 100 % | 103 | 89 % / 100 % | 7 / 6 |
| d lb95 of last 300 <= 0 | 4.0 | 100 % | 325 | 98 % / 100 % | 1 / 1 |
| c closed-trade drawdown -8 %, risk 0.35 % | 4.7 | 99 % | 62 | 39 % / 88 % | 36 / 27 |
| c -10 %, 0.35 % | 2.9 | 96 % | 39 | 22 % / 73 % | 56 / 37 |
| c -12 %, 0.35 % | 1.9 | 87 % | 25 | 11 % / 56 % | 78 / 50 |
| c -12 %, 0.25 % | 0.7 | 55 % | 10 | 3 % / 30 % | 124 / 81 |

**Reading, from the numbers only.**
* The mean-R rules (a1, a2, b) cannot tell "edge gone" from "unlucky 50 trades": they fire in every year with a true edge, about as often as they detect a lost one. As an automatic PAUSE they cost about 34 R a year (15.6 pauses, 110 days, 2.2 R each, a1 + a2 together); as an ALERT they cost nothing but one message about every 3 weeks.
* d (lower bound of the last 300 trades <= 0) is true almost all the time at this edge size (SE 0.058 R): it says "the edge is not proven", not "the edge is gone". It is not a stop rule.
* The closed-trade drawdown rule c is the only one tied to money. It also fires in most years with a true edge (the book's drawdown from its running peak is -10 % or worse in 96 % of years at 0.35 %); its false rate falls fast with the level and with a lower risk, its detection of a lost edge is slow (a median of 56 to 78 days at -10 / -12 %).
* The real book over two years: a1 would have fired 32 times (190 days paused, first on day 28); the worst closed-trade drawdown was -21.7 % at 0.35 % [-23.6 %] and -16.0 % at 0.25 % [-17.4 %]; the worst rolling mean of 50 trades -0.80 R and of 100 trades -0.45 R.

## Proposed structure (for Ahmed to accept, change or reject)
1. **ALERT (no action):** a1 and a2 stay as MESSAGES (about 16 a year, 1.3 a month); the monthly report prints rule b and d beside them. Nobody acts on one alert.
2. **PAUSE / MANUAL, a person decides:** on a closed-trade drawdown of -10 % from the running peak at the live risk (0.35 %: expect about 3 firings a year in a true-edge year, so it is a "look now" level, not a retire level), or on two alerts (a1 and a2) within 14 days together with the drawdown at -8 %. The exact numbers are Ahmed's to pick; the table gives the false-firing price of each.
3. **RETIRE / ROLLBACK, never automatic:** only on a written AND of a fast and a slow condition so that one noisy number cannot do it, for example the drawdown at -12 % (risk 0.35 %) AND the lower 95 % bound of the last 300 trades below 0 for 30 consecutive days. That AND was NOT simulated in this run (the combinations printed are OR); it is listed for the next run.
4. **A new model (rollback table):** threshold on the mean R of its first n closed trades (one look): n 100: < -0.19 R catches 21 % of a zero-edge model and 37 % of a -0.10 model; n 300: < -0.06 R catches 32 % / 61 %; n 800: < -0.01 R catches 48 % / 87 %, each with about 10 % false rollbacks. A -0.10 R model needs n = 800 trades (about 242 days at 3.3 a day) to be caught 80 % of the time at one look; "any look" never reaches 80 % by n = 800. So a rollback inside the first months can only catch a big failure; a small loss of edge needs the monthly walk-forward comparison, not the live count.

## The equity stop and c2 (see the memo, section 1)
The 15 % EQUITY_STOP_PCT reads a fixed baseline, not the peak: in 730 days no setting came within 11 points of it (worst equity vs the start -2.2 % to -3.5 % at 0.25-0.35 %), while the drawdown from the peak was -16.3 % / -22.1 % (c2 off, 0.25 / 0.35 %) and -13.1 % / -17.9 % (c2 on). Whether the stop should read the peak is a code decision for Ahmed and Lane A.

## What the numbers cannot tell (print this with the decision)
* The book is the walk-forward book, not the live book: the live cap rule (Q-030), costs and funding differ (funding in the simulation is built, not yet in this book).
* One history of about two years of weeks; a regime it never contained cannot appear. "Edge gone" is the same book moved by a constant R per trade (or with the big winners cut: the cap scenario gives the same picture).
* The model pauses while a rule fires; the bot pauses until /resume, so real pauses depend on how fast Ahmed resumes.
* Detection times are in days at 3.17 trades a day (3.3 at the live rate) and in trades.

## Open questions for Ahmed
* How many false alerts a year are acceptable (a1 + a2 as alerts: 16; the drawdown at -10 %: 3)?
* Who may act on level 2 without asking (the bot's own guard, or Ahmed only)? Today a1 and a2 pause by themselves.
* Is a RETIRE ever automatic? Recommendation: never; the bot only alerts, Ahmed decides.
* Should the 15 % equity stop also read the peak, or should the baseline be reset after large gains?
