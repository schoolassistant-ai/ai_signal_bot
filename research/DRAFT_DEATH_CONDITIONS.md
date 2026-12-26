# DRAFT - written death conditions for the live champion (Lane B, 2026-12-26)

STATUS: SKELETON. Not frozen, not a decision. The numbers come from ONE report-only run of `stoprules.py` (MONTHLY_STOPRULES, planned 2026-12-28/29, queue Q-033); every `[run]` below is filled from that run's report and nothing else. Every limit, rule and action here is Ahmed's decision; this draft changes no setting.

## What a "death condition" is here
A written, numeric condition decided BEFORE the next bad stretch, with its action, so that the decision in the bad stretch is not made on feelings. Three levels, each with its own action:

1. ALERT (a message, no action): the bot or the monthly report says the book looks weak.
2. PAUSE / MANUAL (the bot stops sending or auto-trading new signals; open positions keep their SL and exits): reversible, any time Ahmed decides.
3. RETIRE / ROLLBACK (the champion or the new model is replaced): only on a written condition below, never on a number looked at once.

## Candidate conditions (the rule text is fixed; the thresholds are picked from the run)
* Alert: mean R of the last 50 trades < -0.10 (rule b). False alert rate per year: [run]. Detection time when the true mean R is -0.10: [run].
* Today's rules, unchanged for comparison: PERF_GUARD (last 50 bot-layer signals < -0.15) and the live guard (last 100 live trades < -0.10 -> MANUAL). False stops per year: [run]. Detection: [run].
* Drawdown from peak: the level (-6 / -8 / -10 / -12 %) whose false-stop rate is acceptable to Ahmed and whose detection time at a true mean R of 0.00 and -0.10 is shortest: [run].
* Edge test: lower 95 % bound of the last 300 trades <= 0 (rule d), looked at once a day. False stops per year: [run]. Detection: [run].
* Retire = a written AND of two conditions (one fast, one slow) so that a single noisy number cannot retire the model: [pick from the run].

## Rollback table for a new model
n closed trades of the new model against its threshold on the mean R (one look, and any look from 20 trades): [run table]. The rollback rule: "roll back when the mean R of the first n trades is under the table value for that n" with a false rollback rate near 10 % at n = [pick].

## What the numbers cannot tell (print this with the decision)
* The book is the walk-forward book, not the live book: live trades differ by the live cap rule (Q-030), costs and funding (item 3 of the plan, later).
* One history of about two years of weeks; a regime it never contained cannot appear.
* "Edge gone" is the same book moved by a constant R per trade.
* Detection times are in the units of the run: days and trades.

## Open questions for Ahmed
* How many false alerts per year are acceptable (one? three?).
* Who may act on level 2 without asking (the bot's own guard, or Ahmed only)?
* Is a RETIRE ever automatic? (Recommendation: never; the bot only alerts, Ahmed decides.)
