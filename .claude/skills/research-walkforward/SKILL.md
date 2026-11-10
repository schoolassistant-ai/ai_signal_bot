---
name: research-walkforward
description: Checklist and report template for any Smart Bot task that claims a performance improvement (ROADMAP section 0.5) — walk-forward only, per-coin costs, pre-registered success criteria, paired comparison, half-year breakdown. Use for T1.1, T1.6, T2.x, T4.x research and before promoting any challenger.
---

# research-walkforward — ROADMAP 0.5 as a checklist

Heavy runs are local, chunked (per coin / per quarter), float32, results cached to disk so a memory kill loses one
chunk. Public Binance market-data endpoints only; no keys. Foreground only; no `/loop`.

## 0. Before running anything (write into PROGRESS.md, then do NOT change it)
- [ ] Hypothesis in one sentence, and the baseline it is compared with (current champion / current exit plan).
- [ ] Success criteria with numbers, e.g. "+0.02 R/trade vs champion, difference >= 2 SE, max drawdown not worse,
      holds in >= 4 of 5 half-years". Date-stamp them. Editing them after seeing results is forbidden; a changed
      criterion = a new experiment, reported as such.
- [ ] Data window, universe filter (volume tiers), refit cadence (quarterly/monthly), label definition, feature
      list, seeds, and the exact command to reproduce.
- [ ] Number of variants you will try (tuning many variants and reporting the best is forbidden; if >1 variant,
      keep a held-out final period that is touched once).

## 1. Method checks
- [ ] Walk-forward only: each model trained on data strictly before its test window; no row from the test window
      in training, scalers, thresholds (thr = percentile of TRAIN predictions only), or xs-rank populations.
- [ ] Features computed with the repo's live feature code; parity verified (G3); `no-lookahead-reviewer` run.
- [ ] Labels: horizon bars never leak across the train/test boundary (purge/embargo >= max hold, 48 bars).
- [ ] Costs per coin from the spread model (conservative 1.5x), taker fees both sides, the live exit-plan rules
      (SL 2 ATR, TP legs, 48h time exit), and exit cost for early exits.
- [ ] Portfolio simulation: cap 5 concurrent, risk 0.25% per trade, same ordering rules as the bot.
- [ ] Paired comparison on the SAME signals where possible (same entries, different exit/policy); otherwise state
      why unpaired.

## 2. Statistics to report (every table)
Mean R/trade with standard error · win % · profit factor · max drawdown (portfolio sim) · trades/month · average
cost in R · breakdown by half-year (>= 5 half-years if data allows) · long vs short split · number of coins.
Difference vs baseline: mean diff, SE of the paired diff, t = diff/SE. **|diff| < 2 SE = "no evidence"** — say
exactly that, do not describe it as an improvement.

## 3. Report template (research/RESULTS_<task>.md)
```
# <task> — <title>   (date, commit, command to reproduce)
Pre-registered criteria (copied verbatim from PROGRESS.md, timestamp):
Data / universe / refit / seeds:
| variant | trades | mean R | SE | win % | maxDD | R/trade vs baseline (diff, SE, t) |
Half-year breakdown (improvement holds in k of n):
Costs assumed (per tier, in R):
Reproduction vs reference numbers (tolerance): <number the roadmap quotes> vs <ours>
Verdict: criteria met / not met / ambiguous  -> if ambiguous or contradicting the plan: STOP, NEEDS DECISION
Caveats (look-ahead review result, survivorship, sample size, regime dependence):
```

## 4. Stop conditions
Result ambiguous, contradicts the plan, or the reproduction misses the roadmap's reference number by more than
the stated tolerance -> STOP with NEEDS DECISION; do not tune until it matches. A research winner never reaches
live except through T1.2 (challenger) -> T1.4 (promotion) with Ahmed's approval.
