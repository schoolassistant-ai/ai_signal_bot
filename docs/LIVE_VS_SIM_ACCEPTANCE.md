# Live vs simulator: acceptance rule (written 2026-12-26 BEFORE running tools/live_vs_sim.py)

Source: the final January plan (Ahmed + overall Claude), item 3. Descriptive and read-only; nothing here changes a setting.

Input: the bot's closed live trades from the latest state (read-only copy), since 2026-11-09, run through `tools/live_vs_sim.py`.
LIVE = live_realized_R (after commissions and funding). SIM = the research simulator on the same signal and the CURRENT plan.

## Verdict

OK when ALL of these hold:
1. mean(LIVE - SIM) >= -0.05 R
2. costs <= 0.04 R per trade
3. median entry slippage <= 5 bp
4. exit-type agreement >= 85 %

EXECUTION DRAG when mean(LIVE - SIM) <= -0.10 R AND t <= -2: report to Ahmed (no change by Claude).

Anything between (mean between -0.10 and -0.05, or a failed number without the drag test) = INCONCLUSIVE: report the numbers and the n, no action.

## Rules for the run
- The thresholds above are fixed now. They are not tuned after seeing the numbers.
- Report n (trades matched), skipped trades and why, and the four numbers exactly as the tool prints them.
- A number the tool does not print (costs per trade, median entry slippage, exit-type agreement) is computed in a separate read-only step from the same rows and labelled as such.
- Small n is stated plainly; it is not a reason to move a threshold.
