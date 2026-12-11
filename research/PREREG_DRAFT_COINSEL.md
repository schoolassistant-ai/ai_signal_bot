# Cross-sectional coin selection: PRE-REGISTRATION (FROZEN 2026-12-11)

Written and frozen 2026-12-11 before any number of Test 0 or Stage A exists (Ahmed approved the draft: one composite each for X2 and X3; the IC t on 7-day blocks; pool = the
PIT-64 universe; Test 0 and Stage A in one job, no gating). Any change from here is a new version. (The file name keeps "DRAFT".) Report only; nothing here can reach the bot. Idea: keep S0 as the timing engine and test a separate layer that
chooses the coin.

## Shared definitions
- **Control:** F0x as in S0FEAT / the selection study (PIT universe + exclusion, S0 walk-forward, CURRENT plan, cap 5, label cost 0.0008). Window 0 / seed 7 is primary; the other
  windows and seeds 11 / 13 are reported.
- **Pool** at signal hour h and side: coins of the PIT universe that are eligible (features present, vol24 >= 5 M$), have a futures contract at h, and have a finished CURRENT-plan
  outcome. Everything about a coin at hour h uses data up to the close of h; entry is the next open.
- **R of a pool coin:** the CURRENT-plan R of a trade on that coin and side entered at h, simulated exactly like S0's (SL 2 ATR, same targets, 48 h exit, same cost), base and with
  the 0.03 R stop slippage. Funding is charged to neither side.

## Test 0: does S0 pick coins better than chance?
For each taken trade of the control: R_random = the mean R over 100 coins drawn without replacement from the pool of the same hour and side, excluding the chosen coin and coins the
book already holds at h (pool of 100 or fewer: all of it, so no randomness). **D = mean over trades of (R_S0 - R_random)**, t from day blocks (signal day, UTC), by half-year and side
(the t on 7-day blocks is printed beside it and decides nothing).
- **ATR-matched draw:** the same from coins whose ATR % is 0.8 to 1.25 times the chosen coin's; fewer than 10 such coins: the 10 nearest in log ATR %.

Reading, fixed now (base arm, plain draw):
| result | reading |
|---|---|
| D <= -0.03 and t <= -2 | S0's coin choice HURTS |
| \|D\| < 0.02 | S0's coin choice is NEUTRAL |
| D >= +0.03 and t >= 2 | S0 picks coins WELL |
| anything else | INCONCLUSIVE |
If the ATR-matched draw lands in a different row, the result is MIXED and no claim is made. Test 0 does not gate Stage A; it says how to read the earlier -0.066 R coin remainder
(S1RM1 decomposition), which compared a net-of-cost R with a gross market move.

## Stage A: signals
Each signal is one number per coin and hour, signed so that HIGHER = better for that side. Residual return = hourly return - beta x benchmark return, beta from the 720 hours ending
at h (at least 168).
| id | signal | long | short |
|---|---|---|---|
| X1 | R0 relative model: label (r - m) / ATR %, r = 24 h forward, m = pool mean; refit per fold on S0's features and recipe, purge >= 48 h | prediction | -prediction |
| X2 | residual momentum over 6 / 12 / 24 / 168 h, against BTC and against the equal-weight pool, each divided by its residual volatility x sqrt(H); composite = mean of the 8 within-hour ranks | momentum | -momentum |
| X3 | residual reversal over 1 / 3 / 6 / 24 h (BTC beta, vol-normalised); composite = mean of the 4 ranks | -residual return | +residual return |
| X4 | volume shock x residual return: ln(quote volume of the last 6 h / (6/168 x that of the 168 h before)) x the vol-normalised 6 h BTC residual | product | -product |
| X5 | funding / premium: mean of the ranks of the 24 h funding sum (S0FEAT timing rules) and the 24 h mean premium index | -rank | +rank |

## Primary pass, per signal and side (5 x 2 = 10 tests)
Hours: **S0-active hours of that side** (the control emitted at least one signal of that side), pool of at least 10. Outcome: side-relative R = coin R - pool mean R.
All of:
1. mean within-hour rank IC (Spearman, signal vs side-relative R) >= +0.02;
2. t of the IC on 7-day blocks >= 2.5 (the day-block t is reported too);
3. the IC has the same positive sign in >= 4 of 5 half-years;
4. mean R of the top 5 by the signal minus the pool mean >= +0.03 R (base and stressed);
5. Holm over the 10 tests, 0.025 one-sided.

**Reported, never part of the pass:** each X2 / X3 variant alone; IC against forward returns at 6 / 12 / 24 / 48 h; net spread of the top minus bottom quintile after costs; mean
side-relative R per decile; by half-year; the day-block t; coins per hour.

## Stop rule (fixed now)
If no signal x side passes, the coin-selection direction is CLOSED for holding periods of 1 to 48 h: no new signal variant, horizon or universe is tried on this data without a new
reason and Ahmed's decision. A pass is only a SCREEN: using it in the book is a separate prereg (Stage B), with the cap of 5 and the same gate rules, then a forward check. Stage B also
re-checks the signal on the wider live universe (this test ranks only the PIT-64).

## Checks before any number is read
Truncation tests (later candles, funding and signals removed: nothing earlier changes); X1 shuffled-target refit gives IC within 0 +- max(0.02, 3 x SE); Test 0 with the pool set
to the chosen coin alone gives D = 0.

## What was already looked at (earlier trials)
- R0 (2026-11-19) saw IC +0.059 / +0.075 for X1's label on a wider universe (about 171 coins) and an overlapping period: X1 is NOT blind.
- S1 was never tested (an in-sample gate left zero pairs); its score had IC +0.014 (t 3.3). S0's own margin ranks with IC +0.028 (P-series).
- S0FEAT added funding to the model (no evidence); X5 uses it as a ranking signal. The motivating decomposition and the 2026-12-10 reviews read looked-at data.

## Data
Candles, funding and premium index: public archive (funding already cached on the trainer). `metrics` (open interest, long / short ratios) is NOT used by X1-X5. Coverage checked
2026-12-11 by listing the archive: daily files current to 2026-12-09; on the 64-coin list, coins already listed at a half-year's start have a file on 97-98 % of its days; the share
of all coins x days rises from 52 % (2023H2) to 98 % (2026), the rest being coins not yet listed. The check used today's coins, not the PIT list with its ended pairs.
