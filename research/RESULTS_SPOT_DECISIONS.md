# RESULTS_SPOT_DECISIONS - the spot xs1 decision tables, rolling-start risk, funding, SL-to-entry variants, cap 5 vs 10, money caps and stability runs (2026-11-19 .. 2026-11-23)

Written 2026-11-24 by Lane B from Ahmed's JSON export of the research Telegram chat (`result.json`, sha256 `dee62d29295d517ac5be82ed1633616754de8e6383b08b5a7fb875381a277db4`, chat "research_models_bot", messages 2026-11-16 .. 2026-11-23). These outputs of the MONTHLY_REPORT_ONLY / dry runs were never committed; this file is the record.

## Decisions row (dated)
| Date | Decision (Ahmed; dates given by Ahmed 2026-11-24) |
|---|---|
| 2026-11-19 | RISK_PCT 1.0 % -> 0.35 % and exit plan TP1 -> TP2 (Railway); c2 (SAME_DIR_HALF_SIZE) stays testnet-only (live c2 off); fixed SL kept (no SL-to-entry). Evidence: research/RESULTS_SPOT_DECISIONS.md (spot decision tables, recorded 2026-11-24) |
| 2026-11-20 | MAX_OPEN back to 5 (cap 5 kept after the cap 5 vs cap 10 study in research/RESULTS_SPOT_DECISIONS.md) |
| 2026-11-23 | Exit plan TP2 -> CURRENT; /reset_baseline (equity baseline about 308 $). Evidence: the 2026-11-23 spot decision tables and the 8-window stability run (CURRENT best mean R in 16/16 cells) in research/RESULTS_SPOT_DECISIONS.md |

## How this file was made
Every block below is the text of the chat messages of one run, copied verbatim and in order (Telegram split each report into messages of at most 3500 characters; consecutive messages of one run are joined with a newline, nothing else is changed). Only the run headers (`### Run ...`) and this introduction are added. Nothing is re-computed. Not in the export: run durations / peak memory, the JSON result files, and anything the job printed only to the Railway log. The 2026-11-19 and 2026-11-20 runs used earlier code and data end dates (the walk-forward is anchored to the end date), so their numbers differ from the 2026-11-23 run; the 2026-11-23 run is the latest.


### Run 2026-11-19 09:50 UTC (chat message ids 2785..2785, 1 message(s))
```
monthly retrain WORSE / failed its gates - NOT published, files kept on the job volume. spot-20261118-xs1-ref-0c7f5423: n 2611 meanR +0.105 (SE 0.027), MTM maxDD -17.4%, recipe_ok fail (gates FAILED: d_sanity, half-years 5/5, vs reference None)
```

### Run 2026-11-19 10:43 UTC (chat message ids 2794..2794, 1 message(s))
```
REPORT ONLY (MONTHLY_REPORT_ONLY=true; no fit, no gates, nothing published): === T1.5 SPOT xs1-ref WALK-FORWARD REPORT ===
64 coins
train_q95 thresholds, purge>=48h, quarterly folds, vol24 >= 5M$ tier, portfolio cap 5, risk 0.25%/trade, label cost 0.0008
PORTFOLIO n=2611 meanR=+0.105 SE=0.027 win=43% PF=1.18 /mo=109.2 maxDD=-17.9% maxDD(MTM)=-17.4% return=+95% Calmar=5.439
by half: 2024H2: n=139 0.2604 | 2025H1: n=557 0.1466 | 2025H2: n=629 0.1057 | 2026H1: n=714 0.0199 | 2026H2: n=572 0.1303
long/short: long: n=1236 0.0898 | short: n=1375 0.1179
folds: 1: thrL 0.180 thrS 0.358 rate 0.0732 | 2: thrL 0.243 thrS 0.365 rate 0.0854 | 3: thrL 0.252 thrS 0.392 rate 0.1046 | 4: thrL 0.244 thrS 0.333 rate 0.0705 | 5: thrL 0.243 thrS 0.343 rate 0.1382 | 6: thrL 0.179 thrS 0.301 rate 0.0971 | 7: thrL 0.178 thrS 0.304 rate 0.1313 | 8: thrL 0.153 thrS 0.276 rate 0.1144
LIVE SETUP (descriptive, not a verdict): the walk-forward signals (vol24 >= 5M$) traded like the live bot: plan TP1, cap 5, one position per coin, label cost; 3807 trades (159.2/month), mean R +0.032 (SE 0.016), win 55 %, c2 halved 2071 of them
  risk 1% per trade, c2 on: return +101.6 %, maxDD realised -43.1 %, MTM maxDD -43.5 % (equity %; the bot's equity stop is 15 %)
  risk 1% per trade, c2 off: return +183.3 %, maxDD realised -53.6 %, MTM maxDD -54.3 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 on: return +21.6 %, maxDD realised -12.4 %, MTM maxDD -12.8 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 off: return +34.3 %, maxDD realised -16.0 %, MTM maxDD -16.4 % (equity %; the bot's equity stop is 15 %)
```

### Run 2026-11-19 14:01 UTC (chat message ids 2824..2826, 3 message(s))
```
REPORT ONLY (MONTHLY_REPORT_ONLY=true; no fit, no gates, nothing published): === T1.5 SPOT xs1-ref WALK-FORWARD REPORT ===
64 coins
train_q95 thresholds, purge>=48h, quarterly folds, vol24 >= 5M$ tier, portfolio cap 5, risk 0.25%/trade, label cost 0.0008
PORTFOLIO n=2611 meanR=+0.105 SE=0.027 win=43% PF=1.18 /mo=109.2 maxDD=-17.9% maxDD(MTM)=-17.4% return=+95% Calmar=5.439
by half: 2024H2: n=139 0.2604 | 2025H1: n=557 0.1466 | 2025H2: n=629 0.1057 | 2026H1: n=714 0.0199 | 2026H2: n=572 0.1303
long/short: long: n=1236 0.0898 | short: n=1375 0.1179
folds: 1: thrL 0.180 thrS 0.358 rate 0.0732 | 2: thrL 0.243 thrS 0.365 rate 0.0854 | 3: thrL 0.252 thrS 0.392 rate 0.1046 | 4: thrL 0.244 thrS 0.333 rate 0.0705 | 5: thrL 0.243 thrS 0.343 rate 0.1382 | 6: thrL 0.179 thrS 0.301 rate 0.0971 | 7: thrL 0.178 thrS 0.304 rate 0.1313 | 8: thrL 0.153 thrS 0.276 rate 0.1144
LIVE SETUP (descriptive, not a verdict): the walk-forward signals (vol24 >= 5M$) traded like the live bot: plan TP1, cap 5, one position per coin, label cost; 3807 trades (159.2/month), mean R +0.032 (SE 0.016), win 55 %, c2 halved 2071 of them
  risk 1% per trade, c2 on: return +101.6 %, maxDD realised -43.1 %, MTM maxDD -43.5 % (equity %; the bot's equity stop is 15 %)
  risk 1% per trade, c2 off: return +183.3 %, maxDD realised -53.6 %, MTM maxDD -54.3 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 on: return +21.6 %, maxDD realised -12.4 %, MTM maxDD -12.8 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 off: return +34.3 %, maxDD realised -16.0 %, MTM maxDD -16.4 % (equity %; the bot's equity stop is 15 %)
DECISION TABLE (descriptive, not a verdict) - the LIVE SPOT setup: the xs1 walk-forward signals (vol24 >= 5M$, 62768 signals), cap 5, one position per coin, label cost, plan legs without maker rebate. Per cell: compounded return | MTM maxDD in equity % (peak to trough) | worst equity vs the START | the date the bot's 15 % stop (equity below 85 % of the START baseline) would FIRST have fired | the date the drawdown from the PEAK first exceeded 15 %.
-- plan TP1: 3807 trades (159.2/month), mean R +0.032, c2 halves 2071 of them --
  TP1     c2 on  risk 0.25%: return    +21.6 % | MTM maxDD  -12.8 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first never
  TP1     c2 on  risk 0.35%: return    +31.0 % | MTM maxDD  -17.6 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-27
  TP1     c2 on  risk  0.5%: return    +45.9 % | MTM maxDD  -24.2 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP1     c2 on  risk 0.75%: return    +72.7 % | MTM maxDD  -34.3 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-05-31
  TP1     c2 on  risk    1%: return   +101.6 % | MTM maxDD  -43.5 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1     c2 off risk 0.25%: return    +34.3 % | MTM maxDD  -16.4 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-17
  TP1     c2 off risk 0.35%: return    +50.1 % | MTM maxDD  -22.4 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP1     c2 off risk  0.5%: return    +76.2 % | MTM maxDD  -30.9 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2025-06-07
TP1     c2 off risk 0.75%: return   +126.1 % | MTM maxDD  -43.4 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1     c2 off risk    1%: return   +183.3 % | MTM maxDD  -54.3 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: 2611 trades (109.2/month), mean R +0.079, c2 halves 1383 of them --
  TP2     c2 on  risk 0.25%: return    +37.4 % | MTM maxDD  -15.3 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-17
  TP2     c2 on  risk 0.35%: return    +55.4 % | MTM maxDD  -20.8 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-05
  TP2     c2 on  risk  0.5%: return    +86.5 % | MTM maxDD  -28.5 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-26
  TP2     c2 on  risk 0.75%: return   +150.1 % | MTM maxDD  -39.7 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2     c2 on  risk    1%: return   +231.7 % | MTM maxDD  -49.2 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2     c2 off risk 0.25%: return    +65.6 % | MTM maxDD  -17.7 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP2     c2 off risk 0.35%: return   +101.6 % | MTM maxDD  -24.0 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-28
  TP2     c2 off risk  0.5%: return   +169.0 % | MTM maxDD  -32.5 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2     c2 off risk 0.75%: return   +328.3 % | MTM maxDD  -44.9 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP2     c2 off risk    1%: return   +568.8 % | MTM maxDD  -55.1 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-15
-- plan TP3: 2255 trades (94.3/month), mean R +0.077, c2 halves 1173 of them --
  TP3     c2 on  risk 0.25%: return    +27.3 % | MTM maxDD  -14.3 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first never
  TP3     c2 on  risk 0.35%: return    +39.7 % | MTM maxDD  -19.6 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-03-02
  TP3     c2 on  risk  0.5%: return    +60.0 % | MTM maxDD  -26.8 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-26
  TP3     c2 on  risk 0.75%: return    +98.6 % | MTM maxDD  -37.7 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3     c2 on  risk    1%: return   +143.6 % | MTM maxDD  -47.0 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP3     c2 off risk 0.25%: return    +52.4 % | MTM maxDD  -16.0 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-13
  TP3     c2 off risk 0.35%: return    +79.4 % | MTM maxDD  -21.8 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-27
  TP3     c2 off risk  0.5%: return   +127.7 % | MTM maxDD  -29.9 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP3     c2 off risk 0.75%: return   +233.2 % | MTM maxDD  -42.0 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP3     c2 off risk    1%: return   +377.7 % | MTM maxDD  -52.3 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: 2255 trades (94.3/month), mean R +0.094, c2 halves 1173 of them --
  CURRENT c2 on  risk 0.25%: return    +36.5 % | MTM maxDD  -16.0 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-05-04
  CURRENT c2 on  risk 0.35%: return    +53.8 % | MTM maxDD  -21.7 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2025-12-27
  CURRENT c2 on  risk  0.5%: return    +83.0 % | MTM maxDD  -29.6 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-13
  CURRENT c2 on  risk 0.75%: return   +141.4 % | MTM maxDD  -41.3 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-03-28
  CURRENT c2 on  risk    1%: return   +213.1 % | MTM maxDD  -51.3 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-15
  CURRENT c2 off risk 0.25%: return    +67.7 % | MTM maxDD  -17.7 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-12
  CURRENT c2 off risk 0.35%: return   +104.7 % | MTM maxDD  -24.1 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2025-12-26
  CURRENT c2 off risk  0.5%: return   +173.5 % | MTM maxDD  -33.0 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2024-12-18
  CURRENT c2 off risk 0.75%: return   +333.3 % | MTM maxDD  -46.1 % | worst vs start   -3.6 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT c2 off risk    1%: return   +567.6 % | MTM maxDD  -57.0 % | worst vs start   -4.9 % | STOP first never | DD>15 % from peak first 2024-12-11
```

### Run 2026-11-19 15:52 UTC (chat message ids 2831..2842, 12 message(s))
```
REPORT ONLY (MONTHLY_REPORT_ONLY=true; no fit, no gates, nothing published): === T1.5 SPOT xs1-ref WALK-FORWARD REPORT ===
64 coins
train_q95 thresholds, purge>=48h, quarterly folds, vol24 >= 5M$ tier, portfolio cap 5, risk 0.25%/trade, label cost 0.0008
PORTFOLIO n=2611 meanR=+0.105 SE=0.027 win=43% PF=1.18 /mo=109.2 maxDD=-17.9% maxDD(MTM)=-17.4% return=+95% Calmar=5.439
by half: 2024H2: n=139 0.2604 | 2025H1: n=557 0.1466 | 2025H2: n=629 0.1057 | 2026H1: n=714 0.0199 | 2026H2: n=572 0.1303
long/short: long: n=1236 0.0898 | short: n=1375 0.1179
folds: 1: thrL 0.180 thrS 0.358 rate 0.0732 | 2: thrL 0.243 thrS 0.365 rate 0.0854 | 3: thrL 0.252 thrS 0.392 rate 0.1046 | 4: thrL 0.244 thrS 0.333 rate 0.0705 | 5: thrL 0.243 thrS 0.343 rate 0.1382 | 6: thrL 0.179 thrS 0.301 rate 0.0971 | 7: thrL 0.178 thrS 0.304 rate 0.1313 | 8: thrL 0.153 thrS 0.276 rate 0.1144
LIVE SETUP (descriptive, not a verdict): the walk-forward signals (vol24 >= 5M$) traded like the live bot: plan TP1, cap 5, one position per coin, label cost; 3807 trades (159.2/month), mean R +0.032 (SE 0.016), win 55 %, c2 halved 2071 of them
  risk 1% per trade, c2 on: return +101.6 %, maxDD realised -43.1 %, MTM maxDD -43.5 % (equity %; the bot's equity stop is 15 %)
  risk 1% per trade, c2 off: return +183.3 %, maxDD realised -53.6 %, MTM maxDD -54.3 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 on: return +21.6 %, maxDD realised -12.4 %, MTM maxDD -12.8 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 off: return +34.3 %, maxDD realised -16.0 %, MTM maxDD -16.4 % (equity %; the bot's equity stop is 15 %)
DECISION TABLE (descriptive, not a verdict) - the LIVE SPOT setup: the xs1 walk-forward signals (vol24 >= 5M$, 62768 signals), cap 5, one position per coin, label cost, plan legs without maker rebate. Per cell: compounded return | MTM maxDD in equity % (peak to trough) | worst equity vs the START | the date the bot's 15 % stop (equity below 85 % of the START baseline) would FIRST have fired | the date the drawdown from the PEAK first exceeded 15 %.
-- plan TP1: 3807 trades (159.2/month), mean R +0.032, c2 halves 2071 of them --
  TP1     c2 on  risk 0.25%: return    +21.6 % | MTM maxDD  -12.8 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first never
  TP1     c2 on  risk 0.35%: return    +31.0 % | MTM maxDD  -17.6 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-27
  TP1     c2 on  risk  0.5%: return    +45.9 % | MTM maxDD  -24.2 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP1     c2 on  risk 0.75%: return    +72.7 % | MTM maxDD  -34.3 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-05-31
  TP1     c2 on  risk    1%: return   +101.6 % | MTM maxDD  -43.5 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1     c2 off risk 0.25%: return    +34.3 % | MTM maxDD  -16.4 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-17
  TP1     c2 off risk 0.35%: return    +50.1 % | MTM maxDD  -22.4 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP1     c2 off risk  0.5%: return    +76.2 % | MTM maxDD  -30.9 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2025-06-07
TP1     c2 off risk 0.75%: return   +126.1 % | MTM maxDD  -43.4 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1     c2 off risk    1%: return   +183.3 % | MTM maxDD  -54.3 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: 2611 trades (109.2/month), mean R +0.079, c2 halves 1383 of them --
  TP2     c2 on  risk 0.25%: return    +37.4 % | MTM maxDD  -15.3 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-17
  TP2     c2 on  risk 0.35%: return    +55.4 % | MTM maxDD  -20.8 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-05
  TP2     c2 on  risk  0.5%: return    +86.5 % | MTM maxDD  -28.5 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-26
  TP2     c2 on  risk 0.75%: return   +150.1 % | MTM maxDD  -39.7 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2     c2 on  risk    1%: return   +231.7 % | MTM maxDD  -49.2 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2     c2 off risk 0.25%: return    +65.6 % | MTM maxDD  -17.7 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP2     c2 off risk 0.35%: return   +101.6 % | MTM maxDD  -24.0 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-28
  TP2     c2 off risk  0.5%: return   +169.0 % | MTM maxDD  -32.5 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2     c2 off risk 0.75%: return   +328.3 % | MTM maxDD  -44.9 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP2     c2 off risk    1%: return   +568.8 % | MTM maxDD  -55.1 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-15
-- plan TP3: 2255 trades (94.3/month), mean R +0.077, c2 halves 1173 of them --
  TP3     c2 on  risk 0.25%: return    +27.3 % | MTM maxDD  -14.3 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first never
  TP3     c2 on  risk 0.35%: return    +39.7 % | MTM maxDD  -19.6 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-03-02
  TP3     c2 on  risk  0.5%: return    +60.0 % | MTM maxDD  -26.8 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-26
  TP3     c2 on  risk 0.75%: return    +98.6 % | MTM maxDD  -37.7 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3     c2 on  risk    1%: return   +143.6 % | MTM maxDD  -47.0 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP3     c2 off risk 0.25%: return    +52.4 % | MTM maxDD  -16.0 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-13
  TP3     c2 off risk 0.35%: return    +79.4 % | MTM maxDD  -21.8 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-27
  TP3     c2 off risk  0.5%: return   +127.7 % | MTM maxDD  -29.9 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP3     c2 off risk 0.75%: return   +233.2 % | MTM maxDD  -42.0 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP3     c2 off risk    1%: return   +377.7 % | MTM maxDD  -52.3 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: 2255 trades (94.3/month), mean R +0.094, c2 halves 1173 of them --
  CURRENT c2 on  risk 0.25%: return    +36.5 % | MTM maxDD  -16.0 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-05-04
  CURRENT c2 on  risk 0.35%: return    +53.8 % | MTM maxDD  -21.7 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2025-12-27
  CURRENT c2 on  risk  0.5%: return    +83.0 % | MTM maxDD  -29.6 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-13
  CURRENT c2 on  risk 0.75%: return   +141.4 % | MTM maxDD  -41.3 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-03-28
  CURRENT c2 on  risk    1%: return   +213.1 % | MTM maxDD  -51.3 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-15
  CURRENT c2 off risk 0.25%: return    +67.7 % | MTM maxDD  -17.7 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-12
  CURRENT c2 off risk 0.35%: return   +104.7 % | MTM maxDD  -24.1 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2025-12-26
  CURRENT c2 off risk  0.5%: return   +173.5 % | MTM maxDD  -33.0 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2024-12-18
  CURRENT c2 off risk 0.75%: return   +333.3 % | MTM maxDD  -46.1 % | worst vs start   -3.6 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT c2 off risk    1%: return   +567.6 % | MTM maxDD  -57.0 % | worst vs start   -4.9 % | STOP first never | DD>15 % from peak first 2024-12-11
FUNDING (descriptive, report only): historical USD-M funding rates from the data.binance.vision monthly archive (no REST), charged to every trade by holding time and side (a long pays a positive rate, a short receives it), in R at the trade's own 1R; the full notional is charged for the whole hold (conservative for plans that close half early). 61 of 64 coins have a perpetual funding file; data until 2026-10-31; 91.8 % of the TP1 trades lie fully inside the covered period (the rest pay 0 for the missing weeks: understated for the newest trades).
-- plan TP1: mean funding cost +0.0005 R per trade (positive = a cost); mean R without funding +0.032, WITH funding +0.031 --
  TP1 +fund  c2 on  risk 0.25%          : return    +21.2 % | MTM maxDD  -12.9 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first never
  TP1 +fund  c2 on  risk 0.35%          : return    +30.4 % | MTM maxDD  -17.8 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-27
  TP1 +fund  c2 on  risk 0.5%           : return    +44.9 % | MTM maxDD  -24.7 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP1 +fund  c2 on  risk 0.75%          : return    +70.8 % | MTM maxDD  -35.2 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-05-31
  TP1 +fund  c2 on  risk 1%             : return    +98.8 % | MTM maxDD  -44.6 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP1 +fund  c2 off risk 0.25%          : return    +33.4 % | MTM maxDD  -17.0 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-17
  TP1 +fund  c2 off risk 0.35%          : return    +48.7 % | MTM maxDD  -23.2 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-06-21
TP1 +fund  c2 off risk 0.5%           : return    +73.8 % | MTM maxDD  -31.9 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP1 +fund  c2 off risk 0.75%          : return   +121.4 % | MTM maxDD  -44.6 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1 +fund  c2 off risk 1%             : return   +175.5 % | MTM maxDD  -55.4 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: mean funding cost +0.0011 R per trade (positive = a cost); mean R without funding +0.079, WITH funding +0.077 --
  TP2 +fund  c2 on  risk 0.25%          : return    +36.4 % | MTM maxDD  -15.5 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-16
  TP2 +fund  c2 on  risk 0.35%          : return    +54.0 % | MTM maxDD  -21.0 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-05
  TP2 +fund  c2 on  risk 0.5%           : return    +84.0 % | MTM maxDD  -28.7 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-26
  TP2 +fund  c2 on  risk 0.75%          : return   +145.2 % | MTM maxDD  -39.9 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2 +fund  c2 on  risk 1%             : return   +223.0 % | MTM maxDD  -49.5 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2 +fund  c2 off risk 0.25%          : return    +64.2 % | MTM maxDD  -17.8 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP2 +fund  c2 off risk 0.35%          : return    +99.1 % | MTM maxDD  -24.1 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-28
  TP2 +fund  c2 off risk 0.5%           : return   +164.3 % | MTM maxDD  -32.7 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2 +fund  c2 off risk 0.75%          : return   +317.2 % | MTM maxDD  -45.0 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP2 +fund  c2 off risk 1%             : return   +545.7 % | MTM maxDD  -55.3 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-15
-- plan TP3: mean funding cost +0.0016 R per trade (positive = a cost); mean R without funding +0.077, WITH funding +0.075 --
  TP3 +fund  c2 on  risk 0.25%          : return    +26.5 % | MTM maxDD  -14.6 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first never
  TP3 +fund  c2 on  risk 0.35%          : return    +38.5 % | MTM maxDD  -19.8 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-03-02
  TP3 +fund  c2 on  risk 0.5%           : return    +58.1 % | MTM maxDD  -27.2 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-26
  TP3 +fund  c2 on  risk 0.75%          : return    +95.2 % | MTM maxDD  -38.1 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3 +fund  c2 on  risk 1%             : return   +138.1 % | MTM maxDD  -47.5 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP3 +fund  c2 off risk 0.25%          : return    +51.2 % | MTM maxDD  -16.6 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-12
TP3 +fund  c2 off risk 0.35%          : return    +77.4 % | MTM maxDD  -22.6 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-27
  TP3 +fund  c2 off risk 0.5%           : return   +124.0 % | MTM maxDD  -30.9 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP3 +fund  c2 off risk 0.75%          : return   +225.1 % | MTM maxDD  -43.2 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP3 +fund  c2 off risk 1%             : return   +362.3 % | MTM maxDD  -53.6 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: mean funding cost +0.0016 R per trade (positive = a cost); mean R without funding +0.094, WITH funding +0.093 --
  CURRENT +fund c2 on  risk 0.25%       : return    +35.7 % | MTM maxDD  -16.1 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-05-04
  CURRENT +fund c2 on  risk 0.35%       : return    +52.5 % | MTM maxDD  -21.9 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2025-12-27
  CURRENT +fund c2 on  risk 0.5%        : return    +80.9 % | MTM maxDD  -29.9 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2025-12-13
  CURRENT +fund c2 on  risk 0.75%       : return   +137.3 % | MTM maxDD  -41.7 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-03-28
  CURRENT +fund c2 on  risk 1%          : return   +206.0 % | MTM maxDD  -51.7 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2024-12-15
  CURRENT +fund c2 off risk 0.25%       : return    +66.4 % | MTM maxDD  -18.3 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2026-03-12
  CURRENT +fund c2 off risk 0.35%       : return   +102.3 % | MTM maxDD  -24.9 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2025-12-26
  CURRENT +fund c2 off risk 0.5%        : return   +169.0 % | MTM maxDD  -34.0 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2024-12-18
  CURRENT +fund c2 off risk 0.75%       : return   +322.8 % | MTM maxDD  -47.2 % | worst vs start   -3.9 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT +fund c2 off risk 1%          : return   +546.2 % | MTM maxDD  -58.2 % | worst vs start   -5.3 % | STOP first never | DD>15 % from peak first 2024-12-11
ROLLING-START RISK (descriptive, report only): a fresh book (cap 5) from every WEEKLY start date in the walk-forward span (10920..28392 h); the equity (MTM) is followed 6 months forward and to the end of the span; the bot's stop = equity below 85 % of the START. Per cell: the share of starts where the stop fires, the minimum equity vs the start (median / worst over starts) and the final return (median / worst). No funding.
-- plan TP1: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP1     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.6 %, worst  -12.4 % | final return median    +2.3 %, worst    -9.5 %
  TP1     6 months forward         c2 on  risk 0.35%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -5.1 %, worst  -17.0 % | final return median    +3.1 %, worst   -13.2 %
TP1     6 months forward         c2 on  risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.2 %, worst  -23.5 % | final return median    +4.3 %, worst   -18.5 %
  TP1     6 months forward         c2 on  risk 1%             : stop fires in  50.0 % of 78 starts | min equity vs start median  -14.7 %, worst  -42.1 % | final return median    +7.2 %, worst   -34.5 %
  TP1     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.9 %, worst  -14.8 % | final return median    +5.3 %, worst   -11.1 %
  TP1     6 months forward         c2 off risk 0.35%          : stop fires in  11.5 % of 78 starts | min equity vs start median   -6.9 %, worst  -20.2 % | final return median    +7.3 %, worst   -15.3 %
  TP1     6 months forward         c2 off risk 0.5%           : stop fires in  28.2 % of 78 starts | min equity vs start median   -9.9 %, worst  -27.8 % | final return median   +10.2 %, worst   -21.4 %
  TP1     6 months forward         c2 off risk 1%             : stop fires in  60.3 % of 78 starts | min equity vs start median  -19.8 %, worst  -48.8 % | final return median   +18.8 %, worst   -39.8 %
  TP1     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.6 %, worst  -12.4 % | final return median   +11.3 %, worst    +1.6 %
  TP1     to the end of the span   c2 on  risk 0.35%          : stop fires in   2.9 % of 104 starts | min equity vs start median   -5.0 %, worst  -17.0 % | final return median   +15.9 %, worst    +2.0 %
  TP1     to the end of the span   c2 on  risk 0.5%           : stop fires in  18.3 % of 104 starts | min equity vs start median   -7.0 %, worst  -23.5 % | final return median   +23.2 %, worst    +2.4 %
  TP1     to the end of the span   c2 on  risk 1%             : stop fires in  50.0 % of 104 starts | min equity vs start median  -14.8 %, worst  -42.4 % | final return median   +48.3 %, worst    +1.7 %
  TP1     to the end of the span   c2 off risk 0.25%          : stop fires in   1.0 % of 104 starts | min equity vs start median   -4.9 %, worst  -16.0 % | final return median   +11.8 %, worst    -1.4 %
  TP1     to the end of the span   c2 off risk 0.35%          : stop fires in  15.4 % of 104 starts | min equity vs start median   -6.9 %, worst  -21.8 % | final return median   +16.7 %, worst    -2.3 %
  TP1     to the end of the span   c2 off risk 0.5%           : stop fires in  26.9 % of 104 starts | min equity vs start median   -9.8 %, worst  -30.1 % | final return median   +24.5 %, worst    -4.1 %
  TP1     to the end of the span   c2 off risk 1%             : stop fires in  62.5 % of 104 starts | min equity vs start median  -19.9 %, worst  -53.2 % | final return median   +50.4 %, worst   -12.8 %
-- plan TP2: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -2.8 %, worst  -14.8 % | final return median    +6.2 %, worst   -12.1 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -3.9 %, worst  -20.2 % | final return median    +8.6 %, worst   -16.6 %
TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  20.5 % of 78 starts | min equity vs start median   -5.6 %, worst  -27.6 % | final return median   +12.4 %, worst   -23.0 %
  TP2     6 months forward         c2 on  risk 1%             : stop fires in  39.7 % of 78 starts | min equity vs start median  -11.4 %, worst  -48.0 % | final return median   +24.8 %, worst   -41.5 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -3.5 %, worst  -17.2 % | final return median   +12.8 %, worst   -12.0 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in  15.4 % of 78 starts | min equity vs start median   -4.8 %, worst  -23.3 % | final return median   +18.3 %, worst   -16.5 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  24.4 % of 78 starts | min equity vs start median   -6.9 %, worst  -31.7 % | final return median   +26.8 %, worst   -22.9 %
  TP2     6 months forward         c2 off risk 1%             : stop fires in  43.6 % of 78 starts | min equity vs start median  -13.6 %, worst  -54.0 % | final return median   +58.1 %, worst   -41.8 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.6 %, worst  -14.8 % | final return median   +14.0 %, worst    +1.0 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   6.7 % of 104 starts | min equity vs start median   -3.6 %, worst  -20.2 % | final return median   +20.0 %, worst    +1.3 %
  TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.3 %, worst  -27.6 % | final return median   +29.4 %, worst    +1.4 %
  TP2     to the end of the span   c2 on  risk 1%             : stop fires in  35.6 % of 104 starts | min equity vs start median  -10.4 %, worst  -48.0 % | final return median   +65.1 %, worst    +0.3 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   2.9 % of 104 starts | min equity vs start median   -2.8 %, worst  -17.2 % | final return median   +20.2 %, worst    +4.6 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in  11.5 % of 104 starts | min equity vs start median   -4.0 %, worst  -23.3 % | final return median   +29.2 %, worst    +6.2 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  20.2 % of 104 starts | min equity vs start median   -5.7 %, worst  -31.7 % | final return median   +43.7 %, worst    +8.2 %
  TP2     to the end of the span   c2 off risk 1%             : stop fires in  38.5 % of 104 starts | min equity vs start median  -11.5 %, worst  -54.0 % | final return median  +101.7 %, worst   +12.0 %
-- plan TP3: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP3     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.0 %, worst  -14.2 % | final return median    +3.5 %, worst   -12.4 %
  TP3     6 months forward         c2 on  risk 0.35%          : stop fires in   7.7 % of 78 starts | min equity vs start median   -4.2 %, worst  -19.4 % | final return median    +4.9 %, worst   -17.0 %
TP3     6 months forward         c2 on  risk 0.5%           : stop fires in  19.2 % of 78 starts | min equity vs start median   -5.9 %, worst  -26.6 % | final return median    +6.8 %, worst   -23.5 %
  TP3     6 months forward         c2 on  risk 1%             : stop fires in  39.7 % of 78 starts | min equity vs start median  -11.6 %, worst  -46.8 % | final return median   +12.6 %, worst   -42.2 %
  TP3     6 months forward         c2 off risk 0.25%          : stop fires in   2.6 % of 78 starts | min equity vs start median   -3.9 %, worst  -15.5 % | final return median    +9.9 %, worst   -11.9 %
  TP3     6 months forward         c2 off risk 0.35%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -5.5 %, worst  -21.1 % | final return median   +13.9 %, worst   -16.4 %
  TP3     6 months forward         c2 off risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.7 %, worst  -28.9 % | final return median   +20.1 %, worst   -22.8 %
  TP3     6 months forward         c2 off risk 1%             : stop fires in  50.0 % of 78 starts | min equity vs start median  -15.2 %, worst  -50.4 % | final return median   +41.4 %, worst   -41.7 %
  TP3     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.4 %, worst  -14.2 % | final return median    +9.2 %, worst    -2.2 %
  TP3     to the end of the span   c2 on  risk 0.35%          : stop fires in   6.7 % of 104 starts | min equity vs start median   -4.8 %, worst  -19.4 % | final return median   +13.0 %, worst    -3.3 %
  TP3     to the end of the span   c2 on  risk 0.5%           : stop fires in  14.4 % of 104 starts | min equity vs start median   -7.0 %, worst  -26.6 % | final return median   +18.7 %, worst    -5.1 %
  TP3     to the end of the span   c2 on  risk 1%             : stop fires in  48.1 % of 104 starts | min equity vs start median  -14.7 %, worst  -46.8 % | final return median   +38.3 %, worst   -12.2 %
  TP3     to the end of the span   c2 off risk 0.25%          : stop fires in   1.9 % of 104 starts | min equity vs start median   -3.5 %, worst  -15.8 % | final return median   +16.3 %, worst    +1.5 %
  TP3     to the end of the span   c2 off risk 0.35%          : stop fires in   6.7 % of 104 starts | min equity vs start median   -5.0 %, worst  -21.5 % | final return median   +23.3 %, worst    +1.8 %
  TP3     to the end of the span   c2 off risk 0.5%           : stop fires in  17.3 % of 104 starts | min equity vs start median   -7.1 %, worst  -29.5 % | final return median   +34.4 %, worst    +1.9 %
  TP3     to the end of the span   c2 off risk 1%             : stop fires in  48.1 % of 104 starts | min equity vs start median  -14.1 %, worst  -51.8 % | final return median   +78.2 %, worst    -0.5 %
-- plan CURRENT: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  CURRENT 6 months forward         c2 on  risk 0.25%          : stop fires in   2.6 % of 78 starts | min equity vs start median   -3.2 %, worst  -15.7 % | final return median    +3.9 %, worst   -13.6 %
  CURRENT 6 months forward         c2 on  risk 0.35%          : stop fires in  10.3 % of 78 starts | min equity vs start median   -4.5 %, worst  -21.3 % | final return median    +5.4 %, worst   -18.6 %
CURRENT 6 months forward         c2 on  risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -6.4 %, worst  -29.2 % | final return median    +7.5 %, worst   -25.7 %
  CURRENT 6 months forward         c2 on  risk 1%             : stop fires in  42.3 % of 78 starts | min equity vs start median  -12.7 %, worst  -50.6 % | final return median   +13.6 %, worst   -45.6 %
  CURRENT 6 months forward         c2 off risk 0.25%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -4.1 %, worst  -17.2 % | final return median   +11.9 %, worst   -14.2 %
  CURRENT 6 months forward         c2 off risk 0.35%          : stop fires in  11.5 % of 78 starts | min equity vs start median   -5.8 %, worst  -23.3 % | final return median   +16.8 %, worst   -19.4 %
  CURRENT 6 months forward         c2 off risk 0.5%           : stop fires in  28.2 % of 78 starts | min equity vs start median   -8.4 %, worst  -31.8 % | final return median   +24.3 %, worst   -26.8 %
  CURRENT 6 months forward         c2 off risk 1%             : stop fires in  55.1 % of 78 starts | min equity vs start median  -17.1 %, worst  -54.6 % | final return median   +50.1 %, worst   -47.9 %
  CURRENT to the end of the span   c2 on  risk 0.25%          : stop fires in   1.9 % of 104 starts | min equity vs start median   -3.5 %, worst  -15.7 % | final return median   +11.3 %, worst    -1.7 %
  CURRENT to the end of the span   c2 on  risk 0.35%          : stop fires in   9.6 % of 104 starts | min equity vs start median   -4.9 %, worst  -21.3 % | final return median   +15.8 %, worst    -2.6 %
  CURRENT to the end of the span   c2 on  risk 0.5%           : stop fires in  17.3 % of 104 starts | min equity vs start median   -7.2 %, worst  -29.2 % | final return median   +22.8 %, worst    -4.2 %
  CURRENT to the end of the span   c2 on  risk 1%             : stop fires in  52.9 % of 104 starts | min equity vs start median  -15.3 %, worst  -50.6 % | final return median   +46.4 %, worst   -11.5 %
  CURRENT to the end of the span   c2 off risk 0.25%          : stop fires in   2.9 % of 104 starts | min equity vs start median   -4.0 %, worst  -17.4 % | final return median   +19.7 %, worst    +3.2 %
  CURRENT to the end of the span   c2 off risk 0.35%          : stop fires in  11.5 % of 104 starts | min equity vs start median   -5.5 %, worst  -23.7 % | final return median   +28.4 %, worst    +4.0 %
  CURRENT to the end of the span   c2 off risk 0.5%           : stop fires in  25.0 % of 104 starts | min equity vs start median   -7.8 %, worst  -32.5 % | final return median   +42.3 %, worst    +4.8 %
  CURRENT to the end of the span   c2 off risk 1%             : stop fires in  52.9 % of 104 starts | min equity vs start median  -16.3 %, worst  -56.2 % | final return median   +95.8 %, worst    +3.5 %
SL-TO-ENTRY VARIANTS on the live SPOT setup - EXPLORATORY, NOT PRE-REGISTERED, descriptive only (B1 was on futures and found no evidence for s1-s5): s1 = TP3 + SL to entry after TP1, s3 = CURRENT + SL to entry at +1R, s5 = TP2 + SL to entry after TP1 (as in PREREG_B1); s6 = NEW: CURRENT with the SL moved to ENTRY for the remaining half after the 2R (TP2) leg fills. "pess" = the moved SL is live inside the trigger bar (the worst-case same-bar rule), "opt" = from the next bar (bracket). Same cells as the decision table at 0.25 % and 0.35 % risk, no funding. References = the plain plans.
-- TP1: 3807 trades, mean R +0.032, c2 halves 2071 --
TP1        c2 on  risk 0.25%          : return    +21.6 % | MTM maxDD  -12.8 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first never
  TP1        c2 on  risk 0.35%          : return    +31.0 % | MTM maxDD  -17.6 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-27
  TP1        c2 off risk 0.25%          : return    +34.3 % | MTM maxDD  -16.4 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-17
  TP1        c2 off risk 0.35%          : return    +50.1 % | MTM maxDD  -22.4 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-06-21
-- TP2: 2611 trades, mean R +0.079, c2 halves 1383 --
  TP2        c2 on  risk 0.25%          : return    +37.4 % | MTM maxDD  -15.3 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-17
  TP2        c2 on  risk 0.35%          : return    +55.4 % | MTM maxDD  -20.8 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-05
  TP2        c2 off risk 0.25%          : return    +65.6 % | MTM maxDD  -17.7 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP2        c2 off risk 0.35%          : return   +101.6 % | MTM maxDD  -24.0 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-28
-- TP3: 2255 trades, mean R +0.077, c2 halves 1173 --
  TP3        c2 on  risk 0.25%          : return    +27.3 % | MTM maxDD  -14.3 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first never
  TP3        c2 on  risk 0.35%          : return    +39.7 % | MTM maxDD  -19.6 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-03-02
  TP3        c2 off risk 0.25%          : return    +52.4 % | MTM maxDD  -16.0 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-13
  TP3        c2 off risk 0.35%          : return    +79.4 % | MTM maxDD  -21.8 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-27
-- CURRENT: 2255 trades, mean R +0.094, c2 halves 1173 --
  CURRENT    c2 on  risk 0.25%          : return    +36.5 % | MTM maxDD  -16.0 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-05-04
  CURRENT    c2 on  risk 0.35%          : return    +53.8 % | MTM maxDD  -21.7 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2025-12-27
  CURRENT    c2 off risk 0.25%          : return    +67.7 % | MTM maxDD  -17.7 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-12
  CURRENT    c2 off risk 0.35%          : return   +104.7 % | MTM maxDD  -24.1 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2025-12-26
-- s1 pess: 2731 trades, mean R -0.003, c2 halves 1467 --
  s1 pess    c2 on  risk 0.25%          : return     -6.2 % | MTM maxDD  -26.9 % | worst vs start  -14.5 % | STOP first never | DD>15 % from peak first 2026-02-05
  s1 pess    c2 on  risk 0.35%          : return     -8.9 % | MTM maxDD  -35.6 % | worst vs start  -19.9 % | STOP first 2026-06-06 | DD>15 % from peak first 2025-12-27  <-- crosses the 15 % stop
  s1 pess    c2 off risk 0.25%          : return     -2.9 % | MTM maxDD  -31.4 % | worst vs start  -13.9 % | STOP first never | DD>15 % from peak first 2025-12-31
s1 pess    c2 off risk 0.35%          : return     -4.6 % | MTM maxDD  -41.1 % | worst vs start  -19.3 % | STOP first 2026-07-30 | DD>15 % from peak first 2025-12-25  <-- crosses the 15 % stop
-- s1 opt: 2624 trades, mean R +0.061, c2 halves 1416 --
  s1 opt     c2 on  risk 0.25%          : return    +27.0 % | MTM maxDD  -16.0 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-17
  s1 opt     c2 on  risk 0.35%          : return    +39.2 % | MTM maxDD  -21.8 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-05
  s1 opt     c2 off risk 0.25%          : return    +47.8 % | MTM maxDD  -18.4 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-02-05
  s1 opt     c2 off risk 0.35%          : return    +71.9 % | MTM maxDD  -24.9 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-27
-- s3 pess: 2731 trades, mean R -0.020, c2 halves 1467 --
  s3 pess    c2 on  risk 0.25%          : return    -14.3 % | MTM maxDD  -33.1 % | worst vs start  -22.4 % | STOP first 2026-05-04 | DD>15 % from peak first 2026-01-18  <-- crosses the 15 % stop
  s3 pess    c2 on  risk 0.35%          : return    -19.8 % | MTM maxDD  -43.2 % | worst vs start  -30.2 % | STOP first 2026-03-06 | DD>15 % from peak first 2025-12-26  <-- crosses the 15 % stop
  s3 pess    c2 off risk 0.25%          : return    -14.0 % | MTM maxDD  -39.1 % | worst vs start  -24.6 % | STOP first 2026-05-04 | DD>15 % from peak first 2025-12-26  <-- crosses the 15 % stop
  s3 pess    c2 off risk 0.35%          : return    -19.6 % | MTM maxDD  -50.2 % | worst vs start  -33.0 % | STOP first 2026-03-13 | DD>15 % from peak first 2025-12-18  <-- crosses the 15 % stop
-- s3 opt: 2624 trades, mean R +0.072, c2 halves 1416 --
  s3 opt     c2 on  risk 0.25%          : return    +33.0 % | MTM maxDD  -18.0 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-06
  s3 opt     c2 on  risk 0.35%          : return    +48.4 % | MTM maxDD  -24.4 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-01-14
  s3 opt     c2 off risk 0.25%          : return    +58.7 % | MTM maxDD  -21.4 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-02-05
  s3 opt     c2 off risk 0.35%          : return    +89.5 % | MTM maxDD  -28.8 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-26
-- s5 pess: 3039 trades, mean R +0.010, c2 halves 1628 --
  s5 pess    c2 on  risk 0.25%          : return     +2.2 % | MTM maxDD  -24.0 % | worst vs start   -8.2 % | STOP first never | DD>15 % from peak first 2026-02-05
  s5 pess    c2 on  risk 0.35%          : return     +2.8 % | MTM maxDD  -32.0 % | worst vs start  -11.5 % | STOP first never | DD>15 % from peak first 2025-12-27
  s5 pess    c2 off risk 0.25%          : return     +6.7 % | MTM maxDD  -29.3 % | worst vs start   -7.3 % | STOP first never | DD>15 % from peak first 2026-01-14
  s5 pess    c2 off risk 0.35%          : return     +8.9 % | MTM maxDD  -38.6 % | worst vs start  -10.5 % | STOP first never | DD>15 % from peak first 2025-12-26
-- s5 opt: 2947 trades, mean R +0.056, c2 halves 1591 --
  s5 opt     c2 on  risk 0.25%          : return    +31.0 % | MTM maxDD  -15.5 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-16
s5 opt     c2 on  risk 0.35%          : return    +45.4 % | MTM maxDD  -21.1 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2026-02-05
  s5 opt     c2 off risk 0.25%          : return    +48.9 % | MTM maxDD  -18.7 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-02-09
  s5 opt     c2 off risk 0.35%          : return    +73.6 % | MTM maxDD  -25.4 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-28
-- s6 pess: 2299 trades, mean R +0.080, c2 halves 1185 --
  s6 pess    c2 on  risk 0.25%          : return    +28.0 % | MTM maxDD  -20.1 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-04
  s6 pess    c2 on  risk 0.35%          : return    +40.7 % | MTM maxDD  -27.1 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2025-12-26
  s6 pess    c2 off risk 0.25%          : return    +56.2 % | MTM maxDD  -23.1 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2026-02-06
  s6 pess    c2 off risk 0.35%          : return    +85.3 % | MTM maxDD  -30.9 % | worst vs start   -1.8 % | STOP first never | DD>15 % from peak first 2025-12-26
-- s6 opt: 2294 trades, mean R +0.087, c2 halves 1183 --
  s6 opt     c2 on  risk 0.25%          : return    +32.6 % | MTM maxDD  -18.2 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-03-07
  s6 opt     c2 on  risk 0.35%          : return    +47.7 % | MTM maxDD  -24.6 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2025-12-26
  s6 opt     c2 off risk 0.25%          : return    +62.7 % | MTM maxDD  -20.4 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first 2026-03-05
  s6 opt     c2 off risk 0.35%          : return    +96.0 % | MTM maxDD  -27.5 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2025-12-26
```

### Run 2026-11-20 08:34 UTC (chat message ids 2965..2978, 14 message(s))
```
REPORT ONLY (MONTHLY_REPORT_ONLY=true; no fit, no gates, nothing published): === T1.5 SPOT xs1-ref WALK-FORWARD REPORT ===
64 coins
train_q95 thresholds, purge>=48h, quarterly folds, vol24 >= 5M$ tier, portfolio cap 5, risk 0.25%/trade, label cost 0.0008
PORTFOLIO n=2517 meanR=+0.119 SE=0.027 win=43% PF=1.21 /mo=105.2 maxDD=-16.4% maxDD(MTM)=-16.6% return=+108% Calmar=6.518
by half: 2024H2: n=103 0.2954 | 2025H1: n=570 0.1199 | 2025H2: n=610 0.1277 | 2026H1: n=698 0.0438 | 2026H2: n=536 0.1714
long/short: long: n=1202 0.0904 | short: n=1315 0.1448
folds: 1: thrL 0.189 thrS 0.358 rate 0.0817 | 2: thrL 0.240 thrS 0.357 rate 0.0867 | 3: thrL 0.255 thrS 0.391 rate 0.1037 | 4: thrL 0.239 thrS 0.331 rate 0.0778 | 5: thrL 0.244 thrS 0.336 rate 0.1333 | 6: thrL 0.177 thrS 0.306 rate 0.091 | 7: thrL 0.173 thrS 0.306 rate 0.1358 | 8: thrL 0.159 thrS 0.275 rate 0.1095
LIVE SETUP (descriptive, not a verdict): the walk-forward signals (vol24 >= 5M$) traded like the live bot: plan TP1, cap 5, one position per coin, label cost; 3722 trades (155.6/month), mean R +0.037 (SE 0.016), win 55 %, c2 halved 2009 of them
  risk 1% per trade, c2 on: return +88.0 %, maxDD realised -49.8 %, MTM maxDD -50.7 % (equity %; the bot's equity stop is 15 %)
  risk 1% per trade, c2 off: return +229.0 %, maxDD realised -51.1 %, MTM maxDD -52.0 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 on: return +19.5 %, maxDD realised -15.0 %, MTM maxDD -15.4 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 off: return +39.3 %, maxDD realised -15.4 %, MTM maxDD -15.5 % (equity %; the bot's equity stop is 15 %)
DECISION TABLE (descriptive, not a verdict) - the LIVE SPOT setup: the xs1 walk-forward signals (vol24 >= 5M$, 62834 signals), cap 5, one position per coin, label cost, plan legs without maker rebate. Per cell: compounded return | MTM maxDD in equity % (peak to trough) | worst equity vs the START | the date the bot's 15 % stop (equity below 85 % of the START baseline) would FIRST have fired | the date the drawdown from the PEAK first exceeded 15 %.
-- plan TP1: 3722 trades (155.6/month), mean R +0.037, c2 halves 2009 of them --
  TP1     c2 on  risk 0.25%: return    +19.5 % | MTM maxDD  -15.4 % | worst vs start   +0.4 % | STOP first never | DD>15 % from peak first 2026-08-13
  TP1     c2 on  risk 0.35%: return    +27.8 % | MTM maxDD  -21.0 % | worst vs start   +0.6 % | STOP first never | DD>15 % from peak first 2026-02-11
  TP1     c2 on  risk  0.5%: return    +40.8 % | MTM maxDD  -28.8 % | worst vs start   +0.8 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP1     c2 on  risk 0.75%: return    +63.8 % | MTM maxDD  -40.6 % | worst vs start   +1.1 % | STOP first never | DD>15 % from peak first 2025-05-29
  TP1     c2 on  risk    1%: return    +88.0 % | MTM maxDD  -50.7 % | worst vs start   +1.4 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1     c2 off risk 0.25%: return    +39.3 % | MTM maxDD  -15.5 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1     c2 off risk 0.35%: return    +58.0 % | MTM maxDD  -21.2 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP1     c2 off risk  0.5%: return    +89.7 % | MTM maxDD  -29.3 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2025-06-07
TP1     c2 off risk 0.75%: return   +152.6 % | MTM maxDD  -41.5 % | worst vs start   -3.4 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP1     c2 off risk    1%: return   +229.0 % | MTM maxDD  -52.0 % | worst vs start   -4.7 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: 2517 trades (105.2/month), mean R +0.093, c2 halves 1332 of them --
  TP2     c2 on  risk 0.25%: return    +40.0 % | MTM maxDD  -13.8 % | worst vs start   +0.9 % | STOP first never | DD>15 % from peak first never
  TP2     c2 on  risk 0.35%: return    +59.7 % | MTM maxDD  -18.8 % | worst vs start   +1.2 % | STOP first never | DD>15 % from peak first 2026-02-21
  TP2     c2 on  risk  0.5%: return    +93.9 % | MTM maxDD  -25.9 % | worst vs start   +1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2     c2 on  risk 0.75%: return   +165.4 % | MTM maxDD  -36.5 % | worst vs start   +2.6 % | STOP first never | DD>15 % from peak first 2025-05-31
  TP2     c2 on  risk    1%: return   +259.1 % | MTM maxDD  -45.7 % | worst vs start   +3.4 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2     c2 off risk 0.25%: return    +78.1 % | MTM maxDD  -14.3 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first never
  TP2     c2 off risk 0.35%: return   +123.2 % | MTM maxDD  -19.5 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2     c2 off risk  0.5%: return   +211.4 % | MTM maxDD  -26.8 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2     c2 off risk 0.75%: return   +434.1 % | MTM maxDD  -37.6 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-02-14
  TP2     c2 off risk    1%: return   +798.9 % | MTM maxDD  -47.0 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2024-12-18
-- plan TP3: 2191 trades (91.6/month), mean R +0.125, c2 halves 1117 of them --
  TP3     c2 on  risk 0.25%: return    +45.9 % | MTM maxDD  -13.3 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first never
  TP3     c2 on  risk 0.35%: return    +69.1 % | MTM maxDD  -18.2 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP3     c2 on  risk  0.5%: return   +110.3 % | MTM maxDD  -25.1 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP3     c2 on  risk 0.75%: return   +199.3 % | MTM maxDD  -35.4 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3     c2 on  risk    1%: return   +321.0 % | MTM maxDD  -44.5 % | worst vs start   -3.2 % | STOP first never | DD>15 % from peak first 2025-02-14
  TP3     c2 off risk 0.25%: return    +96.1 % | MTM maxDD  -13.3 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first never
  TP3     c2 off risk 0.35%: return   +155.3 % | MTM maxDD  -18.2 % | worst vs start   -2.8 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP3     c2 off risk  0.5%: return   +276.8 % | MTM maxDD  -25.2 % | worst vs start   -3.9 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP3     c2 off risk 0.75%: return   +609.3 % | MTM maxDD  -35.8 % | worst vs start   -5.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP3     c2 off risk    1%: return  +1208.3 % | MTM maxDD  -45.1 % | worst vs start   -7.9 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: 2191 trades (91.6/month), mean R +0.153, c2 halves 1117 of them --
  CURRENT c2 on  risk 0.25%: return    +60.6 % | MTM maxDD  -14.3 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first never
  CURRENT c2 on  risk 0.35%: return    +93.3 % | MTM maxDD  -19.5 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2026-03-04
  CURRENT c2 on  risk  0.5%: return   +153.7 % | MTM maxDD  -26.8 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2025-06-16
  CURRENT c2 on  risk 0.75%: return   +294.0 % | MTM maxDD  -37.7 % | worst vs start   -3.5 % | STOP first never | DD>15 % from peak first 2025-02-16
  CURRENT c2 on  risk    1%: return   +501.8 % | MTM maxDD  -47.2 % | worst vs start   -4.7 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT c2 off risk 0.25%: return   +127.9 % | MTM maxDD  -14.7 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first never
  CURRENT c2 off risk 0.35%: return   +214.4 % | MTM maxDD  -20.1 % | worst vs start   -3.3 % | STOP first never | DD>15 % from peak first 2025-06-20
  CURRENT c2 off risk  0.5%: return   +404.9 % | MTM maxDD  -27.7 % | worst vs start   -4.7 % | STOP first never | DD>15 % from peak first 2025-06-07
  CURRENT c2 off risk 0.75%: return   +987.2 % | MTM maxDD  -39.1 % | worst vs start   -7.1 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT c2 off risk    1%: return  +2175.5 % | MTM maxDD  -49.0 % | worst vs start   -9.5 % | STOP first never | DD>15 % from peak first 2024-12-11
FUNDING (descriptive, report only): historical USD-M funding rates from the data.binance.vision monthly archive (no REST), charged to every trade by holding time and side (a long pays a positive rate, a short receives it), in R at the trade's own 1R; the full notional is charged for the whole hold (conservative for plans that close half early). 61 of 64 coins have a perpetual funding file; data until 2026-10-31; 91.9 % of the TP1 trades lie fully inside the covered period (the rest pay 0 for the missing weeks: understated for the newest trades).
-- plan TP1: mean funding cost +0.0006 R per trade (positive = a cost); mean R without funding +0.037, WITH funding +0.036 --
  TP1 +fund  c2 on  risk 0.25%          : return    +18.8 % | MTM maxDD  -15.7 % | worst vs start   +0.4 % | STOP first never | DD>15 % from peak first 2026-08-06
  TP1 +fund  c2 on  risk 0.35%          : return    +26.8 % | MTM maxDD  -21.4 % | worst vs start   +0.5 % | STOP first never | DD>15 % from peak first 2026-02-11
  TP1 +fund  c2 on  risk 0.5%           : return    +39.3 % | MTM maxDD  -29.4 % | worst vs start   +0.7 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP1 +fund  c2 on  risk 0.75%          : return    +61.1 % | MTM maxDD  -41.3 % | worst vs start   +1.0 % | STOP first never | DD>15 % from peak first 2025-05-29
  TP1 +fund  c2 on  risk 1%             : return    +83.9 % | MTM maxDD  -51.5 % | worst vs start   +1.3 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1 +fund  c2 off risk 0.25%          : return    +38.0 % | MTM maxDD  -16.0 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1 +fund  c2 off risk 0.35%          : return    +55.9 % | MTM maxDD  -21.9 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
TP1 +fund  c2 off risk 0.5%           : return    +86.1 % | MTM maxDD  -30.1 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP1 +fund  c2 off risk 0.75%          : return   +145.5 % | MTM maxDD  -42.5 % | worst vs start   -3.6 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP1 +fund  c2 off risk 1%             : return   +216.8 % | MTM maxDD  -53.2 % | worst vs start   -4.9 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: mean funding cost +0.0012 R per trade (positive = a cost); mean R without funding +0.093, WITH funding +0.092 --
  TP2 +fund  c2 on  risk 0.25%          : return    +39.0 % | MTM maxDD  -14.1 % | worst vs start   +0.8 % | STOP first never | DD>15 % from peak first never
  TP2 +fund  c2 on  risk 0.35%          : return    +58.1 % | MTM maxDD  -19.2 % | worst vs start   +1.1 % | STOP first never | DD>15 % from peak first 2026-02-21
  TP2 +fund  c2 on  risk 0.5%           : return    +91.0 % | MTM maxDD  -26.4 % | worst vs start   +1.6 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2 +fund  c2 on  risk 0.75%          : return   +159.6 % | MTM maxDD  -37.1 % | worst vs start   +2.3 % | STOP first never | DD>15 % from peak first 2025-05-31
  TP2 +fund  c2 on  risk 1%             : return   +248.7 % | MTM maxDD  -46.4 % | worst vs start   +3.1 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2 +fund  c2 off risk 0.25%          : return    +76.4 % | MTM maxDD  -14.4 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first never
  TP2 +fund  c2 off risk 0.35%          : return   +120.1 % | MTM maxDD  -19.6 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 +fund  c2 off risk 0.5%           : return   +205.2 % | MTM maxDD  -26.9 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2 +fund  c2 off risk 0.75%          : return   +418.3 % | MTM maxDD  -37.8 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2025-02-21
  TP2 +fund  c2 off risk 1%             : return   +763.8 % | MTM maxDD  -47.3 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2024-12-15
-- plan TP3: mean funding cost +0.0017 R per trade (positive = a cost); mean R without funding +0.125, WITH funding +0.122 --
  TP3 +fund  c2 on  risk 0.25%          : return    +44.6 % | MTM maxDD  -13.6 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first never
  TP3 +fund  c2 on  risk 0.35%          : return    +67.0 % | MTM maxDD  -18.6 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP3 +fund  c2 on  risk 0.5%           : return   +106.4 % | MTM maxDD  -25.6 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP3 +fund  c2 on  risk 0.75%          : return   +191.2 % | MTM maxDD  -36.1 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3 +fund  c2 on  risk 1%             : return   +305.9 % | MTM maxDD  -45.3 % | worst vs start   -3.5 % | STOP first never | DD>15 % from peak first 2025-02-14
  TP3 +fund  c2 off risk 0.25%          : return    +93.7 % | MTM maxDD  -13.7 % | worst vs start   -2.1 % | STOP first never | DD>15 % from peak first never
  TP3 +fund  c2 off risk 0.35%          : return   +150.9 % | MTM maxDD  -18.7 % | worst vs start   -2.9 % | STOP first never | DD>15 % from peak first 2025-06-21
TP3 +fund  c2 off risk 0.5%           : return   +267.5 % | MTM maxDD  -25.8 % | worst vs start   -4.2 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP3 +fund  c2 off risk 0.75%          : return   +583.4 % | MTM maxDD  -36.5 % | worst vs start   -6.3 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP3 +fund  c2 off risk 1%             : return  +1145.1 % | MTM maxDD  -45.9 % | worst vs start   -8.3 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: mean funding cost +0.0017 R per trade (positive = a cost); mean R without funding +0.153, WITH funding +0.151 --
  CURRENT +fund c2 on  risk 0.25%       : return    +59.2 % | MTM maxDD  -14.6 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first never
  CURRENT +fund c2 on  risk 0.35%       : return    +90.8 % | MTM maxDD  -19.9 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2026-03-04
  CURRENT +fund c2 on  risk 0.5%        : return   +149.1 % | MTM maxDD  -27.4 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2025-06-16
  CURRENT +fund c2 on  risk 0.75%       : return   +283.4 % | MTM maxDD  -38.5 % | worst vs start   -3.7 % | STOP first never | DD>15 % from peak first 2025-02-16
  CURRENT +fund c2 on  risk 1%          : return   +480.2 % | MTM maxDD  -48.0 % | worst vs start   -5.0 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT +fund c2 off risk 0.25%       : return   +125.1 % | MTM maxDD  -15.1 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2026-05-07
  CURRENT +fund c2 off risk 0.35%       : return   +209.0 % | MTM maxDD  -20.6 % | worst vs start   -3.5 % | STOP first never | DD>15 % from peak first 2025-06-20
  CURRENT +fund c2 off risk 0.5%        : return   +392.5 % | MTM maxDD  -28.3 % | worst vs start   -4.9 % | STOP first never | DD>15 % from peak first 2025-06-07
  CURRENT +fund c2 off risk 0.75%       : return   +947.5 % | MTM maxDD  -39.8 % | worst vs start   -7.4 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT +fund c2 off risk 1%          : return  +2065.8 % | MTM maxDD  -49.8 % | worst vs start   -9.9 % | STOP first never | DD>15 % from peak first 2024-12-11
ROLLING-START RISK (descriptive, report only): a fresh book (cap 5) from every WEEKLY start date in the walk-forward span (10920..28392 h); the equity (MTM) is followed 6 months forward and to the end of the span; the bot's stop = equity below 85 % of the START. Per cell: the share of starts where the stop fires, the minimum equity vs the start (median / worst over starts) and the final return (median / worst). No funding.
-- plan TP1: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP1     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.8 %, worst  -13.5 % | final return median    +1.7 %, worst   -10.6 %
  TP1     6 months forward         c2 on  risk 0.35%          : stop fires in   7.7 % of 78 starts | min equity vs start median   -6.7 %, worst  -18.5 % | final return median    +2.2 %, worst   -14.7 %
  TP1     6 months forward         c2 on  risk 0.5%           : stop fires in  23.1 % of 78 starts | min equity vs start median   -9.6 %, worst  -25.5 % | final return median    +3.0 %, worst   -20.4 %
TP1     6 months forward         c2 on  risk 1%             : stop fires in  62.8 % of 78 starts | min equity vs start median  -19.3 %, worst  -45.3 % | final return median    +4.7 %, worst   -37.6 %
  TP1     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.6 %, worst  -14.4 % | final return median    +6.7 %, worst   -11.1 %
  TP1     6 months forward         c2 off risk 0.35%          : stop fires in  15.4 % of 78 starts | min equity vs start median   -6.5 %, worst  -19.7 % | final return median    +9.4 %, worst   -15.3 %
  TP1     6 months forward         c2 off risk 0.5%           : stop fires in  33.3 % of 78 starts | min equity vs start median   -9.4 %, worst  -27.2 % | final return median   +13.3 %, worst   -21.4 %
  TP1     6 months forward         c2 off risk 1%             : stop fires in  61.5 % of 78 starts | min equity vs start median  -19.2 %, worst  -48.3 % | final return median   +25.6 %, worst   -39.8 %
  TP1     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -4.8 %, worst  -14.9 % | final return median    +8.0 %, worst    -2.7 %
  TP1     to the end of the span   c2 on  risk 0.35%          : stop fires in  15.4 % of 104 starts | min equity vs start median   -6.7 %, worst  -20.4 % | final return median   +11.2 %, worst    -4.0 %
  TP1     to the end of the span   c2 on  risk 0.5%           : stop fires in  26.0 % of 104 starts | min equity vs start median   -9.6 %, worst  -28.1 % | final return median   +15.8 %, worst    -6.1 %
  TP1     to the end of the span   c2 on  risk 1%             : stop fires in  70.2 % of 104 starts | min equity vs start median  -20.2 %, worst  -49.5 % | final return median   +32.0 %, worst   -14.5 %
  TP1     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -4.5 %, worst  -14.4 % | final return median   +16.6 %, worst    +3.4 %
  TP1     to the end of the span   c2 off risk 0.35%          : stop fires in  12.5 % of 104 starts | min equity vs start median   -6.3 %, worst  -19.8 % | final return median   +23.7 %, worst    +4.8 %
  TP1     to the end of the span   c2 off risk 0.5%           : stop fires in  30.8 % of 104 starts | min equity vs start median   -9.1 %, worst  -27.5 % | final return median   +34.8 %, worst    +6.9 %
  TP1     to the end of the span   c2 off risk 1%             : stop fires in  61.5 % of 104 starts | min equity vs start median  -18.2 %, worst  -49.6 % | final return median   +74.0 %, worst    +9.4 %
-- plan TP2: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.7 %, worst  -13.5 % | final return median    +5.5 %, worst   -10.6 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -5.2 %, worst  -18.4 % | final return median    +7.8 %, worst   -14.6 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  20.5 % of 78 starts | min equity vs start median   -7.4 %, worst  -25.4 % | final return median   +11.1 %, worst   -20.3 %
TP2     6 months forward         c2 on  risk 1%             : stop fires in  50.0 % of 78 starts | min equity vs start median  -14.7 %, worst  -45.0 % | final return median   +22.0 %, worst   -37.3 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.6 %, worst  -14.0 % | final return median   +11.9 %, worst    -8.7 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.0 %, worst  -19.1 % | final return median   +16.9 %, worst   -12.1 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.1 %, worst  -26.3 % | final return median   +24.6 %, worst   -17.1 %
  TP2     6 months forward         c2 off risk 1%             : stop fires in  48.7 % of 78 starts | min equity vs start median  -14.0 %, worst  -46.4 % | final return median   +52.3 %, worst   -32.6 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.9 %, worst  -13.5 % | final return median   +17.5 %, worst    +3.3 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   9.6 % of 104 starts | min equity vs start median   -4.1 %, worst  -18.4 % | final return median   +25.3 %, worst    +4.6 %
  TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.9 %, worst  -25.4 % | final return median   +37.7 %, worst    +6.7 %
  TP2     to the end of the span   c2 on  risk 1%             : stop fires in  45.2 % of 104 starts | min equity vs start median  -12.1 %, worst  -45.0 % | final return median   +86.4 %, worst   +13.7 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.0 %, worst  -14.0 % | final return median   +29.7 %, worst    +3.5 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -4.2 %, worst  -19.1 % | final return median   +43.5 %, worst    +5.0 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  17.3 % of 104 starts | min equity vs start median   -5.9 %, worst  -26.3 % | final return median   +66.8 %, worst    +7.2 %
  TP2     to the end of the span   c2 off risk 1%             : stop fires in  41.3 % of 104 starts | min equity vs start median  -11.6 %, worst  -46.4 % | final return median  +171.8 %, worst   +14.8 %
-- plan TP3: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP3     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -2.9 %, worst  -13.1 % | final return median    +6.7 %, worst   -10.2 %
  TP3     6 months forward         c2 on  risk 0.35%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -4.1 %, worst  -18.0 % | final return median    +9.4 %, worst   -14.1 %
  TP3     6 months forward         c2 on  risk 0.5%           : stop fires in  16.7 % of 78 starts | min equity vs start median   -5.8 %, worst  -24.8 % | final return median   +13.4 %, worst   -19.6 %
TP3     6 months forward         c2 on  risk 1%             : stop fires in  42.3 % of 78 starts | min equity vs start median  -11.8 %, worst  -44.1 % | final return median   +27.2 %, worst   -36.3 %
  TP3     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.5 %, worst  -13.5 % | final return median   +14.2 %, worst    -8.5 %
  TP3     6 months forward         c2 off risk 0.35%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -4.9 %, worst  -18.5 % | final return median   +20.3 %, worst   -11.9 %
  TP3     6 months forward         c2 off risk 0.5%           : stop fires in  19.2 % of 78 starts | min equity vs start median   -6.9 %, worst  -25.5 % | final return median   +29.9 %, worst   -16.8 %
  TP3     6 months forward         c2 off risk 1%             : stop fires in  44.9 % of 78 starts | min equity vs start median  -13.6 %, worst  -45.6 % | final return median   +65.7 %, worst   -32.2 %
  TP3     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.4 %, worst  -13.1 % | final return median   +19.7 %, worst    +2.4 %
  TP3     to the end of the span   c2 on  risk 0.35%          : stop fires in   3.8 % of 104 starts | min equity vs start median   -3.4 %, worst  -18.0 % | final return median   +28.4 %, worst    +3.4 %
  TP3     to the end of the span   c2 on  risk 0.5%           : stop fires in  13.5 % of 104 starts | min equity vs start median   -5.0 %, worst  -24.8 % | final return median   +42.6 %, worst    +4.9 %
  TP3     to the end of the span   c2 on  risk 1%             : stop fires in  36.5 % of 104 starts | min equity vs start median  -10.0 %, worst  -44.1 % | final return median   +98.1 %, worst    +9.9 %
  TP3     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.8 %, worst  -13.5 % | final return median   +36.9 %, worst    +3.3 %
  TP3     to the end of the span   c2 off risk 0.35%          : stop fires in   3.8 % of 104 starts | min equity vs start median   -3.9 %, worst  -18.5 % | final return median   +54.8 %, worst    +4.6 %
  TP3     to the end of the span   c2 off risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.5 %, worst  -25.5 % | final return median   +85.9 %, worst    +6.6 %
  TP3     to the end of the span   c2 off risk 1%             : stop fires in  38.5 % of 104 starts | min equity vs start median  -10.9 %, worst  -45.6 % | final return median  +235.6 %, worst   +13.6 %
-- plan CURRENT: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  CURRENT 6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.4 %, worst  -13.9 % | final return median    +8.2 %, worst   -10.4 %
  CURRENT 6 months forward         c2 on  risk 0.35%          : stop fires in   5.1 % of 78 starts | min equity vs start median   -4.7 %, worst  -19.1 % | final return median   +11.6 %, worst   -14.3 %
  CURRENT 6 months forward         c2 on  risk 0.5%           : stop fires in  19.2 % of 78 starts | min equity vs start median   -6.7 %, worst  -26.2 % | final return median   +16.7 %, worst   -20.0 %
CURRENT 6 months forward         c2 on  risk 1%             : stop fires in  46.2 % of 78 starts | min equity vs start median  -13.1 %, worst  -46.5 % | final return median   +34.1 %, worst   -37.1 %
  CURRENT 6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.0 %, worst  -14.8 % | final return median   +17.4 %, worst    -8.9 %
  CURRENT 6 months forward         c2 off risk 0.35%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -5.6 %, worst  -20.2 % | final return median   +25.0 %, worst   -12.4 %
  CURRENT 6 months forward         c2 off risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.9 %, worst  -27.9 % | final return median   +37.0 %, worst   -17.6 %
  CURRENT 6 months forward         c2 off risk 1%             : stop fires in  51.3 % of 78 starts | min equity vs start median  -15.4 %, worst  -49.4 % | final return median   +82.9 %, worst   -34.0 %
  CURRENT to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.9 %, worst  -13.9 % | final return median   +23.7 %, worst    +3.0 %
  CURRENT to the end of the span   c2 on  risk 0.35%          : stop fires in   5.8 % of 104 starts | min equity vs start median   -4.1 %, worst  -19.1 % | final return median   +34.3 %, worst    +4.2 %
  CURRENT to the end of the span   c2 on  risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.8 %, worst  -26.2 % | final return median   +51.7 %, worst    +6.1 %
  CURRENT to the end of the span   c2 on  risk 1%             : stop fires in  39.4 % of 104 starts | min equity vs start median  -11.8 %, worst  -46.5 % | final return median  +124.7 %, worst   +12.5 %
  CURRENT to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.5 %, worst  -14.8 % | final return median   +44.8 %, worst    +4.1 %
  CURRENT to the end of the span   c2 off risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -4.9 %, worst  -20.2 % | final return median   +67.2 %, worst    +5.8 %
  CURRENT to the end of the span   c2 off risk 0.5%           : stop fires in  21.2 % of 104 starts | min equity vs start median   -6.9 %, worst  -27.9 % | final return median  +106.8 %, worst    +8.4 %
  CURRENT to the end of the span   c2 off risk 1%             : stop fires in  46.2 % of 104 starts | min equity vs start median  -13.5 %, worst  -49.4 % | final return median  +309.5 %, worst   +17.3 %
CAP 5 vs CAP 10 (descriptive, report only, plan TP2, risk 0.25 / 0.35 / 0.5 %, c2 off and on, no funding): the same walk-forward signals and the same simulator, only the portfolio cap (maximum concurrent positions, one per coin) differs. c2 keeps its definition (the 4th, 5th, ... concurrent same-direction position at half size), so at cap 10 it halves up to seven positions per side, not two. The cap 5 rows equal the decision table and the rolling-start block.
-- TP2 cap 5: 2517 trades, mean R +0.093, c2 halves 1332 --
  TP2 cap 5  c2 on  risk 0.25%          : return    +40.0 % | MTM maxDD  -13.8 % | worst vs start   +0.9 % | STOP first never | DD>15 % from peak first never
  TP2 cap 5  c2 on  risk 0.35%          : return    +59.7 % | MTM maxDD  -18.8 % | worst vs start   +1.2 % | STOP first never | DD>15 % from peak first 2026-02-21
TP2 cap 5  c2 on  risk 0.5%           : return    +93.9 % | MTM maxDD  -25.9 % | worst vs start   +1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2 cap 5  c2 off risk 0.25%          : return    +78.1 % | MTM maxDD  -14.3 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first never
  TP2 cap 5  c2 off risk 0.35%          : return   +123.2 % | MTM maxDD  -19.5 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 cap 5  c2 off risk 0.5%           : return   +211.4 % | MTM maxDD  -26.8 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2025-06-07
-- TP2 cap 10: 4342 trades, mean R +0.094, c2 halves 3276 --
  TP2 cap 10 c2 on  risk 0.25%          : return    +71.9 % | MTM maxDD  -14.6 % | worst vs start   -0.1 % | STOP first never | DD>15 % from peak first never
  TP2 cap 10 c2 on  risk 0.35%          : return   +112.6 % | MTM maxDD  -19.9 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 cap 10 c2 on  risk 0.5%           : return   +191.3 % | MTM maxDD  -27.4 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first 2025-06-08
  TP2 cap 10 c2 off risk 0.25%          : return   +172.8 % | MTM maxDD  -18.2 % | worst vs start   -2.7 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 cap 10 c2 off risk 0.35%          : return   +303.8 % | MTM maxDD  -24.6 % | worst vs start   -3.8 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP2 cap 10 c2 off risk 0.5%           : return   +620.3 % | MTM maxDD  -33.5 % | worst vs start   -5.4 % | STOP first never | DD>15 % from peak first 2024-12-18
-- plan TP2 cap 5: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.7 %, worst  -13.5 % | final return median    +5.5 %, worst   -10.6 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -5.2 %, worst  -18.4 % | final return median    +7.8 %, worst   -14.6 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  20.5 % of 78 starts | min equity vs start median   -7.4 %, worst  -25.4 % | final return median   +11.1 %, worst   -20.3 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.6 %, worst  -14.0 % | final return median   +11.9 %, worst    -8.7 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.0 %, worst  -19.1 % | final return median   +16.9 %, worst   -12.1 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.1 %, worst  -26.3 % | final return median   +24.6 %, worst   -17.1 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.9 %, worst  -13.5 % | final return median   +17.5 %, worst    +3.3 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   9.6 % of 104 starts | min equity vs start median   -4.1 %, worst  -18.4 % | final return median   +25.3 %, worst    +4.6 %
TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.9 %, worst  -25.4 % | final return median   +37.7 %, worst    +6.7 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.0 %, worst  -14.0 % | final return median   +29.7 %, worst    +3.5 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -4.2 %, worst  -19.1 % | final return median   +43.5 %, worst    +5.0 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  17.3 % of 104 starts | min equity vs start median   -5.9 %, worst  -26.3 % | final return median   +66.8 %, worst    +7.2 %
-- plan TP2 cap 10: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.9 %, worst  -14.4 % | final return median   +13.6 %, worst   -10.4 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.4 %, worst  -19.6 % | final return median   +19.4 %, worst   -14.4 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.7 %, worst  -27.0 % | final return median   +28.6 %, worst   -20.1 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   2.6 % of 78 starts | min equity vs start median   -5.2 %, worst  -18.0 % | final return median   +24.6 %, worst   -10.7 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in  12.8 % of 78 starts | min equity vs start median   -7.2 %, worst  -24.4 % | final return median   +35.8 %, worst   -14.9 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  26.9 % of 78 starts | min equity vs start median  -10.2 %, worst  -33.3 % | final return median   +54.0 %, worst   -21.0 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.4 %, worst  -14.5 % | final return median   +22.9 %, worst    +1.9 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   5.8 % of 104 starts | min equity vs start median   -4.8 %, worst  -19.8 % | final return median   +33.3 %, worst    +2.6 %
  TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  18.3 % of 104 starts | min equity vs start median   -6.8 %, worst  -27.2 % | final return median   +50.5 %, worst    +3.8 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   1.9 % of 104 starts | min equity vs start median   -4.5 %, worst  -18.0 % | final return median   +44.9 %, worst    +2.3 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in  11.5 % of 104 starts | min equity vs start median   -6.3 %, worst  -24.4 % | final return median   +67.6 %, worst    +3.3 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  25.0 % of 104 starts | min equity vs start median   -8.9 %, worst  -33.3 % | final return median  +107.6 %, worst    +4.7 %
SL-TO-ENTRY VARIANTS on the live SPOT setup - EXPLORATORY, NOT PRE-REGISTERED, descriptive only (B1 was on futures and found no evidence for s1-s5): s1 = TP3 + SL to entry after TP1, s3 = CURRENT + SL to entry at +1R, s5 = TP2 + SL to entry after TP1 (as in PREREG_B1); s6 = NEW: CURRENT with the SL moved to ENTRY for the remaining half after the 2R (TP2) leg fills. "pess" = the moved SL is live inside the trigger bar (the worst-case same-bar rule), "opt" = from the next bar (bracket). Same cells as the decision table at 0.25 % and 0.35 % risk, no funding. References = the plain plans.
-- TP1: 3722 trades, mean R +0.037, c2 halves 2009 --
  TP1        c2 on  risk 0.25%          : return    +19.5 % | MTM maxDD  -15.4 % | worst vs start   +0.4 % | STOP first never | DD>15 % from peak first 2026-08-13
  TP1        c2 on  risk 0.35%          : return    +27.8 % | MTM maxDD  -21.0 % | worst vs start   +0.6 % | STOP first never | DD>15 % from peak first 2026-02-11
  TP1        c2 off risk 0.25%          : return    +39.3 % | MTM maxDD  -15.5 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1        c2 off risk 0.35%          : return    +58.0 % | MTM maxDD  -21.2 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2025-06-20
-- TP2: 2517 trades, mean R +0.093, c2 halves 1332 --
  TP2        c2 on  risk 0.25%          : return    +40.0 % | MTM maxDD  -13.8 % | worst vs start   +0.9 % | STOP first never | DD>15 % from peak first never
  TP2        c2 on  risk 0.35%          : return    +59.7 % | MTM maxDD  -18.8 % | worst vs start   +1.2 % | STOP first never | DD>15 % from peak first 2026-02-21
  TP2        c2 off risk 0.25%          : return    +78.1 % | MTM maxDD  -14.3 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first never
  TP2        c2 off risk 0.35%          : return   +123.2 % | MTM maxDD  -19.5 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-21
-- TP3: 2191 trades, mean R +0.125, c2 halves 1117 --
  TP3        c2 on  risk 0.25%          : return    +45.9 % | MTM maxDD  -13.3 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first never
  TP3        c2 on  risk 0.35%          : return    +69.1 % | MTM maxDD  -18.2 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP3        c2 off risk 0.25%          : return    +96.1 % | MTM maxDD  -13.3 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first never
  TP3        c2 off risk 0.35%          : return   +155.3 % | MTM maxDD  -18.2 % | worst vs start   -2.8 % | STOP first never | DD>15 % from peak first 2025-06-21
-- CURRENT: 2191 trades, mean R +0.153, c2 halves 1117 --
  CURRENT    c2 on  risk 0.25%          : return    +60.6 % | MTM maxDD  -14.3 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first never
  CURRENT    c2 on  risk 0.35%          : return    +93.3 % | MTM maxDD  -19.5 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2026-03-04
  CURRENT    c2 off risk 0.25%          : return   +127.9 % | MTM maxDD  -14.7 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first never
  CURRENT    c2 off risk 0.35%          : return   +214.4 % | MTM maxDD  -20.1 % | worst vs start   -3.3 % | STOP first never | DD>15 % from peak first 2025-06-20
-- s1 pess: 2621 trades, mean R +0.027, c2 halves 1379 --
s1 pess    c2 on  risk 0.25%          : return     +3.7 % | MTM maxDD  -24.1 % | worst vs start   -6.4 % | STOP first never | DD>15 % from peak first 2026-02-06
  s1 pess    c2 on  risk 0.35%          : return     +4.9 % | MTM maxDD  -32.2 % | worst vs start   -9.1 % | STOP first never | DD>15 % from peak first 2026-01-12
  s1 pess    c2 off risk 0.25%          : return    +18.5 % | MTM maxDD  -25.0 % | worst vs start   -2.7 % | STOP first never | DD>15 % from peak first 2026-01-18
  s1 pess    c2 off risk 0.35%          : return    +26.1 % | MTM maxDD  -33.3 % | worst vs start   -3.7 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s1 opt: 2525 trades, mean R +0.079, c2 halves 1319 --
  s1 opt     c2 on  risk 0.25%          : return    +34.4 % | MTM maxDD  -15.6 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2026-05-06
  s1 opt     c2 on  risk 0.35%          : return    +50.7 % | MTM maxDD  -21.2 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-02-06
  s1 opt     c2 off risk 0.25%          : return    +62.8 % | MTM maxDD  -17.6 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2026-02-11
  s1 opt     c2 off risk 0.35%          : return    +96.7 % | MTM maxDD  -23.9 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s3 pess: 2621 trades, mean R +0.015, c2 halves 1379 --
  s3 pess    c2 on  risk 0.25%          : return     -4.4 % | MTM maxDD  -31.0 % | worst vs start  -13.9 % | STOP first never | DD>15 % from peak first 2026-01-18
  s3 pess    c2 on  risk 0.35%          : return     -6.4 % | MTM maxDD  -40.6 % | worst vs start  -19.1 % | STOP first 2026-08-02 | DD>15 % from peak first 2025-12-27  <-- crosses the 15 % stop
  s3 pess    c2 off risk 0.25%          : return     +9.0 % | MTM maxDD  -33.4 % | worst vs start   -6.0 % | STOP first never | DD>15 % from peak first 2025-12-31
  s3 pess    c2 off risk 0.35%          : return    +12.1 % | MTM maxDD  -43.6 % | worst vs start   -8.8 % | STOP first never | DD>15 % from peak first 2025-06-20
-- s3 opt: 2525 trades, mean R +0.096, c2 halves 1319 --
  s3 opt     c2 on  risk 0.25%          : return    +43.1 % | MTM maxDD  -16.6 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2026-05-04
  s3 opt     c2 on  risk 0.35%          : return    +64.4 % | MTM maxDD  -22.5 % | worst vs start   -1.4 % | STOP first never | DD>15 % from peak first 2026-01-18
  s3 opt     c2 off risk 0.25%          : return    +81.3 % | MTM maxDD  -19.2 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first 2026-02-11
  s3 opt     c2 off risk 0.35%          : return   +128.3 % | MTM maxDD  -26.0 % | worst vs start   -3.3 % | STOP first never | DD>15 % from peak first 2025-06-20
-- s5 pess: 2932 trades, mean R +0.025, c2 halves 1559 --
  s5 pess    c2 on  risk 0.25%          : return     +5.9 % | MTM maxDD  -19.0 % | worst vs start   -3.0 % | STOP first never | DD>15 % from peak first 2026-03-02
  s5 pess    c2 on  risk 0.35%          : return     +8.0 % | MTM maxDD  -25.6 % | worst vs start   -4.4 % | STOP first never | DD>15 % from peak first 2026-01-18
  s5 pess    c2 off risk 0.25%          : return    +18.6 % | MTM maxDD  -21.0 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2026-02-05
s5 pess    c2 off risk 0.35%          : return    +26.4 % | MTM maxDD  -28.3 % | worst vs start   -2.1 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s5 opt: 2847 trades, mean R +0.069, c2 halves 1534 --
  s5 opt     c2 on  risk 0.25%          : return    +34.3 % | MTM maxDD  -13.1 % | worst vs start   +0.9 % | STOP first never | DD>15 % from peak first never
  s5 opt     c2 on  risk 0.35%          : return    +50.6 % | MTM maxDD  -17.9 % | worst vs start   +1.2 % | STOP first never | DD>15 % from peak first 2026-02-16
  s5 opt     c2 off risk 0.25%          : return    +62.2 % | MTM maxDD  -15.9 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2026-03-04
  s5 opt     c2 off risk 0.35%          : return    +95.7 % | MTM maxDD  -21.6 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s6 pess: 2229 trades, mean R +0.130, c2 halves 1132 --
  s6 pess    c2 on  risk 0.25%          : return    +46.4 % | MTM maxDD  -18.9 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2026-03-12
  s6 pess    c2 on  risk 0.35%          : return    +69.8 % | MTM maxDD  -25.5 % | worst vs start   -2.1 % | STOP first never | DD>15 % from peak first 2025-12-28
  s6 pess    c2 off risk 0.25%          : return   +103.5 % | MTM maxDD  -19.7 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-03-05
  s6 pess    c2 off risk 0.35%          : return   +168.2 % | MTM maxDD  -26.6 % | worst vs start   -3.6 % | STOP first never | DD>15 % from peak first 2025-06-20
-- s6 opt: 2222 trades, mean R +0.144, c2 halves 1126 --
  s6 opt     c2 on  risk 0.25%          : return    +53.7 % | MTM maxDD  -17.1 % | worst vs start   -1.4 % | STOP first never | DD>15 % from peak first 2026-05-03
  s6 opt     c2 on  risk 0.35%          : return    +81.7 % | MTM maxDD  -23.1 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2026-02-11
  s6 opt     c2 off risk 0.25%          : return   +119.2 % | MTM maxDD  -17.0 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-05-04
  s6 opt     c2 off risk 0.35%          : return   +197.7 % | MTM maxDD  -23.1 % | worst vs start   -3.6 % | STOP first never | DD>15 % from peak first 2025-06-20
```

### Run 2026-11-20 09:09 UTC (chat message ids 2982..2999, 18 message(s))
```
REPORT ONLY (MONTHLY_REPORT_ONLY=true; no fit, no gates, nothing published): === T1.5 SPOT xs1-ref WALK-FORWARD REPORT ===
64 coins
train_q95 thresholds, purge>=48h, quarterly folds, vol24 >= 5M$ tier, portfolio cap 5, risk 0.25%/trade, label cost 0.0008
PORTFOLIO n=2517 meanR=+0.119 SE=0.027 win=43% PF=1.21 /mo=105.2 maxDD=-16.4% maxDD(MTM)=-16.6% return=+108% Calmar=6.518
by half: 2024H2: n=103 0.2954 | 2025H1: n=570 0.1199 | 2025H2: n=610 0.1277 | 2026H1: n=698 0.0438 | 2026H2: n=536 0.1714
long/short: long: n=1202 0.0904 | short: n=1315 0.1448
folds: 1: thrL 0.189 thrS 0.358 rate 0.0817 | 2: thrL 0.240 thrS 0.357 rate 0.0867 | 3: thrL 0.255 thrS 0.391 rate 0.1037 | 4: thrL 0.239 thrS 0.331 rate 0.0778 | 5: thrL 0.244 thrS 0.336 rate 0.1333 | 6: thrL 0.177 thrS 0.306 rate 0.091 | 7: thrL 0.173 thrS 0.306 rate 0.1358 | 8: thrL 0.159 thrS 0.275 rate 0.1095
LIVE SETUP (descriptive, not a verdict): the walk-forward signals (vol24 >= 5M$) traded like the live bot: plan TP1, cap 5, one position per coin, label cost; 3722 trades (155.6/month), mean R +0.037 (SE 0.016), win 55 %, c2 halved 2009 of them
  risk 1% per trade, c2 on: return +88.0 %, maxDD realised -49.8 %, MTM maxDD -50.7 % (equity %; the bot's equity stop is 15 %)
  risk 1% per trade, c2 off: return +229.0 %, maxDD realised -51.1 %, MTM maxDD -52.0 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 on: return +19.5 %, maxDD realised -15.0 %, MTM maxDD -15.4 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 off: return +39.3 %, maxDD realised -15.4 %, MTM maxDD -15.5 % (equity %; the bot's equity stop is 15 %)
DECISION TABLE (descriptive, not a verdict) - the LIVE SPOT setup: the xs1 walk-forward signals (vol24 >= 5M$, 62834 signals), cap 5, one position per coin, label cost, plan legs without maker rebate. Per cell: compounded return | MTM maxDD in equity % (peak to trough) | worst equity vs the START | the date the bot's 15 % stop (equity below 85 % of the START baseline) would FIRST have fired | the date the drawdown from the PEAK first exceeded 15 %.
-- plan TP1: 3722 trades (155.6/month), mean R +0.037, c2 halves 2009 of them --
  TP1     c2 on  risk 0.25%: return    +19.5 % | MTM maxDD  -15.4 % | worst vs start   +0.4 % | STOP first never | DD>15 % from peak first 2026-08-13
  TP1     c2 on  risk 0.35%: return    +27.8 % | MTM maxDD  -21.0 % | worst vs start   +0.6 % | STOP first never | DD>15 % from peak first 2026-02-11
  TP1     c2 on  risk  0.5%: return    +40.8 % | MTM maxDD  -28.8 % | worst vs start   +0.8 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP1     c2 on  risk 0.75%: return    +63.8 % | MTM maxDD  -40.6 % | worst vs start   +1.1 % | STOP first never | DD>15 % from peak first 2025-05-29
  TP1     c2 on  risk    1%: return    +88.0 % | MTM maxDD  -50.7 % | worst vs start   +1.4 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1     c2 off risk 0.25%: return    +39.3 % | MTM maxDD  -15.5 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1     c2 off risk 0.35%: return    +58.0 % | MTM maxDD  -21.2 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP1     c2 off risk  0.5%: return    +89.7 % | MTM maxDD  -29.3 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2025-06-07
TP1     c2 off risk 0.75%: return   +152.6 % | MTM maxDD  -41.5 % | worst vs start   -3.4 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP1     c2 off risk    1%: return   +229.0 % | MTM maxDD  -52.0 % | worst vs start   -4.7 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: 2517 trades (105.2/month), mean R +0.093, c2 halves 1332 of them --
  TP2     c2 on  risk 0.25%: return    +40.0 % | MTM maxDD  -13.8 % | worst vs start   +0.9 % | STOP first never | DD>15 % from peak first never
  TP2     c2 on  risk 0.35%: return    +59.7 % | MTM maxDD  -18.8 % | worst vs start   +1.2 % | STOP first never | DD>15 % from peak first 2026-02-21
  TP2     c2 on  risk  0.5%: return    +93.9 % | MTM maxDD  -25.9 % | worst vs start   +1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2     c2 on  risk 0.75%: return   +165.4 % | MTM maxDD  -36.5 % | worst vs start   +2.6 % | STOP first never | DD>15 % from peak first 2025-05-31
  TP2     c2 on  risk    1%: return   +259.1 % | MTM maxDD  -45.7 % | worst vs start   +3.4 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2     c2 off risk 0.25%: return    +78.1 % | MTM maxDD  -14.3 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first never
  TP2     c2 off risk 0.35%: return   +123.2 % | MTM maxDD  -19.5 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2     c2 off risk  0.5%: return   +211.4 % | MTM maxDD  -26.8 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2     c2 off risk 0.75%: return   +434.1 % | MTM maxDD  -37.6 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-02-14
  TP2     c2 off risk    1%: return   +798.9 % | MTM maxDD  -47.0 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2024-12-18
-- plan TP3: 2191 trades (91.6/month), mean R +0.125, c2 halves 1117 of them --
  TP3     c2 on  risk 0.25%: return    +45.9 % | MTM maxDD  -13.3 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first never
  TP3     c2 on  risk 0.35%: return    +69.1 % | MTM maxDD  -18.2 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP3     c2 on  risk  0.5%: return   +110.3 % | MTM maxDD  -25.1 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP3     c2 on  risk 0.75%: return   +199.3 % | MTM maxDD  -35.4 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3     c2 on  risk    1%: return   +321.0 % | MTM maxDD  -44.5 % | worst vs start   -3.2 % | STOP first never | DD>15 % from peak first 2025-02-14
  TP3     c2 off risk 0.25%: return    +96.1 % | MTM maxDD  -13.3 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first never
  TP3     c2 off risk 0.35%: return   +155.3 % | MTM maxDD  -18.2 % | worst vs start   -2.8 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP3     c2 off risk  0.5%: return   +276.8 % | MTM maxDD  -25.2 % | worst vs start   -3.9 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP3     c2 off risk 0.75%: return   +609.3 % | MTM maxDD  -35.8 % | worst vs start   -5.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP3     c2 off risk    1%: return  +1208.3 % | MTM maxDD  -45.1 % | worst vs start   -7.9 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: 2191 trades (91.6/month), mean R +0.153, c2 halves 1117 of them --
  CURRENT c2 on  risk 0.25%: return    +60.6 % | MTM maxDD  -14.3 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first never
  CURRENT c2 on  risk 0.35%: return    +93.3 % | MTM maxDD  -19.5 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2026-03-04
  CURRENT c2 on  risk  0.5%: return   +153.7 % | MTM maxDD  -26.8 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2025-06-16
  CURRENT c2 on  risk 0.75%: return   +294.0 % | MTM maxDD  -37.7 % | worst vs start   -3.5 % | STOP first never | DD>15 % from peak first 2025-02-16
  CURRENT c2 on  risk    1%: return   +501.8 % | MTM maxDD  -47.2 % | worst vs start   -4.7 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT c2 off risk 0.25%: return   +127.9 % | MTM maxDD  -14.7 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first never
  CURRENT c2 off risk 0.35%: return   +214.4 % | MTM maxDD  -20.1 % | worst vs start   -3.3 % | STOP first never | DD>15 % from peak first 2025-06-20
  CURRENT c2 off risk  0.5%: return   +404.9 % | MTM maxDD  -27.7 % | worst vs start   -4.7 % | STOP first never | DD>15 % from peak first 2025-06-07
  CURRENT c2 off risk 0.75%: return   +987.2 % | MTM maxDD  -39.1 % | worst vs start   -7.1 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT c2 off risk    1%: return  +2175.5 % | MTM maxDD  -49.0 % | worst vs start   -9.5 % | STOP first never | DD>15 % from peak first 2024-12-11
FUNDING (descriptive, report only): historical USD-M funding rates from the data.binance.vision monthly archive (no REST), charged to every trade by holding time and side (a long pays a positive rate, a short receives it), in R at the trade's own 1R; the full notional is charged for the whole hold (conservative for plans that close half early). 61 of 64 coins have a perpetual funding file; data until 2026-10-31; 91.9 % of the TP1 trades lie fully inside the covered period (the rest pay 0 for the missing weeks: understated for the newest trades).
-- plan TP1: mean funding cost +0.0006 R per trade (positive = a cost); mean R without funding +0.037, WITH funding +0.036 --
  TP1 +fund  c2 on  risk 0.25%          : return    +18.8 % | MTM maxDD  -15.7 % | worst vs start   +0.4 % | STOP first never | DD>15 % from peak first 2026-08-06
  TP1 +fund  c2 on  risk 0.35%          : return    +26.8 % | MTM maxDD  -21.4 % | worst vs start   +0.5 % | STOP first never | DD>15 % from peak first 2026-02-11
  TP1 +fund  c2 on  risk 0.5%           : return    +39.3 % | MTM maxDD  -29.4 % | worst vs start   +0.7 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP1 +fund  c2 on  risk 0.75%          : return    +61.1 % | MTM maxDD  -41.3 % | worst vs start   +1.0 % | STOP first never | DD>15 % from peak first 2025-05-29
  TP1 +fund  c2 on  risk 1%             : return    +83.9 % | MTM maxDD  -51.5 % | worst vs start   +1.3 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP1 +fund  c2 off risk 0.25%          : return    +38.0 % | MTM maxDD  -16.0 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1 +fund  c2 off risk 0.35%          : return    +55.9 % | MTM maxDD  -21.9 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
TP1 +fund  c2 off risk 0.5%           : return    +86.1 % | MTM maxDD  -30.1 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP1 +fund  c2 off risk 0.75%          : return   +145.5 % | MTM maxDD  -42.5 % | worst vs start   -3.6 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP1 +fund  c2 off risk 1%             : return   +216.8 % | MTM maxDD  -53.2 % | worst vs start   -4.9 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: mean funding cost +0.0012 R per trade (positive = a cost); mean R without funding +0.093, WITH funding +0.092 --
  TP2 +fund  c2 on  risk 0.25%          : return    +39.0 % | MTM maxDD  -14.1 % | worst vs start   +0.8 % | STOP first never | DD>15 % from peak first never
  TP2 +fund  c2 on  risk 0.35%          : return    +58.1 % | MTM maxDD  -19.2 % | worst vs start   +1.1 % | STOP first never | DD>15 % from peak first 2026-02-21
  TP2 +fund  c2 on  risk 0.5%           : return    +91.0 % | MTM maxDD  -26.4 % | worst vs start   +1.6 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2 +fund  c2 on  risk 0.75%          : return   +159.6 % | MTM maxDD  -37.1 % | worst vs start   +2.3 % | STOP first never | DD>15 % from peak first 2025-05-31
  TP2 +fund  c2 on  risk 1%             : return   +248.7 % | MTM maxDD  -46.4 % | worst vs start   +3.1 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2 +fund  c2 off risk 0.25%          : return    +76.4 % | MTM maxDD  -14.4 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first never
  TP2 +fund  c2 off risk 0.35%          : return   +120.1 % | MTM maxDD  -19.6 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 +fund  c2 off risk 0.5%           : return   +205.2 % | MTM maxDD  -26.9 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2 +fund  c2 off risk 0.75%          : return   +418.3 % | MTM maxDD  -37.8 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2025-02-21
  TP2 +fund  c2 off risk 1%             : return   +763.8 % | MTM maxDD  -47.3 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2024-12-15
-- plan TP3: mean funding cost +0.0017 R per trade (positive = a cost); mean R without funding +0.125, WITH funding +0.122 --
  TP3 +fund  c2 on  risk 0.25%          : return    +44.6 % | MTM maxDD  -13.6 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first never
  TP3 +fund  c2 on  risk 0.35%          : return    +67.0 % | MTM maxDD  -18.6 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP3 +fund  c2 on  risk 0.5%           : return   +106.4 % | MTM maxDD  -25.6 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP3 +fund  c2 on  risk 0.75%          : return   +191.2 % | MTM maxDD  -36.1 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3 +fund  c2 on  risk 1%             : return   +305.9 % | MTM maxDD  -45.3 % | worst vs start   -3.5 % | STOP first never | DD>15 % from peak first 2025-02-14
  TP3 +fund  c2 off risk 0.25%          : return    +93.7 % | MTM maxDD  -13.7 % | worst vs start   -2.1 % | STOP first never | DD>15 % from peak first never
  TP3 +fund  c2 off risk 0.35%          : return   +150.9 % | MTM maxDD  -18.7 % | worst vs start   -2.9 % | STOP first never | DD>15 % from peak first 2025-06-21
TP3 +fund  c2 off risk 0.5%           : return   +267.5 % | MTM maxDD  -25.8 % | worst vs start   -4.2 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP3 +fund  c2 off risk 0.75%          : return   +583.4 % | MTM maxDD  -36.5 % | worst vs start   -6.3 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP3 +fund  c2 off risk 1%             : return  +1145.1 % | MTM maxDD  -45.9 % | worst vs start   -8.3 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: mean funding cost +0.0017 R per trade (positive = a cost); mean R without funding +0.153, WITH funding +0.151 --
  CURRENT +fund c2 on  risk 0.25%       : return    +59.2 % | MTM maxDD  -14.6 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first never
  CURRENT +fund c2 on  risk 0.35%       : return    +90.8 % | MTM maxDD  -19.9 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2026-03-04
  CURRENT +fund c2 on  risk 0.5%        : return   +149.1 % | MTM maxDD  -27.4 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2025-06-16
  CURRENT +fund c2 on  risk 0.75%       : return   +283.4 % | MTM maxDD  -38.5 % | worst vs start   -3.7 % | STOP first never | DD>15 % from peak first 2025-02-16
  CURRENT +fund c2 on  risk 1%          : return   +480.2 % | MTM maxDD  -48.0 % | worst vs start   -5.0 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT +fund c2 off risk 0.25%       : return   +125.1 % | MTM maxDD  -15.1 % | worst vs start   -2.5 % | STOP first never | DD>15 % from peak first 2026-05-07
  CURRENT +fund c2 off risk 0.35%       : return   +209.0 % | MTM maxDD  -20.6 % | worst vs start   -3.5 % | STOP first never | DD>15 % from peak first 2025-06-20
  CURRENT +fund c2 off risk 0.5%        : return   +392.5 % | MTM maxDD  -28.3 % | worst vs start   -4.9 % | STOP first never | DD>15 % from peak first 2025-06-07
  CURRENT +fund c2 off risk 0.75%       : return   +947.5 % | MTM maxDD  -39.8 % | worst vs start   -7.4 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT +fund c2 off risk 1%          : return  +2065.8 % | MTM maxDD  -49.8 % | worst vs start   -9.9 % | STOP first never | DD>15 % from peak first 2024-12-11
ROLLING-START RISK (descriptive, report only): a fresh book (cap 5) from every WEEKLY start date in the walk-forward span (10920..28392 h); the equity (MTM) is followed 6 months forward and to the end of the span; the bot's stop = equity below 85 % of the START. Per cell: the share of starts where the stop fires, the minimum equity vs the start (median / worst over starts) and the final return (median / worst). No funding.
-- plan TP1: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP1     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.8 %, worst  -13.5 % | final return median    +1.7 %, worst   -10.6 %
  TP1     6 months forward         c2 on  risk 0.35%          : stop fires in   7.7 % of 78 starts | min equity vs start median   -6.7 %, worst  -18.5 % | final return median    +2.2 %, worst   -14.7 %
  TP1     6 months forward         c2 on  risk 0.5%           : stop fires in  23.1 % of 78 starts | min equity vs start median   -9.6 %, worst  -25.5 % | final return median    +3.0 %, worst   -20.4 %
TP1     6 months forward         c2 on  risk 1%             : stop fires in  62.8 % of 78 starts | min equity vs start median  -19.3 %, worst  -45.3 % | final return median    +4.7 %, worst   -37.6 %
  TP1     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.6 %, worst  -14.4 % | final return median    +6.7 %, worst   -11.1 %
  TP1     6 months forward         c2 off risk 0.35%          : stop fires in  15.4 % of 78 starts | min equity vs start median   -6.5 %, worst  -19.7 % | final return median    +9.4 %, worst   -15.3 %
  TP1     6 months forward         c2 off risk 0.5%           : stop fires in  33.3 % of 78 starts | min equity vs start median   -9.4 %, worst  -27.2 % | final return median   +13.3 %, worst   -21.4 %
  TP1     6 months forward         c2 off risk 1%             : stop fires in  61.5 % of 78 starts | min equity vs start median  -19.2 %, worst  -48.3 % | final return median   +25.6 %, worst   -39.8 %
  TP1     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -4.8 %, worst  -14.9 % | final return median    +8.0 %, worst    -2.7 %
  TP1     to the end of the span   c2 on  risk 0.35%          : stop fires in  15.4 % of 104 starts | min equity vs start median   -6.7 %, worst  -20.4 % | final return median   +11.2 %, worst    -4.0 %
  TP1     to the end of the span   c2 on  risk 0.5%           : stop fires in  26.0 % of 104 starts | min equity vs start median   -9.6 %, worst  -28.1 % | final return median   +15.8 %, worst    -6.1 %
  TP1     to the end of the span   c2 on  risk 1%             : stop fires in  70.2 % of 104 starts | min equity vs start median  -20.2 %, worst  -49.5 % | final return median   +32.0 %, worst   -14.5 %
  TP1     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -4.5 %, worst  -14.4 % | final return median   +16.6 %, worst    +3.4 %
  TP1     to the end of the span   c2 off risk 0.35%          : stop fires in  12.5 % of 104 starts | min equity vs start median   -6.3 %, worst  -19.8 % | final return median   +23.7 %, worst    +4.8 %
  TP1     to the end of the span   c2 off risk 0.5%           : stop fires in  30.8 % of 104 starts | min equity vs start median   -9.1 %, worst  -27.5 % | final return median   +34.8 %, worst    +6.9 %
  TP1     to the end of the span   c2 off risk 1%             : stop fires in  61.5 % of 104 starts | min equity vs start median  -18.2 %, worst  -49.6 % | final return median   +74.0 %, worst    +9.4 %
-- plan TP2: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.7 %, worst  -13.5 % | final return median    +5.5 %, worst   -10.6 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -5.2 %, worst  -18.4 % | final return median    +7.8 %, worst   -14.6 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  20.5 % of 78 starts | min equity vs start median   -7.4 %, worst  -25.4 % | final return median   +11.1 %, worst   -20.3 %
TP2     6 months forward         c2 on  risk 1%             : stop fires in  50.0 % of 78 starts | min equity vs start median  -14.7 %, worst  -45.0 % | final return median   +22.0 %, worst   -37.3 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.6 %, worst  -14.0 % | final return median   +11.9 %, worst    -8.7 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.0 %, worst  -19.1 % | final return median   +16.9 %, worst   -12.1 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.1 %, worst  -26.3 % | final return median   +24.6 %, worst   -17.1 %
  TP2     6 months forward         c2 off risk 1%             : stop fires in  48.7 % of 78 starts | min equity vs start median  -14.0 %, worst  -46.4 % | final return median   +52.3 %, worst   -32.6 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.9 %, worst  -13.5 % | final return median   +17.5 %, worst    +3.3 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   9.6 % of 104 starts | min equity vs start median   -4.1 %, worst  -18.4 % | final return median   +25.3 %, worst    +4.6 %
  TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.9 %, worst  -25.4 % | final return median   +37.7 %, worst    +6.7 %
  TP2     to the end of the span   c2 on  risk 1%             : stop fires in  45.2 % of 104 starts | min equity vs start median  -12.1 %, worst  -45.0 % | final return median   +86.4 %, worst   +13.7 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.0 %, worst  -14.0 % | final return median   +29.7 %, worst    +3.5 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -4.2 %, worst  -19.1 % | final return median   +43.5 %, worst    +5.0 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  17.3 % of 104 starts | min equity vs start median   -5.9 %, worst  -26.3 % | final return median   +66.8 %, worst    +7.2 %
  TP2     to the end of the span   c2 off risk 1%             : stop fires in  41.3 % of 104 starts | min equity vs start median  -11.6 %, worst  -46.4 % | final return median  +171.8 %, worst   +14.8 %
-- plan TP3: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP3     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -2.9 %, worst  -13.1 % | final return median    +6.7 %, worst   -10.2 %
  TP3     6 months forward         c2 on  risk 0.35%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -4.1 %, worst  -18.0 % | final return median    +9.4 %, worst   -14.1 %
  TP3     6 months forward         c2 on  risk 0.5%           : stop fires in  16.7 % of 78 starts | min equity vs start median   -5.8 %, worst  -24.8 % | final return median   +13.4 %, worst   -19.6 %
TP3     6 months forward         c2 on  risk 1%             : stop fires in  42.3 % of 78 starts | min equity vs start median  -11.8 %, worst  -44.1 % | final return median   +27.2 %, worst   -36.3 %
  TP3     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.5 %, worst  -13.5 % | final return median   +14.2 %, worst    -8.5 %
  TP3     6 months forward         c2 off risk 0.35%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -4.9 %, worst  -18.5 % | final return median   +20.3 %, worst   -11.9 %
  TP3     6 months forward         c2 off risk 0.5%           : stop fires in  19.2 % of 78 starts | min equity vs start median   -6.9 %, worst  -25.5 % | final return median   +29.9 %, worst   -16.8 %
  TP3     6 months forward         c2 off risk 1%             : stop fires in  44.9 % of 78 starts | min equity vs start median  -13.6 %, worst  -45.6 % | final return median   +65.7 %, worst   -32.2 %
  TP3     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.4 %, worst  -13.1 % | final return median   +19.7 %, worst    +2.4 %
  TP3     to the end of the span   c2 on  risk 0.35%          : stop fires in   3.8 % of 104 starts | min equity vs start median   -3.4 %, worst  -18.0 % | final return median   +28.4 %, worst    +3.4 %
  TP3     to the end of the span   c2 on  risk 0.5%           : stop fires in  13.5 % of 104 starts | min equity vs start median   -5.0 %, worst  -24.8 % | final return median   +42.6 %, worst    +4.9 %
  TP3     to the end of the span   c2 on  risk 1%             : stop fires in  36.5 % of 104 starts | min equity vs start median  -10.0 %, worst  -44.1 % | final return median   +98.1 %, worst    +9.9 %
  TP3     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.8 %, worst  -13.5 % | final return median   +36.9 %, worst    +3.3 %
  TP3     to the end of the span   c2 off risk 0.35%          : stop fires in   3.8 % of 104 starts | min equity vs start median   -3.9 %, worst  -18.5 % | final return median   +54.8 %, worst    +4.6 %
  TP3     to the end of the span   c2 off risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.5 %, worst  -25.5 % | final return median   +85.9 %, worst    +6.6 %
  TP3     to the end of the span   c2 off risk 1%             : stop fires in  38.5 % of 104 starts | min equity vs start median  -10.9 %, worst  -45.6 % | final return median  +235.6 %, worst   +13.6 %
-- plan CURRENT: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  CURRENT 6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.4 %, worst  -13.9 % | final return median    +8.2 %, worst   -10.4 %
  CURRENT 6 months forward         c2 on  risk 0.35%          : stop fires in   5.1 % of 78 starts | min equity vs start median   -4.7 %, worst  -19.1 % | final return median   +11.6 %, worst   -14.3 %
  CURRENT 6 months forward         c2 on  risk 0.5%           : stop fires in  19.2 % of 78 starts | min equity vs start median   -6.7 %, worst  -26.2 % | final return median   +16.7 %, worst   -20.0 %
CURRENT 6 months forward         c2 on  risk 1%             : stop fires in  46.2 % of 78 starts | min equity vs start median  -13.1 %, worst  -46.5 % | final return median   +34.1 %, worst   -37.1 %
  CURRENT 6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.0 %, worst  -14.8 % | final return median   +17.4 %, worst    -8.9 %
  CURRENT 6 months forward         c2 off risk 0.35%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -5.6 %, worst  -20.2 % | final return median   +25.0 %, worst   -12.4 %
  CURRENT 6 months forward         c2 off risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.9 %, worst  -27.9 % | final return median   +37.0 %, worst   -17.6 %
  CURRENT 6 months forward         c2 off risk 1%             : stop fires in  51.3 % of 78 starts | min equity vs start median  -15.4 %, worst  -49.4 % | final return median   +82.9 %, worst   -34.0 %
  CURRENT to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.9 %, worst  -13.9 % | final return median   +23.7 %, worst    +3.0 %
  CURRENT to the end of the span   c2 on  risk 0.35%          : stop fires in   5.8 % of 104 starts | min equity vs start median   -4.1 %, worst  -19.1 % | final return median   +34.3 %, worst    +4.2 %
  CURRENT to the end of the span   c2 on  risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.8 %, worst  -26.2 % | final return median   +51.7 %, worst    +6.1 %
  CURRENT to the end of the span   c2 on  risk 1%             : stop fires in  39.4 % of 104 starts | min equity vs start median  -11.8 %, worst  -46.5 % | final return median  +124.7 %, worst   +12.5 %
  CURRENT to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.5 %, worst  -14.8 % | final return median   +44.8 %, worst    +4.1 %
  CURRENT to the end of the span   c2 off risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -4.9 %, worst  -20.2 % | final return median   +67.2 %, worst    +5.8 %
  CURRENT to the end of the span   c2 off risk 0.5%           : stop fires in  21.2 % of 104 starts | min equity vs start median   -6.9 %, worst  -27.9 % | final return median  +106.8 %, worst    +8.4 %
  CURRENT to the end of the span   c2 off risk 1%             : stop fires in  46.2 % of 104 starts | min equity vs start median  -13.5 %, worst  -49.4 % | final return median  +309.5 %, worst   +17.3 %
CAP 5 vs CAP 10 (descriptive, report only, plan TP2, risk 0.25 / 0.35 / 0.5 %, c2 off and on, no funding): the same walk-forward signals and the same simulator, only the portfolio cap (maximum concurrent positions, one per coin) differs. c2 keeps its definition (the 4th, 5th, ... concurrent same-direction position at half size), so at cap 10 it halves up to seven positions per side, not two. The cap 5 rows equal the decision table and the rolling-start block.
-- TP2 cap 5: 2517 trades, mean R +0.093, c2 halves 1332 --
  TP2 cap 5  c2 on  risk 0.25%          : return    +40.0 % | MTM maxDD  -13.8 % | worst vs start   +0.9 % | STOP first never | DD>15 % from peak first never
  TP2 cap 5  c2 on  risk 0.35%          : return    +59.7 % | MTM maxDD  -18.8 % | worst vs start   +1.2 % | STOP first never | DD>15 % from peak first 2026-02-21
TP2 cap 5  c2 on  risk 0.5%           : return    +93.9 % | MTM maxDD  -25.9 % | worst vs start   +1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
  TP2 cap 5  c2 off risk 0.25%          : return    +78.1 % | MTM maxDD  -14.3 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first never
  TP2 cap 5  c2 off risk 0.35%          : return   +123.2 % | MTM maxDD  -19.5 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 cap 5  c2 off risk 0.5%           : return   +211.4 % | MTM maxDD  -26.8 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2025-06-07
-- TP2 cap 10: 4342 trades, mean R +0.094, c2 halves 3276 --
  TP2 cap 10 c2 on  risk 0.25%          : return    +71.9 % | MTM maxDD  -14.6 % | worst vs start   -0.1 % | STOP first never | DD>15 % from peak first never
  TP2 cap 10 c2 on  risk 0.35%          : return   +112.6 % | MTM maxDD  -19.9 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 cap 10 c2 on  risk 0.5%           : return   +191.3 % | MTM maxDD  -27.4 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first 2025-06-08
  TP2 cap 10 c2 off risk 0.25%          : return   +172.8 % | MTM maxDD  -18.2 % | worst vs start   -2.7 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 cap 10 c2 off risk 0.35%          : return   +303.8 % | MTM maxDD  -24.6 % | worst vs start   -3.8 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP2 cap 10 c2 off risk 0.5%           : return   +620.3 % | MTM maxDD  -33.5 % | worst vs start   -5.4 % | STOP first never | DD>15 % from peak first 2024-12-18
-- plan TP2 cap 5: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.7 %, worst  -13.5 % | final return median    +5.5 %, worst   -10.6 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -5.2 %, worst  -18.4 % | final return median    +7.8 %, worst   -14.6 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  20.5 % of 78 starts | min equity vs start median   -7.4 %, worst  -25.4 % | final return median   +11.1 %, worst   -20.3 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.6 %, worst  -14.0 % | final return median   +11.9 %, worst    -8.7 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.0 %, worst  -19.1 % | final return median   +16.9 %, worst   -12.1 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.1 %, worst  -26.3 % | final return median   +24.6 %, worst   -17.1 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -2.9 %, worst  -13.5 % | final return median   +17.5 %, worst    +3.3 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   9.6 % of 104 starts | min equity vs start median   -4.1 %, worst  -18.4 % | final return median   +25.3 %, worst    +4.6 %
TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  15.4 % of 104 starts | min equity vs start median   -5.9 %, worst  -25.4 % | final return median   +37.7 %, worst    +6.7 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.0 %, worst  -14.0 % | final return median   +29.7 %, worst    +3.5 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -4.2 %, worst  -19.1 % | final return median   +43.5 %, worst    +5.0 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  17.3 % of 104 starts | min equity vs start median   -5.9 %, worst  -26.3 % | final return median   +66.8 %, worst    +7.2 %
-- plan TP2 cap 10: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.9 %, worst  -14.4 % | final return median   +13.6 %, worst   -10.4 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.4 %, worst  -19.6 % | final return median   +19.4 %, worst   -14.4 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  21.8 % of 78 starts | min equity vs start median   -7.7 %, worst  -27.0 % | final return median   +28.6 %, worst   -20.1 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   2.6 % of 78 starts | min equity vs start median   -5.2 %, worst  -18.0 % | final return median   +24.6 %, worst   -10.7 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in  12.8 % of 78 starts | min equity vs start median   -7.2 %, worst  -24.4 % | final return median   +35.8 %, worst   -14.9 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  26.9 % of 78 starts | min equity vs start median  -10.2 %, worst  -33.3 % | final return median   +54.0 %, worst   -21.0 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.4 %, worst  -14.5 % | final return median   +22.9 %, worst    +1.9 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   5.8 % of 104 starts | min equity vs start median   -4.8 %, worst  -19.8 % | final return median   +33.3 %, worst    +2.6 %
  TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  18.3 % of 104 starts | min equity vs start median   -6.8 %, worst  -27.2 % | final return median   +50.5 %, worst    +3.8 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   1.9 % of 104 starts | min equity vs start median   -4.5 %, worst  -18.0 % | final return median   +44.9 %, worst    +2.3 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in  11.5 % of 104 starts | min equity vs start median   -6.3 %, worst  -24.4 % | final return median   +67.6 %, worst    +3.3 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  25.0 % of 104 starts | min equity vs start median   -8.9 %, worst  -33.3 % | final return median  +107.6 %, worst    +4.7 %
BOT MONEY CAPS at cap 10 (descriptive, report only): balance 305$ (fixed), leverage 10x, MAX_TOTAL_MARGIN 200$, MAX_NOTIONAL_PER_TRADE 300$; sizing as trades.sizing (risk $ = balance x risk, notional = risk $ / (1R / entry), margin = notional / leverage); a trade is skipped when its notional is above the notional cap, else when the margin in use + its own margin is above the margin cap (execution.py order). 'pos 6-10' = trades that would be the 6th..10th open position. First-order: a skipped trade frees no slot for a later signal; exchange minimum notionals are ignored. NOTE the live bot's own position limit MAX_OPEN_LIVE (config default 3, Railway value not visible here) comes before all of this.
  TP1      risk 0.25% c2 off     : 6250 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 4057 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 25.6$ p95 57.9$ max 291.9$ | margin in use median 14.5$ max 70.6$ | max open 10
  TP1      risk 0.25% c2 on      : 6250 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 4057 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 14.5$ p95 41.4$ max 291.9$ | margin in use median 9.3$ max 42.8$ | max open 10
  TP1      risk 0.35% c2 off     : 6250 trades | blocked  0.05 % (notional cap  0.05 %, margin cap  0.00 %) | pos 6-10: 4057 trades, blocked 0.05 % (pos 1-5: 0.05 %) | notional median 35.8$ p95 81.1$ max 408.7$ | margin in use median 20.3$ max 92.6$ | max open 10
  TP1      risk 0.35% c2 on      : 6250 trades | blocked  0.03 % (notional cap  0.03 %, margin cap  0.00 %) | pos 6-10: 4057 trades, blocked 0.02 % (pos 1-5: 0.05 %) | notional median 20.3$ p95 57.9$ max 408.7$ | margin in use median 13.1$ max 59.9$ | max open 10
  TP1      risk 0.5% c2 off      : 6250 trades | blocked  0.24 % (notional cap  0.24 %, margin cap  0.00 %) | pos 6-10: 4054 trades, blocked 0.30 % (pos 1-5: 0.14 %) | notional median 51.1$ p95 115.8$ max 583.9$ | margin in use median 28.9$ max 104.7$ | max open 10
  TP1      risk 0.5% c2 on       : 6250 trades | blocked  0.06 % (notional cap  0.06 %, margin cap  0.00 %) | pos 6-10: 4054 trades, blocked 0.02 % (pos 1-5: 0.14 %) | notional median 29.0$ p95 82.8$ max 583.9$ | margin in use median 18.7$ max 70.6$ | max open 10
  TP1      risk 1% c2 off        : 6250 trades | blocked  2.05 % (notional cap  2.05 %, margin cap  0.00 %) | pos 6-10: 4012 trades, blocked 1.89 % (pos 1-5: 2.32 %) | notional median 102.2$ p95 231.6$ max 1167.8$ | margin in use median 55.8$ max 170.0$ | max open 10
  TP1      risk 1% c2 on         : 6250 trades | blocked  0.80 % (notional cap  0.80 %, margin cap  0.00 %) | pos 6-10: 4038 trades, blocked 0.35 % (pos 1-5: 1.63 %) | notional median 58.1$ p95 165.5$ max 1167.8$ | margin in use median 36.8$ max 133.1$ | max open 10
  TP2      risk 0.25% c2 off     : 4342 trades | blocked  0.02 % (notional cap  0.02 %, margin cap  0.00 %) | pos 6-10: 2919 trades, blocked 0.03 % (pos 1-5: 0.00 %) | notional median 25.6$ p95 57.5$ max 301.8$ | margin in use median 15.3$ max 65.0$ | max open 10
  TP2      risk 0.25% c2 on      : 4342 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2920 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 14.6$ p95 41.8$ max 291.9$ | margin in use median 10.0$ max 46.2$ | max open 10
TP2      risk 0.35% c2 off     : 4342 trades | blocked  0.09 % (notional cap  0.09 %, margin cap  0.00 %) | pos 6-10: 2918 trades, blocked 0.10 % (pos 1-5: 0.07 %) | notional median 35.8$ p95 80.4$ max 422.5$ | margin in use median 21.4$ max 91.0$ | max open 10
  TP2      risk 0.35% c2 on      : 4342 trades | blocked  0.05 % (notional cap  0.05 %, margin cap  0.00 %) | pos 6-10: 2919 trades, blocked 0.03 % (pos 1-5: 0.07 %) | notional median 20.5$ p95 58.6$ max 408.7$ | margin in use median 13.9$ max 64.7$ | max open 10
  TP2      risk 0.5% c2 off      : 4342 trades | blocked  0.28 % (notional cap  0.28 %, margin cap  0.00 %) | pos 6-10: 2917 trades, blocked 0.31 % (pos 1-5: 0.21 %) | notional median 51.1$ p95 114.9$ max 603.6$ | margin in use median 30.5$ max 104.8$ | max open 10
  TP2      risk 0.5% c2 on       : 4342 trades | blocked  0.12 % (notional cap  0.12 %, margin cap  0.00 %) | pos 6-10: 2917 trades, blocked 0.07 % (pos 1-5: 0.21 %) | notional median 29.3$ p95 83.7$ max 583.9$ | margin in use median 19.8$ max 82.8$ | max open 10
  TP2      risk 1% c2 off        : 4342 trades | blocked  2.16 % (notional cap  2.16 %, margin cap  0.00 %) | pos 6-10: 2887 trades, blocked 2.08 % (pos 1-5: 2.34 %) | notional median 102.2$ p95 229.8$ max 1207.2$ | margin in use median 58.8$ max 170.3$ | max open 10
  TP2      risk 1% c2 on         : 4342 trades | blocked  0.94 % (notional cap  0.94 %, margin cap  0.00 %) | pos 6-10: 2898 trades, blocked 0.45 % (pos 1-5: 1.94 %) | notional median 58.5$ p95 167.3$ max 1167.8$ | margin in use median 38.8$ max 127.9$ | max open 10
  TP3      risk 0.25% c2 off     : 3829 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2603 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 25.5$ p95 57.8$ max 291.9$ | margin in use median 15.8$ max 68.3$ | max open 10
  TP3      risk 0.25% c2 on      : 3829 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2603 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 14.7$ p95 42.4$ max 291.9$ | margin in use median 10.2$ max 42.3$ | max open 10
  TP3      risk 0.35% c2 off     : 3829 trades | blocked  0.08 % (notional cap  0.08 %, margin cap  0.00 %) | pos 6-10: 2602 trades, blocked 0.08 % (pos 1-5: 0.08 %) | notional median 35.7$ p95 80.9$ max 408.7$ | margin in use median 22.0$ max 91.1$ | max open 10
  TP3      risk 0.35% c2 on      : 3829 trades | blocked  0.05 % (notional cap  0.05 %, margin cap  0.00 %) | pos 6-10: 2602 trades, blocked 0.04 % (pos 1-5: 0.08 %) | notional median 20.5$ p95 59.3$ max 408.7$ | margin in use median 14.3$ max 59.2$ | max open 10
  TP3      risk 0.5% c2 off      : 3829 trades | blocked  0.31 % (notional cap  0.31 %, margin cap  0.00 %) | pos 6-10: 2600 trades, blocked 0.35 % (pos 1-5: 0.24 %) | notional median 51.1$ p95 115.6$ max 583.9$ | margin in use median 31.3$ max 108.9$ | max open 10
  TP3      risk 0.5% c2 on       : 3829 trades | blocked  0.10 % (notional cap  0.10 %, margin cap  0.00 %) | pos 6-10: 2601 trades, blocked 0.04 % (pos 1-5: 0.24 %) | notional median 29.3$ p95 84.7$ max 583.9$ | margin in use median 20.3$ max 76.9$ | max open 10
  TP3      risk 1% c2 off        : 3829 trades | blocked  2.30 % (notional cap  2.30 %, margin cap  0.00 %) | pos 6-10: 2572 trades, blocked 2.18 % (pos 1-5: 2.55 %) | notional median 102.1$ p95 231.1$ max 1167.8$ | margin in use median 60.4$ max 169.4$ | max open 10
TP3      risk 1% c2 on         : 3829 trades | blocked  0.97 % (notional cap  0.97 %, margin cap  0.00 %) | pos 6-10: 2584 trades, blocked 0.54 % (pos 1-5: 1.85 %) | notional median 58.7$ p95 169.5$ max 1167.8$ | margin in use median 40.0$ max 127.9$ | max open 10
  CURRENT  risk 0.25% c2 off     : 3829 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2603 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 25.5$ p95 57.8$ max 291.9$ | margin in use median 15.8$ max 68.3$ | max open 10
  CURRENT  risk 0.25% c2 on      : 3829 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2603 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 14.7$ p95 42.4$ max 291.9$ | margin in use median 10.2$ max 42.3$ | max open 10
  CURRENT  risk 0.35% c2 off     : 3829 trades | blocked  0.08 % (notional cap  0.08 %, margin cap  0.00 %) | pos 6-10: 2602 trades, blocked 0.08 % (pos 1-5: 0.08 %) | notional median 35.7$ p95 80.9$ max 408.7$ | margin in use median 22.0$ max 91.1$ | max open 10
  CURRENT  risk 0.35% c2 on      : 3829 trades | blocked  0.05 % (notional cap  0.05 %, margin cap  0.00 %) | pos 6-10: 2602 trades, blocked 0.04 % (pos 1-5: 0.08 %) | notional median 20.5$ p95 59.3$ max 408.7$ | margin in use median 14.3$ max 59.2$ | max open 10
  CURRENT  risk 0.5% c2 off      : 3829 trades | blocked  0.31 % (notional cap  0.31 %, margin cap  0.00 %) | pos 6-10: 2600 trades, blocked 0.35 % (pos 1-5: 0.24 %) | notional median 51.1$ p95 115.6$ max 583.9$ | margin in use median 31.3$ max 108.9$ | max open 10
  CURRENT  risk 0.5% c2 on       : 3829 trades | blocked  0.10 % (notional cap  0.10 %, margin cap  0.00 %) | pos 6-10: 2601 trades, blocked 0.04 % (pos 1-5: 0.24 %) | notional median 29.3$ p95 84.7$ max 583.9$ | margin in use median 20.3$ max 76.9$ | max open 10
  CURRENT  risk 1% c2 off        : 3829 trades | blocked  2.30 % (notional cap  2.30 %, margin cap  0.00 %) | pos 6-10: 2572 trades, blocked 2.18 % (pos 1-5: 2.55 %) | notional median 102.1$ p95 231.1$ max 1167.8$ | margin in use median 60.4$ max 169.4$ | max open 10
  CURRENT  risk 1% c2 on         : 3829 trades | blocked  0.97 % (notional cap  0.97 %, margin cap  0.00 %) | pos 6-10: 2584 trades, blocked 0.54 % (pos 1-5: 1.85 %) | notional median 58.7$ p95 169.5$ max 1167.8$ | margin in use median 40.0$ max 127.9$ | max open 10
SL-TO-ENTRY VARIANTS on the live SPOT setup - EXPLORATORY, NOT PRE-REGISTERED, descriptive only (B1 was on futures and found no evidence for s1-s5): s1 = TP3 + SL to entry after TP1, s3 = CURRENT + SL to entry at +1R, s5 = TP2 + SL to entry after TP1 (as in PREREG_B1); s6 = NEW: CURRENT with the SL moved to ENTRY for the remaining half after the 2R (TP2) leg fills. "pess" = the moved SL is live inside the trigger bar (the worst-case same-bar rule), "opt" = from the next bar (bracket). Same cells as the decision table at 0.25 % and 0.35 % risk, no funding. References = the plain plans.
-- TP1: 3722 trades, mean R +0.037, c2 halves 2009 --
  TP1        c2 on  risk 0.25%          : return    +19.5 % | MTM maxDD  -15.4 % | worst vs start   +0.4 % | STOP first never | DD>15 % from peak first 2026-08-13
  TP1        c2 on  risk 0.35%          : return    +27.8 % | MTM maxDD  -21.0 % | worst vs start   +0.6 % | STOP first never | DD>15 % from peak first 2026-02-11
TP1        c2 off risk 0.25%          : return    +39.3 % | MTM maxDD  -15.5 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1        c2 off risk 0.35%          : return    +58.0 % | MTM maxDD  -21.2 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2025-06-20
-- TP2: 2517 trades, mean R +0.093, c2 halves 1332 --
  TP2        c2 on  risk 0.25%          : return    +40.0 % | MTM maxDD  -13.8 % | worst vs start   +0.9 % | STOP first never | DD>15 % from peak first never
  TP2        c2 on  risk 0.35%          : return    +59.7 % | MTM maxDD  -18.8 % | worst vs start   +1.2 % | STOP first never | DD>15 % from peak first 2026-02-21
  TP2        c2 off risk 0.25%          : return    +78.1 % | MTM maxDD  -14.3 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first never
  TP2        c2 off risk 0.35%          : return   +123.2 % | MTM maxDD  -19.5 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-21
-- TP3: 2191 trades, mean R +0.125, c2 halves 1117 --
  TP3        c2 on  risk 0.25%          : return    +45.9 % | MTM maxDD  -13.3 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first never
  TP3        c2 on  risk 0.35%          : return    +69.1 % | MTM maxDD  -18.2 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-04
  TP3        c2 off risk 0.25%          : return    +96.1 % | MTM maxDD  -13.3 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first never
  TP3        c2 off risk 0.35%          : return   +155.3 % | MTM maxDD  -18.2 % | worst vs start   -2.8 % | STOP first never | DD>15 % from peak first 2025-06-21
-- CURRENT: 2191 trades, mean R +0.153, c2 halves 1117 --
  CURRENT    c2 on  risk 0.25%          : return    +60.6 % | MTM maxDD  -14.3 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first never
  CURRENT    c2 on  risk 0.35%          : return    +93.3 % | MTM maxDD  -19.5 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2026-03-04
  CURRENT    c2 off risk 0.25%          : return   +127.9 % | MTM maxDD  -14.7 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first never
  CURRENT    c2 off risk 0.35%          : return   +214.4 % | MTM maxDD  -20.1 % | worst vs start   -3.3 % | STOP first never | DD>15 % from peak first 2025-06-20
-- s1 pess: 2621 trades, mean R +0.027, c2 halves 1379 --
  s1 pess    c2 on  risk 0.25%          : return     +3.7 % | MTM maxDD  -24.1 % | worst vs start   -6.4 % | STOP first never | DD>15 % from peak first 2026-02-06
  s1 pess    c2 on  risk 0.35%          : return     +4.9 % | MTM maxDD  -32.2 % | worst vs start   -9.1 % | STOP first never | DD>15 % from peak first 2026-01-12
  s1 pess    c2 off risk 0.25%          : return    +18.5 % | MTM maxDD  -25.0 % | worst vs start   -2.7 % | STOP first never | DD>15 % from peak first 2026-01-18
  s1 pess    c2 off risk 0.35%          : return    +26.1 % | MTM maxDD  -33.3 % | worst vs start   -3.7 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s1 opt: 2525 trades, mean R +0.079, c2 halves 1319 --
  s1 opt     c2 on  risk 0.25%          : return    +34.4 % | MTM maxDD  -15.6 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2026-05-06
s1 opt     c2 on  risk 0.35%          : return    +50.7 % | MTM maxDD  -21.2 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2026-02-06
  s1 opt     c2 off risk 0.25%          : return    +62.8 % | MTM maxDD  -17.6 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2026-02-11
  s1 opt     c2 off risk 0.35%          : return    +96.7 % | MTM maxDD  -23.9 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s3 pess: 2621 trades, mean R +0.015, c2 halves 1379 --
  s3 pess    c2 on  risk 0.25%          : return     -4.4 % | MTM maxDD  -31.0 % | worst vs start  -13.9 % | STOP first never | DD>15 % from peak first 2026-01-18
  s3 pess    c2 on  risk 0.35%          : return     -6.4 % | MTM maxDD  -40.6 % | worst vs start  -19.1 % | STOP first 2026-08-02 | DD>15 % from peak first 2025-12-27  <-- crosses the 15 % stop
  s3 pess    c2 off risk 0.25%          : return     +9.0 % | MTM maxDD  -33.4 % | worst vs start   -6.0 % | STOP first never | DD>15 % from peak first 2025-12-31
  s3 pess    c2 off risk 0.35%          : return    +12.1 % | MTM maxDD  -43.6 % | worst vs start   -8.8 % | STOP first never | DD>15 % from peak first 2025-06-20
-- s3 opt: 2525 trades, mean R +0.096, c2 halves 1319 --
  s3 opt     c2 on  risk 0.25%          : return    +43.1 % | MTM maxDD  -16.6 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2026-05-04
  s3 opt     c2 on  risk 0.35%          : return    +64.4 % | MTM maxDD  -22.5 % | worst vs start   -1.4 % | STOP first never | DD>15 % from peak first 2026-01-18
  s3 opt     c2 off risk 0.25%          : return    +81.3 % | MTM maxDD  -19.2 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first 2026-02-11
  s3 opt     c2 off risk 0.35%          : return   +128.3 % | MTM maxDD  -26.0 % | worst vs start   -3.3 % | STOP first never | DD>15 % from peak first 2025-06-20
-- s5 pess: 2932 trades, mean R +0.025, c2 halves 1559 --
  s5 pess    c2 on  risk 0.25%          : return     +5.9 % | MTM maxDD  -19.0 % | worst vs start   -3.0 % | STOP first never | DD>15 % from peak first 2026-03-02
  s5 pess    c2 on  risk 0.35%          : return     +8.0 % | MTM maxDD  -25.6 % | worst vs start   -4.4 % | STOP first never | DD>15 % from peak first 2026-01-18
  s5 pess    c2 off risk 0.25%          : return    +18.6 % | MTM maxDD  -21.0 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2026-02-05
  s5 pess    c2 off risk 0.35%          : return    +26.4 % | MTM maxDD  -28.3 % | worst vs start   -2.1 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s5 opt: 2847 trades, mean R +0.069, c2 halves 1534 --
  s5 opt     c2 on  risk 0.25%          : return    +34.3 % | MTM maxDD  -13.1 % | worst vs start   +0.9 % | STOP first never | DD>15 % from peak first never
  s5 opt     c2 on  risk 0.35%          : return    +50.6 % | MTM maxDD  -17.9 % | worst vs start   +1.2 % | STOP first never | DD>15 % from peak first 2026-02-16
  s5 opt     c2 off risk 0.25%          : return    +62.2 % | MTM maxDD  -15.9 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2026-03-04
  s5 opt     c2 off risk 0.35%          : return    +95.7 % | MTM maxDD  -21.6 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s6 pess: 2229 trades, mean R +0.130, c2 halves 1132 --
s6 pess    c2 on  risk 0.25%          : return    +46.4 % | MTM maxDD  -18.9 % | worst vs start   -1.5 % | STOP first never | DD>15 % from peak first 2026-03-12
  s6 pess    c2 on  risk 0.35%          : return    +69.8 % | MTM maxDD  -25.5 % | worst vs start   -2.1 % | STOP first never | DD>15 % from peak first 2025-12-28
  s6 pess    c2 off risk 0.25%          : return   +103.5 % | MTM maxDD  -19.7 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-03-05
  s6 pess    c2 off risk 0.35%          : return   +168.2 % | MTM maxDD  -26.6 % | worst vs start   -3.6 % | STOP first never | DD>15 % from peak first 2025-06-20
-- s6 opt: 2222 trades, mean R +0.144, c2 halves 1126 --
  s6 opt     c2 on  risk 0.25%          : return    +53.7 % | MTM maxDD  -17.1 % | worst vs start   -1.4 % | STOP first never | DD>15 % from peak first 2026-05-03
  s6 opt     c2 on  risk 0.35%          : return    +81.7 % | MTM maxDD  -23.1 % | worst vs start   -2.0 % | STOP first never | DD>15 % from peak first 2026-02-11
  s6 opt     c2 off risk 0.25%          : return   +119.2 % | MTM maxDD  -17.0 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-05-04
  s6 opt     c2 off risk 0.35%          : return   +197.7 % | MTM maxDD  -23.1 % | worst vs start   -3.6 % | STOP first never | DD>15 % from peak first 2025-06-20
STABILITY OVER SHIFTED WINDOWS (descriptive, report only): 8 full walk-forwards (same recipe, seed 7, 2 threads, train_q95, label cost; pinned), window k = the training start and EVERY quarterly fold boundary moved 3 x k days later (end of the data unchanged); this is the effect of one more or fewer day of data on a monthly run (the 3-year window start, and with it the folds, is anchored to the end date). Reproducibility: window 0 recomputed vs the main run's signals = IDENTICAL. c2 off, no funding. Per cell: median [min .. max] over windows.
  per window: k=0: 62834 sig, 8 folds, span 728 d, overlap with w0 100 % | k=1: 62985 sig, 8 folds, span 726.7 d, overlap with w0 81 % | k=2: 63637 sig, 8 folds, span 723.7 d, overlap with w0 79 % | k=3: 63974 sig, 8 folds, span 720.7 d, overlap with w0 77 % | k=4: 64871 sig, 8 folds, span 717.7 d, overlap with w0 75 % | k=5: 62983 sig, 8 folds, span 714.7 d, overlap with w0 73 % | k=6: 60094 sig, 8 folds, span 711.7 d, overlap with w0 69 % | k=7: 58737 sig, 8 folds, span 708.7 d, overlap with w0 66 %
  best mean R at risk 0.25% by window and cap (count of windows x caps where the plan has the highest mean R): TP2 0, TP3 0, CURRENT 16
  TP2      cap5   risk 0.25%: mean R +0.088 [+0.057 .. +0.107] | MTM maxDD -13.6 [-18.4 .. -10.9] % | 6-month stop share 0.0 [0.0 .. 11.7] % | 6-month median return +11.4 [+5.8 .. +18.2] %
  TP2      cap5   risk 0.35%: mean R +0.088 [+0.057 .. +0.107] | MTM maxDD -18.6 [-24.9 .. -15.0] % | 6-month stop share 5.2 [0.0 .. 24.7] % | 6-month median return +16.1 [+8.1 .. +26.2] %
  TP2      cap10  risk 0.25%: mean R +0.091 [+0.051 .. +0.113] | MTM maxDD -21.7 [-28.2 .. -17.6] % | 6-month stop share 10.4 [0.0 .. 28.6] % | 6-month median return +25.0 [+14.5 .. +35.8] %
  TP2      cap10  risk 0.35%: mean R +0.091 [+0.051 .. +0.113] | MTM maxDD -29.0 [-37.3 .. -23.8] % | 6-month stop share 20.8 [12.8 .. 37.7] % | 6-month median return +36.3 [+20.7 .. +53.1] %
TP3      cap5   risk 0.25%: mean R +0.108 [+0.079 .. +0.125] | MTM maxDD -13.8 [-17.9 .. -11.0] % | 6-month stop share 0.0 [0.0 .. 5.2] % | 6-month median return +12.6 [+6.9 .. +16.1] %
  TP3      cap5   risk 0.35%: mean R +0.108 [+0.079 .. +0.125] | MTM maxDD -18.8 [-24.3 .. -15.1] % | 6-month stop share 5.8 [0.0 .. 20.8] % | 6-month median return +17.9 [+9.6 .. +23.1] %
  TP3      cap10  risk 0.25%: mean R +0.108 [+0.068 .. +0.127] | MTM maxDD -21.9 [-25.4 .. -17.6] % | 6-month stop share 9.8 [3.8 .. 20.8] % | 6-month median return +26.9 [+14.1 .. +31.1] %
  TP3      cap10  risk 0.35%: mean R +0.108 [+0.068 .. +0.127] | MTM maxDD -29.3 [-33.8 .. -23.8] % | 6-month stop share 20.8 [12.8 .. 33.8] % | 6-month median return +39.1 [+20.1 .. +45.7] %
  CURRENT  cap5   risk 0.25%: mean R +0.130 [+0.097 .. +0.153] | MTM maxDD -14.6 [-21.3 .. -12.3] % | 6-month stop share 0.0 [0.0 .. 14.3] % | 6-month median return +15.9 [+9.8 .. +18.6] %
  CURRENT  cap5   risk 0.35%: mean R +0.130 [+0.097 .. +0.153] | MTM maxDD -20.0 [-28.7 .. -16.9] % | 6-month stop share 4.5 [1.3 .. 26.0] % | 6-month median return +22.9 [+13.8 .. +26.8] %
  CURRENT  cap10  risk 0.25%: mean R +0.126 [+0.084 .. +0.155] | MTM maxDD -25.0 [-29.7 .. -21.1] % | 6-month stop share 15.6 [7.7 .. 27.3] % | 6-month median return +30.6 [+18.5 .. +41.3] %
  CURRENT  cap10  risk 0.35%: mean R +0.126 [+0.084 .. +0.155] | MTM maxDD -33.2 [-39.1 .. -28.3] % | 6-month stop share 25.5 [19.5 .. 36.4] % | 6-month median return +44.8 [+26.4 .. +61.8] %
```

### Run 2026-11-23 11:36 UTC (chat message ids 3213..3230, 18 message(s))
```
REPORT ONLY (MONTHLY_REPORT_ONLY=true; no fit, no gates, nothing published): === T1.5 SPOT xs1-ref WALK-FORWARD REPORT ===
64 coins
train_q95 thresholds, purge>=48h, quarterly folds, vol24 >= 5M$ tier, portfolio cap 5, risk 0.25%/trade, label cost 0.0008
PORTFOLIO n=2596 meanR=+0.087 SE=0.027 win=42% PF=1.15 /mo=108.5 maxDD=-18.5% maxDD(MTM)=-18.2% return=+74% Calmar=4.049
by half: 2024H2: n=111 0.2597 | 2025H1: n=566 0.1354 | 2025H2: n=647 0.0505 | 2026H1: n=710 0.0243 | 2026H2: n=562 0.127
long/short: long: n=1256 0.0579 | short: n=1340 0.115
folds: 1: thrL 0.181 thrS 0.357 rate 0.0925 | 2: thrL 0.239 thrS 0.354 rate 0.076 | 3: thrL 0.263 thrS 0.388 rate 0.1075 | 4: thrL 0.244 thrS 0.344 rate 0.0837 | 5: thrL 0.224 thrS 0.340 rate 0.1245 | 6: thrL 0.176 thrS 0.313 rate 0.105 | 7: thrL 0.173 thrS 0.309 rate 0.137 | 8: thrL 0.155 thrS 0.274 rate 0.108
LIVE SETUP (descriptive, not a verdict): the walk-forward signals (vol24 >= 5M$) traded like the live bot: plan TP1, cap 5, one position per coin, label cost; 3808 trades (159.2/month), mean R +0.024 (SE 0.016), win 54 %, c2 halved 2044 of them
  risk 1% per trade, c2 on: return +26.5 %, maxDD realised -58.7 %, MTM maxDD -58.8 % (equity %; the bot's equity stop is 15 %)
  risk 1% per trade, c2 off: return +109.6 %, maxDD realised -59.2 %, MTM maxDD -59.2 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 on: return +8.3 %, maxDD realised -19.0 %, MTM maxDD -19.1 % (equity %; the bot's equity stop is 15 %)
  risk 0.25% per trade, c2 off: return +24.6 %, maxDD realised -19.0 %, MTM maxDD -19.1 % (equity %; the bot's equity stop is 15 %)
DECISION TABLE (descriptive, not a verdict) - the LIVE SPOT setup: the xs1 walk-forward signals (vol24 >= 5M$, 63167 signals), cap 5, one position per coin, label cost, plan legs without maker rebate. Per cell: compounded return | MTM maxDD in equity % (peak to trough) | worst equity vs the START | the date the bot's 15 % stop (equity below 85 % of the START baseline) would FIRST have fired | the date the drawdown from the PEAK first exceeded 15 %.
-- plan TP1: 3808 trades (159.2/month), mean R +0.024, c2 halves 2044 of them --
  TP1     c2 on  risk 0.25%: return     +8.3 % | MTM maxDD  -19.1 % | worst vs start   -6.0 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1     c2 on  risk 0.35%: return    +11.3 % | MTM maxDD  -25.8 % | worst vs start   -8.7 % | STOP first never | DD>15 % from peak first 2026-02-05
  TP1     c2 on  risk  0.5%: return    +15.6 % | MTM maxDD  -35.0 % | worst vs start  -12.8 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP1     c2 on  risk 0.75%: return    +21.8 % | MTM maxDD  -48.1 % | worst vs start  -19.9 % | STOP first 2026-05-07 | DD>15 % from peak first 2025-06-07  <-- crosses the 15 % stop
  TP1     c2 on  risk    1%: return    +26.5 % | MTM maxDD  -58.8 % | worst vs start  -27.4 % | STOP first 2026-04-29 | DD>15 % from peak first 2024-12-15  <-- crosses the 15 % stop
  TP1     c2 off risk 0.25%: return    +24.6 % | MTM maxDD  -19.1 % | worst vs start   -2.2 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1     c2 off risk 0.35%: return    +35.1 % | MTM maxDD  -25.8 % | worst vs start   -3.1 % | STOP first never | DD>15 % from peak first 2026-02-06
  TP1     c2 off risk  0.5%: return    +51.6 % | MTM maxDD  -35.0 % | worst vs start   -4.4 % | STOP first never | DD>15 % from peak first 2025-06-15
TP1     c2 off risk 0.75%: return    +80.3 % | MTM maxDD  -48.3 % | worst vs start   -6.7 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP1     c2 off risk    1%: return   +109.6 % | MTM maxDD  -59.2 % | worst vs start   -8.9 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: 2596 trades (108.5/month), mean R +0.064, c2 halves 1392 of them --
  TP2     c2 on  risk 0.25%: return    +29.1 % | MTM maxDD  -12.9 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first never
  TP2     c2 on  risk 0.35%: return    +42.6 % | MTM maxDD  -17.7 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2026-03-16
  TP2     c2 on  risk  0.5%: return    +64.8 % | MTM maxDD  -24.4 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2     c2 on  risk 0.75%: return   +107.9 % | MTM maxDD  -34.7 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2     c2 on  risk    1%: return   +159.3 % | MTM maxDD  -43.9 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2     c2 off risk 0.25%: return    +50.0 % | MTM maxDD  -13.5 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first never
  TP2     c2 off risk 0.35%: return    +75.5 % | MTM maxDD  -18.5 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first 2026-02-11
  TP2     c2 off risk  0.5%: return   +120.7 % | MTM maxDD  -25.5 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-17
  TP2     c2 off risk 0.75%: return   +218.5 % | MTM maxDD  -36.3 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP2     c2 off risk    1%: return   +350.8 % | MTM maxDD  -46.0 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP3: 2262 trades (94.6/month), mean R +0.070, c2 halves 1191 of them --
  TP3     c2 on  risk 0.25%: return    +30.3 % | MTM maxDD  -13.8 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first never
  TP3     c2 on  risk 0.35%: return    +44.3 % | MTM maxDD  -18.8 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first 2026-04-25
  TP3     c2 on  risk  0.5%: return    +67.6 % | MTM maxDD  -26.0 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP3     c2 on  risk 0.75%: return   +113.0 % | MTM maxDD  -36.7 % | worst vs start   -0.7 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3     c2 on  risk    1%: return   +167.3 % | MTM maxDD  -46.2 % | worst vs start   -1.0 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP3     c2 off risk 0.25%: return    +47.3 % | MTM maxDD  -17.2 % | worst vs start   -1.8 % | STOP first never | DD>15 % from peak first 2026-05-05
  TP3     c2 off risk 0.35%: return    +71.0 % | MTM maxDD  -23.4 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-03-14
  TP3     c2 off risk  0.5%: return   +112.6 % | MTM maxDD  -32.0 % | worst vs start   -3.7 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP3     c2 off risk 0.75%: return   +200.7 % | MTM maxDD  -44.6 % | worst vs start   -5.5 % | STOP first never | DD>15 % from peak first 2024-12-14
  TP3     c2 off risk    1%: return   +316.7 % | MTM maxDD  -55.2 % | worst vs start   -7.4 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: 2262 trades (94.6/month), mean R +0.092, c2 halves 1191 of them --
  CURRENT c2 on  risk 0.25%: return    +44.6 % | MTM maxDD  -15.1 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first 2026-05-07
  CURRENT c2 on  risk 0.35%: return    +66.8 % | MTM maxDD  -20.6 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-16
  CURRENT c2 on  risk  0.5%: return   +105.5 % | MTM maxDD  -28.2 % | worst vs start   -1.6 % | STOP first never | DD>15 % from peak first 2025-06-20
  CURRENT c2 on  risk 0.75%: return   +187.2 % | MTM maxDD  -39.6 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first 2025-03-28
  CURRENT c2 on  risk    1%: return   +294.7 % | MTM maxDD  -49.3 % | worst vs start   -3.3 % | STOP first never | DD>15 % from peak first 2024-12-14
  CURRENT c2 off risk 0.25%: return    +65.9 % | MTM maxDD  -20.0 % | worst vs start   -2.7 % | STOP first never | DD>15 % from peak first 2026-04-24
  CURRENT c2 off risk 0.35%: return   +101.6 % | MTM maxDD  -26.9 % | worst vs start   -3.8 % | STOP first never | DD>15 % from peak first 2025-06-21
  CURRENT c2 off risk  0.5%: return   +167.6 % | MTM maxDD  -36.3 % | worst vs start   -5.4 % | STOP first never | DD>15 % from peak first 2024-12-19
  CURRENT c2 off risk 0.75%: return   +319.9 % | MTM maxDD  -49.5 % | worst vs start   -8.1 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT c2 off risk    1%: return   +540.8 % | MTM maxDD  -60.2 % | worst vs start  -10.8 % | STOP first never | DD>15 % from peak first 2024-12-11
FUNDING (descriptive, report only): historical USD-M funding rates from the data.binance.vision monthly archive (no REST), charged to every trade by holding time and side (a long pays a positive rate, a short receives it), in R at the trade's own 1R; the full notional is charged for the whole hold (conservative for plans that close half early). 61 of 64 coins have a perpetual funding file; data until 2026-10-31; 91.5 % of the TP1 trades lie fully inside the covered period (the rest pay 0 for the missing weeks: understated for the newest trades).
-- plan TP1: mean funding cost +0.0006 R per trade (positive = a cost); mean R without funding +0.024, WITH funding +0.023 --
  TP1 +fund  c2 on  risk 0.25%          : return     +7.6 % | MTM maxDD  -19.6 % | worst vs start   -6.9 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1 +fund  c2 on  risk 0.35%          : return    +10.4 % | MTM maxDD  -26.4 % | worst vs start   -9.8 % | STOP first never | DD>15 % from peak first 2026-02-05
  TP1 +fund  c2 on  risk 0.5%           : return    +14.3 % | MTM maxDD  -35.7 % | worst vs start  -14.2 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP1 +fund  c2 on  risk 0.75%          : return    +19.7 % | MTM maxDD  -49.0 % | worst vs start  -22.0 % | STOP first 2026-05-05 | DD>15 % from peak first 2025-06-07  <-- crosses the 15 % stop
  TP1 +fund  c2 on  risk 1%             : return    +23.6 % | MTM maxDD  -59.8 % | worst vs start  -29.8 % | STOP first 2026-04-28 | DD>15 % from peak first 2024-12-15  <-- crosses the 15 % stop
  TP1 +fund  c2 off risk 0.25%          : return    +23.3 % | MTM maxDD  -19.4 % | worst vs start   -2.3 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1 +fund  c2 off risk 0.35%          : return    +33.3 % | MTM maxDD  -26.2 % | worst vs start   -3.2 % | STOP first never | DD>15 % from peak first 2026-02-06
TP1 +fund  c2 off risk 0.5%           : return    +48.7 % | MTM maxDD  -35.5 % | worst vs start   -4.6 % | STOP first never | DD>15 % from peak first 2025-06-15
  TP1 +fund  c2 off risk 0.75%          : return    +75.1 % | MTM maxDD  -49.0 % | worst vs start   -6.8 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP1 +fund  c2 off risk 1%             : return   +101.6 % | MTM maxDD  -60.2 % | worst vs start   -9.1 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP2: mean funding cost +0.0013 R per trade (positive = a cost); mean R without funding +0.064, WITH funding +0.062 --
  TP2 +fund  c2 on  risk 0.25%          : return    +28.2 % | MTM maxDD  -13.3 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first never
  TP2 +fund  c2 on  risk 0.35%          : return    +41.1 % | MTM maxDD  -18.2 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2026-03-16
  TP2 +fund  c2 on  risk 0.5%           : return    +62.5 % | MTM maxDD  -25.2 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 +fund  c2 on  risk 0.75%          : return   +103.5 % | MTM maxDD  -35.9 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP2 +fund  c2 on  risk 1%             : return   +151.9 % | MTM maxDD  -45.3 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2025-03-28
  TP2 +fund  c2 off risk 0.25%          : return    +48.3 % | MTM maxDD  -14.2 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first never
  TP2 +fund  c2 off risk 0.35%          : return    +72.7 % | MTM maxDD  -19.4 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first 2026-01-01
  TP2 +fund  c2 off risk 0.5%           : return   +115.7 % | MTM maxDD  -26.8 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2025-06-16
  TP2 +fund  c2 off risk 0.75%          : return   +207.7 % | MTM maxDD  -38.1 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2024-12-18
  TP2 +fund  c2 off risk 1%             : return   +330.5 % | MTM maxDD  -48.0 % | worst vs start   -1.2 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan TP3: mean funding cost +0.0018 R per trade (positive = a cost); mean R without funding +0.070, WITH funding +0.068 --
  TP3 +fund  c2 on  risk 0.25%          : return    +29.0 % | MTM maxDD  -14.4 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first never
  TP3 +fund  c2 on  risk 0.35%          : return    +42.4 % | MTM maxDD  -19.7 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first 2026-04-20
  TP3 +fund  c2 on  risk 0.5%           : return    +64.4 % | MTM maxDD  -27.2 % | worst vs start   -0.5 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP3 +fund  c2 on  risk 0.75%          : return   +107.0 % | MTM maxDD  -38.4 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first 2025-06-07
  TP3 +fund  c2 on  risk 1%             : return   +157.3 % | MTM maxDD  -48.2 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2024-12-15
  TP3 +fund  c2 off risk 0.25%          : return    +45.4 % | MTM maxDD  -18.1 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2026-05-05
  TP3 +fund  c2 off risk 0.35%          : return    +67.9 % | MTM maxDD  -24.6 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-03-09
TP3 +fund  c2 off risk 0.5%           : return   +107.1 % | MTM maxDD  -33.5 % | worst vs start   -3.8 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP3 +fund  c2 off risk 0.75%          : return   +189.1 % | MTM maxDD  -46.5 % | worst vs start   -5.7 % | STOP first never | DD>15 % from peak first 2024-12-14
  TP3 +fund  c2 off risk 1%             : return   +295.5 % | MTM maxDD  -57.3 % | worst vs start   -7.6 % | STOP first never | DD>15 % from peak first 2024-12-12
-- plan CURRENT: mean funding cost +0.0018 R per trade (positive = a cost); mean R without funding +0.092, WITH funding +0.090 --
  CURRENT +fund c2 on  risk 0.25%       : return    +43.2 % | MTM maxDD  -15.5 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first 2026-05-06
  CURRENT +fund c2 on  risk 0.35%       : return    +64.5 % | MTM maxDD  -21.1 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-09
  CURRENT +fund c2 on  risk 0.5%        : return   +101.6 % | MTM maxDD  -28.9 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2025-06-20
  CURRENT +fund c2 on  risk 0.75%       : return   +179.2 % | MTM maxDD  -40.4 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2025-03-28
  CURRENT +fund c2 on  risk 1%          : return   +280.1 % | MTM maxDD  -50.3 % | worst vs start   -3.5 % | STOP first never | DD>15 % from peak first 2024-12-14
  CURRENT +fund c2 off risk 0.25%       : return    +63.7 % | MTM maxDD  -20.3 % | worst vs start   -2.8 % | STOP first never | DD>15 % from peak first 2026-04-20
  CURRENT +fund c2 off risk 0.35%       : return    +97.9 % | MTM maxDD  -27.3 % | worst vs start   -3.9 % | STOP first never | DD>15 % from peak first 2025-06-21
  CURRENT +fund c2 off risk 0.5%        : return   +160.7 % | MTM maxDD  -36.8 % | worst vs start   -5.5 % | STOP first never | DD>15 % from peak first 2024-12-19
  CURRENT +fund c2 off risk 0.75%       : return   +303.7 % | MTM maxDD  -50.1 % | worst vs start   -8.3 % | STOP first never | DD>15 % from peak first 2024-12-12
  CURRENT +fund c2 off risk 1%          : return   +508.1 % | MTM maxDD  -61.2 % | worst vs start  -11.0 % | STOP first never | DD>15 % from peak first 2024-12-11
ROLLING-START RISK (descriptive, report only): a fresh book (cap 5) from every WEEKLY start date in the walk-forward span (10920..28392 h); the equity (MTM) is followed 6 months forward and to the end of the span; the bot's stop = equity below 85 % of the START. Per cell: the share of starts where the stop fires, the minimum equity vs the start (median / worst over starts) and the final return (median / worst). No funding.
-- plan TP1: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP1     6 months forward         c2 on  risk 0.25%          : stop fires in   1.3 % of 78 starts | min equity vs start median   -5.9 %, worst  -15.1 % | final return median    -2.0 %, worst   -14.1 %
  TP1     6 months forward         c2 on  risk 0.35%          : stop fires in  23.1 % of 78 starts | min equity vs start median   -8.3 %, worst  -20.5 % | final return median    -2.9 %, worst   -19.2 %
  TP1     6 months forward         c2 on  risk 0.5%           : stop fires in  42.3 % of 78 starts | min equity vs start median  -11.7 %, worst  -28.1 % | final return median    -4.3 %, worst   -26.5 %
TP1     6 months forward         c2 on  risk 1%             : stop fires in  69.2 % of 78 starts | min equity vs start median  -22.8 %, worst  -49.2 % | final return median    -9.6 %, worst   -46.8 %
  TP1     6 months forward         c2 off risk 0.25%          : stop fires in   3.8 % of 78 starts | min equity vs start median   -6.2 %, worst  -16.9 % | final return median    -0.3 %, worst   -13.2 %
  TP1     6 months forward         c2 off risk 0.35%          : stop fires in  20.5 % of 78 starts | min equity vs start median   -8.7 %, worst  -22.9 % | final return median    -0.5 %, worst   -18.1 %
  TP1     6 months forward         c2 off risk 0.5%           : stop fires in  41.0 % of 78 starts | min equity vs start median  -12.2 %, worst  -31.2 % | final return median    -1.0 %, worst   -25.1 %
  TP1     6 months forward         c2 off risk 1%             : stop fires in  73.1 % of 78 starts | min equity vs start median  -23.5 %, worst  -53.6 % | final return median    -3.9 %, worst   -45.4 %
  TP1     to the end of the span   c2 on  risk 0.25%          : stop fires in  18.3 % of 104 starts | min equity vs start median  -11.7 %, worst  -18.7 % | final return median    +0.8 %, worst    -7.2 %
  TP1     to the end of the span   c2 on  risk 0.35%          : stop fires in  53.8 % of 104 starts | min equity vs start median  -16.2 %, worst  -25.2 % | final return median    +0.8 %, worst   -10.1 %
  TP1     to the end of the span   c2 on  risk 0.5%           : stop fires in  66.3 % of 104 starts | min equity vs start median  -22.6 %, worst  -34.3 % | final return median    +0.6 %, worst   -14.6 %
  TP1     to the end of the span   c2 on  risk 1%             : stop fires in  79.8 % of 104 starts | min equity vs start median  -41.8 %, worst  -57.9 % | final return median    -2.4 %, worst   -29.5 %
  TP1     to the end of the span   c2 off risk 0.25%          : stop fires in  13.5 % of 104 starts | min equity vs start median   -8.7 %, worst  -18.2 % | final return median    +9.4 %, worst    -1.8 %
  TP1     to the end of the span   c2 off risk 0.35%          : stop fires in  41.3 % of 104 starts | min equity vs start median  -12.1 %, worst  -24.7 % | final return median   +12.8 %, worst    -2.9 %
  TP1     to the end of the span   c2 off risk 0.5%           : stop fires in  54.8 % of 104 starts | min equity vs start median  -17.3 %, worst  -33.6 % | final return median   +17.5 %, worst    -4.9 %
  TP1     to the end of the span   c2 off risk 1%             : stop fires in  80.8 % of 104 starts | min equity vs start median  -33.7 %, worst  -57.4 % | final return median   +30.9 %, worst   -14.7 %
-- plan TP2: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.9 %, worst  -11.8 % | final return median    +1.2 %, worst    -9.6 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   5.1 % of 78 starts | min equity vs start median   -5.4 %, worst  -16.2 % | final return median    +1.7 %, worst   -13.2 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  17.9 % of 78 starts | min equity vs start median   -7.8 %, worst  -22.4 % | final return median    +2.2 %, worst   -18.5 %
TP2     6 months forward         c2 on  risk 1%             : stop fires in  51.3 % of 78 starts | min equity vs start median  -15.6 %, worst  -40.5 % | final return median    +3.4 %, worst   -34.3 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.2 %, worst  -12.0 % | final return median    +4.4 %, worst    -9.0 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.9 %, worst  -16.5 % | final return median    +6.1 %, worst   -12.6 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  20.5 % of 78 starts | min equity vs start median   -8.4 %, worst  -22.9 % | final return median    +8.5 %, worst   -17.7 %
  TP2     6 months forward         c2 off risk 1%             : stop fires in  53.8 % of 78 starts | min equity vs start median  -16.6 %, worst  -41.5 % | final return median   +15.8 %, worst   -33.6 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -4.0 %, worst  -12.5 % | final return median   +10.7 %, worst    +1.7 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -5.6 %, worst  -17.1 % | final return median   +15.2 %, worst    +2.2 %
  TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  20.2 % of 104 starts | min equity vs start median   -8.2 %, worst  -23.7 % | final return median   +22.2 %, worst    +2.6 %
  TP2     to the end of the span   c2 on  risk 1%             : stop fires in  54.8 % of 104 starts | min equity vs start median  -17.6 %, worst  -42.7 % | final return median   +45.7 %, worst    +2.4 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.9 %, worst  -12.3 % | final return median   +17.4 %, worst    +4.6 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -5.4 %, worst  -16.9 % | final return median   +24.8 %, worst    +6.5 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  17.3 % of 104 starts | min equity vs start median   -7.7 %, worst  -23.5 % | final return median   +36.9 %, worst    +9.4 %
  TP2     to the end of the span   c2 off risk 1%             : stop fires in  51.0 % of 104 starts | min equity vs start median  -15.4 %, worst  -43.4 % | final return median   +83.0 %, worst   +19.6 %
-- plan TP3: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP3     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.7 %, worst  -13.0 % | final return median    +2.2 %, worst   -10.9 %
  TP3     6 months forward         c2 on  risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.2 %, worst  -17.7 % | final return median    +3.1 %, worst   -15.0 %
  TP3     6 months forward         c2 on  risk 0.5%           : stop fires in  20.5 % of 78 starts | min equity vs start median   -7.4 %, worst  -24.5 % | final return median    +4.2 %, worst   -20.9 %
TP3     6 months forward         c2 on  risk 1%             : stop fires in  50.0 % of 78 starts | min equity vs start median  -14.9 %, worst  -43.6 % | final return median    +7.4 %, worst   -38.3 %
  TP3     6 months forward         c2 off risk 0.25%          : stop fires in   1.3 % of 78 starts | min equity vs start median   -4.5 %, worst  -15.9 % | final return median    +6.7 %, worst   -13.1 %
  TP3     6 months forward         c2 off risk 0.35%          : stop fires in  17.9 % of 78 starts | min equity vs start median   -6.3 %, worst  -21.6 % | final return median    +9.3 %, worst   -18.0 %
  TP3     6 months forward         c2 off risk 0.5%           : stop fires in  34.6 % of 78 starts | min equity vs start median   -9.0 %, worst  -29.5 % | final return median   +13.3 %, worst   -24.9 %
  TP3     6 months forward         c2 off risk 1%             : stop fires in  61.5 % of 78 starts | min equity vs start median  -17.5 %, worst  -51.1 % | final return median   +26.1 %, worst   -44.8 %
  TP3     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -4.9 %, worst  -13.5 % | final return median   +11.2 %, worst    +1.6 %
  TP3     to the end of the span   c2 on  risk 0.35%          : stop fires in   7.7 % of 104 starts | min equity vs start median   -7.0 %, worst  -18.5 % | final return median   +15.8 %, worst    +2.1 %
  TP3     to the end of the span   c2 on  risk 0.5%           : stop fires in  23.1 % of 104 starts | min equity vs start median  -10.1 %, worst  -25.5 % | final return median   +22.9 %, worst    +2.5 %
  TP3     to the end of the span   c2 on  risk 1%             : stop fires in  58.7 % of 104 starts | min equity vs start median  -20.7 %, worst  -45.6 % | final return median   +46.5 %, worst    +1.9 %
  TP3     to the end of the span   c2 off risk 0.25%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -4.8 %, worst  -16.5 % | final return median   +18.4 %, worst    +4.7 %
  TP3     to the end of the span   c2 off risk 0.35%          : stop fires in  18.3 % of 104 starts | min equity vs start median   -7.0 %, worst  -22.5 % | final return median   +26.4 %, worst    +6.4 %
  TP3     to the end of the span   c2 off risk 0.5%           : stop fires in  31.7 % of 104 starts | min equity vs start median  -10.4 %, worst  -30.9 % | final return median   +38.8 %, worst    +8.5 %
  TP3     to the end of the span   c2 off risk 1%             : stop fires in  67.3 % of 104 starts | min equity vs start median  -21.0 %, worst  -53.8 % | final return median   +83.2 %, worst   +12.4 %
-- plan CURRENT: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  CURRENT 6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.1 %, worst  -14.6 % | final return median    +5.3 %, worst   -12.5 %
  CURRENT 6 months forward         c2 on  risk 0.35%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -5.7 %, worst  -19.9 % | final return median    +7.4 %, worst   -17.2 %
  CURRENT 6 months forward         c2 on  risk 0.5%           : stop fires in  24.4 % of 78 starts | min equity vs start median   -8.1 %, worst  -27.4 % | final return median   +10.5 %, worst   -23.9 %
CURRENT 6 months forward         c2 on  risk 1%             : stop fires in  51.3 % of 78 starts | min equity vs start median  -15.6 %, worst  -48.1 % | final return median   +20.5 %, worst   -43.1 %
  CURRENT 6 months forward         c2 off risk 0.25%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -5.0 %, worst  -19.0 % | final return median   +10.4 %, worst   -16.0 %
  CURRENT 6 months forward         c2 off risk 0.35%          : stop fires in  28.2 % of 78 starts | min equity vs start median   -6.9 %, worst  -25.7 % | final return median   +14.7 %, worst   -21.8 %
  CURRENT 6 months forward         c2 off risk 0.5%           : stop fires in  38.5 % of 78 starts | min equity vs start median   -9.7 %, worst  -34.7 % | final return median   +21.3 %, worst   -29.9 %
  CURRENT 6 months forward         c2 off risk 1%             : stop fires in  57.7 % of 78 starts | min equity vs start median  -18.6 %, worst  -58.2 % | final return median   +43.9 %, worst   -52.3 %
  CURRENT to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.6 %, worst  -14.6 % | final return median   +17.2 %, worst    +4.5 %
  CURRENT to the end of the span   c2 on  risk 0.35%          : stop fires in   9.6 % of 104 starts | min equity vs start median   -5.3 %, worst  -19.9 % | final return median   +24.6 %, worst    +6.4 %
  CURRENT to the end of the span   c2 on  risk 0.5%           : stop fires in  24.0 % of 104 starts | min equity vs start median   -7.7 %, worst  -27.4 % | final return median   +36.3 %, worst    +9.2 %
  CURRENT to the end of the span   c2 on  risk 1%             : stop fires in  51.9 % of 104 starts | min equity vs start median  -15.9 %, worst  -48.2 % | final return median   +79.2 %, worst   +16.1 %
  CURRENT to the end of the span   c2 off risk 0.25%          : stop fires in   7.7 % of 104 starts | min equity vs start median   -4.7 %, worst  -19.0 % | final return median   +24.6 %, worst    +6.2 %
  CURRENT to the end of the span   c2 off risk 0.35%          : stop fires in  26.9 % of 104 starts | min equity vs start median   -6.5 %, worst  -25.7 % | final return median   +35.8 %, worst    +8.8 %
  CURRENT to the end of the span   c2 off risk 0.5%           : stop fires in  33.7 % of 104 starts | min equity vs start median   -9.2 %, worst  -34.7 % | final return median   +54.4 %, worst   +12.7 %
  CURRENT to the end of the span   c2 off risk 1%             : stop fires in  57.7 % of 104 starts | min equity vs start median  -18.6 %, worst  -58.2 % | final return median  +129.2 %, worst   +22.0 %
CAP 5 vs CAP 10 (descriptive, report only, plan TP2, risk 0.25 / 0.35 / 0.5 %, c2 off and on, no funding): the same walk-forward signals and the same simulator, only the portfolio cap (maximum concurrent positions, one per coin) differs. c2 keeps its definition (the 4th, 5th, ... concurrent same-direction position at half size), so at cap 10 it halves up to seven positions per side, not two. The cap 5 rows equal the decision table and the rolling-start block.
-- TP2 cap 5: 2596 trades, mean R +0.064, c2 halves 1392 --
  TP2 cap 5  c2 on  risk 0.25%          : return    +29.1 % | MTM maxDD  -12.9 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first never
  TP2 cap 5  c2 on  risk 0.35%          : return    +42.6 % | MTM maxDD  -17.7 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2026-03-16
TP2 cap 5  c2 on  risk 0.5%           : return    +64.8 % | MTM maxDD  -24.4 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 cap 5  c2 off risk 0.25%          : return    +50.0 % | MTM maxDD  -13.5 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first never
  TP2 cap 5  c2 off risk 0.35%          : return    +75.5 % | MTM maxDD  -18.5 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first 2026-02-11
  TP2 cap 5  c2 off risk 0.5%           : return   +120.7 % | MTM maxDD  -25.5 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2025-06-17
-- TP2 cap 10: 4473 trades, mean R +0.065, c2 halves 3379 --
  TP2 cap 10 c2 on  risk 0.25%          : return    +44.5 % | MTM maxDD  -14.4 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first never
  TP2 cap 10 c2 on  risk 0.35%          : return    +66.8 % | MTM maxDD  -19.6 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2026-02-06
  TP2 cap 10 c2 on  risk 0.5%           : return   +105.9 % | MTM maxDD  -26.9 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2025-06-13
  TP2 cap 10 c2 off risk 0.25%          : return   +104.3 % | MTM maxDD  -17.6 % | worst vs start   -2.7 % | STOP first never | DD>15 % from peak first 2025-06-21
  TP2 cap 10 c2 off risk 0.35%          : return   +169.3 % | MTM maxDD  -23.8 % | worst vs start   -3.8 % | STOP first never | DD>15 % from peak first 2025-02-27
  TP2 cap 10 c2 off risk 0.5%           : return   +303.5 % | MTM maxDD  -32.3 % | worst vs start   -5.5 % | STOP first never | DD>15 % from peak first 2024-12-15
-- plan TP2 cap 5: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -3.9 %, worst  -11.8 % | final return median    +1.2 %, worst    -9.6 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   5.1 % of 78 starts | min equity vs start median   -5.4 %, worst  -16.2 % | final return median    +1.7 %, worst   -13.2 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  17.9 % of 78 starts | min equity vs start median   -7.8 %, worst  -22.4 % | final return median    +2.2 %, worst   -18.5 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.2 %, worst  -12.0 % | final return median    +4.4 %, worst    -9.0 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in   6.4 % of 78 starts | min equity vs start median   -5.9 %, worst  -16.5 % | final return median    +6.1 %, worst   -12.6 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  20.5 % of 78 starts | min equity vs start median   -8.4 %, worst  -22.9 % | final return median    +8.5 %, worst   -17.7 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -4.0 %, worst  -12.5 % | final return median   +10.7 %, worst    +1.7 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -5.6 %, worst  -17.1 % | final return median   +15.2 %, worst    +2.2 %
TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  20.2 % of 104 starts | min equity vs start median   -8.2 %, worst  -23.7 % | final return median   +22.2 %, worst    +2.6 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.9 %, worst  -12.3 % | final return median   +17.4 %, worst    +4.6 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in   4.8 % of 104 starts | min equity vs start median   -5.4 %, worst  -16.9 % | final return median   +24.8 %, worst    +6.5 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  17.3 % of 104 starts | min equity vs start median   -7.7 %, worst  -23.5 % | final return median   +36.9 %, worst    +9.4 %
-- plan TP2 cap 10: weekly starts {'6m': 78, 'to_end': 104} (6-month windows: 78, to the end: 104) --
  TP2     6 months forward         c2 on  risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -4.3 %, worst  -13.6 % | final return median    +4.8 %, worst   -10.1 %
  TP2     6 months forward         c2 on  risk 0.35%          : stop fires in   9.0 % of 78 starts | min equity vs start median   -6.1 %, worst  -18.6 % | final return median    +6.7 %, worst   -13.9 %
  TP2     6 months forward         c2 on  risk 0.5%           : stop fires in  25.6 % of 78 starts | min equity vs start median   -8.6 %, worst  -25.6 % | final return median    +9.5 %, worst   -19.5 %
  TP2     6 months forward         c2 off risk 0.25%          : stop fires in   0.0 % of 78 starts | min equity vs start median   -5.0 %, worst  -15.0 % | final return median   +14.1 %, worst    -7.8 %
  TP2     6 months forward         c2 off risk 0.35%          : stop fires in  15.4 % of 78 starts | min equity vs start median   -7.0 %, worst  -20.4 % | final return median   +20.1 %, worst   -11.0 %
  TP2     6 months forward         c2 off risk 0.5%           : stop fires in  28.2 % of 78 starts | min equity vs start median   -9.9 %, worst  -27.9 % | final return median   +29.2 %, worst   -15.8 %
  TP2     to the end of the span   c2 on  risk 0.25%          : stop fires in   0.0 % of 104 starts | min equity vs start median   -3.8 %, worst  -13.6 % | final return median   +14.9 %, worst    +3.3 %
  TP2     to the end of the span   c2 on  risk 0.35%          : stop fires in   8.7 % of 104 starts | min equity vs start median   -5.3 %, worst  -18.6 % | final return median   +21.4 %, worst    +4.6 %
  TP2     to the end of the span   c2 on  risk 0.5%           : stop fires in  22.1 % of 104 starts | min equity vs start median   -7.4 %, worst  -25.6 % | final return median   +31.5 %, worst    +6.7 %
  TP2     to the end of the span   c2 off risk 0.25%          : stop fires in   1.0 % of 104 starts | min equity vs start median   -4.9 %, worst  -15.5 % | final return median   +29.6 %, worst    +5.8 %
  TP2     to the end of the span   c2 off risk 0.35%          : stop fires in  13.5 % of 104 starts | min equity vs start median   -6.8 %, worst  -21.1 % | final return median   +43.3 %, worst    +8.1 %
  TP2     to the end of the span   c2 off risk 0.5%           : stop fires in  24.0 % of 104 starts | min equity vs start median   -9.7 %, worst  -28.7 % | final return median   +66.0 %, worst   +11.8 %
BOT MONEY CAPS at cap 10 (descriptive, report only): balance 305$ (fixed), leverage 10x, MAX_TOTAL_MARGIN 200$, MAX_NOTIONAL_PER_TRADE 300$; sizing as trades.sizing (risk $ = balance x risk, notional = risk $ / (1R / entry), margin = notional / leverage); a trade is skipped when its notional is above the notional cap, else when the margin in use + its own margin is above the margin cap (execution.py order). 'pos 6-10' = trades that would be the 6th..10th open position. First-order: a skipped trade frees no slot for a later signal; exchange minimum notionals are ignored. NOTE the live bot's own position limit MAX_OPEN_LIVE (config default 3, Railway value not visible here) comes before all of this.
  TP1      risk 0.25% c2 off     : 6328 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 4086 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 25.6$ p95 57.1$ max 292.0$ | margin in use median 14.5$ max 76.5$ | max open 10
  TP1      risk 0.25% c2 on      : 6328 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 4086 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 14.6$ p95 39.9$ max 258.7$ | margin in use median 9.3$ max 44.9$ | max open 10
  TP1      risk 0.35% c2 off     : 6328 trades | blocked  0.05 % (notional cap  0.05 %, margin cap  0.00 %) | pos 6-10: 4085 trades, blocked 0.05 % (pos 1-5: 0.04 %) | notional median 35.8$ p95 79.9$ max 408.8$ | margin in use median 20.2$ max 98.4$ | max open 10
  TP1      risk 0.35% c2 on      : 6328 trades | blocked  0.02 % (notional cap  0.02 %, margin cap  0.00 %) | pos 6-10: 4086 trades, blocked 0.00 % (pos 1-5: 0.04 %) | notional median 20.4$ p95 55.9$ max 362.2$ | margin in use median 13.0$ max 62.9$ | max open 10
  TP1      risk 0.5% c2 off      : 6328 trades | blocked  0.17 % (notional cap  0.17 %, margin cap  0.00 %) | pos 6-10: 4083 trades, blocked 0.20 % (pos 1-5: 0.13 %) | notional median 51.1$ p95 114.2$ max 584.0$ | margin in use median 28.8$ max 109.6$ | max open 10
  TP1      risk 0.5% c2 on       : 6328 trades | blocked  0.05 % (notional cap  0.05 %, margin cap  0.00 %) | pos 6-10: 4084 trades, blocked 0.00 % (pos 1-5: 0.13 %) | notional median 29.2$ p95 79.8$ max 517.4$ | margin in use median 18.6$ max 76.5$ | max open 10
  TP1      risk 1% c2 off        : 6328 trades | blocked  2.02 % (notional cap  2.02 %, margin cap  0.00 %) | pos 6-10: 4046 trades, blocked 1.88 % (pos 1-5: 2.28 %) | notional median 102.2$ p95 228.3$ max 1167.9$ | margin in use median 55.7$ max 176.3$ | max open 10
  TP1      risk 1% c2 on         : 6328 trades | blocked  0.77 % (notional cap  0.77 %, margin cap  0.00 %) | pos 6-10: 4069 trades, blocked 0.27 % (pos 1-5: 1.68 %) | notional median 58.3$ p95 159.6$ max 1034.8$ | margin in use median 36.5$ max 136.7$ | max open 10
  TP2      risk 0.25% c2 off     : 4473 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2959 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 25.6$ p95 57.7$ max 298.3$ | margin in use median 15.2$ max 81.5$ | max open 10
  TP2      risk 0.25% c2 on      : 4473 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2959 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 14.6$ p95 40.9$ max 258.7$ | margin in use median 9.7$ max 45.1$ | max open 10
TP2      risk 0.35% c2 off     : 4473 trades | blocked  0.09 % (notional cap  0.09 %, margin cap  0.00 %) | pos 6-10: 2959 trades, blocked 0.10 % (pos 1-5: 0.07 %) | notional median 35.8$ p95 80.8$ max 417.7$ | margin in use median 21.2$ max 97.4$ | max open 10
  TP2      risk 0.35% c2 on      : 4473 trades | blocked  0.02 % (notional cap  0.02 %, margin cap  0.00 %) | pos 6-10: 2959 trades, blocked 0.00 % (pos 1-5: 0.07 %) | notional median 20.4$ p95 57.3$ max 362.2$ | margin in use median 13.6$ max 63.1$ | max open 10
  TP2      risk 0.5% c2 off      : 4473 trades | blocked  0.25 % (notional cap  0.25 %, margin cap  0.00 %) | pos 6-10: 2958 trades, blocked 0.27 % (pos 1-5: 0.20 %) | notional median 51.2$ p95 115.4$ max 596.7$ | margin in use median 30.2$ max 120.9$ | max open 10
  TP2      risk 0.5% c2 on       : 4473 trades | blocked  0.07 % (notional cap  0.07 %, margin cap  0.00 %) | pos 6-10: 2958 trades, blocked 0.00 % (pos 1-5: 0.20 %) | notional median 29.2$ p95 81.9$ max 517.4$ | margin in use median 19.4$ max 81.5$ | max open 10
  TP2      risk 1% c2 off        : 4473 trades | blocked  2.30 % (notional cap  2.30 %, margin cap  0.00 %) | pos 6-10: 2911 trades, blocked 2.06 % (pos 1-5: 2.75 %) | notional median 102.4$ p95 230.8$ max 1193.3$ | margin in use median 57.4$ max 170.9$ | max open 10
  TP2      risk 1% c2 on         : 4473 trades | blocked  0.98 % (notional cap  0.98 %, margin cap  0.00 %) | pos 6-10: 2935 trades, blocked 0.41 % (pos 1-5: 2.08 %) | notional median 58.4$ p95 163.7$ max 1034.8$ | margin in use median 38.1$ max 141.9$ | max open 10
  TP3      risk 0.25% c2 off     : 3941 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2701 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 25.6$ p95 58.4$ max 298.3$ | margin in use median 15.8$ max 71.4$ | max open 10
  TP3      risk 0.25% c2 on      : 3941 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2701 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 14.6$ p95 40.7$ max 258.7$ | margin in use median 10.2$ max 45.4$ | max open 10
  TP3      risk 0.35% c2 off     : 3941 trades | blocked  0.05 % (notional cap  0.05 %, margin cap  0.00 %) | pos 6-10: 2701 trades, blocked 0.04 % (pos 1-5: 0.08 %) | notional median 35.9$ p95 81.7$ max 417.7$ | margin in use median 22.1$ max 99.9$ | max open 10
  TP3      risk 0.35% c2 on      : 3941 trades | blocked  0.03 % (notional cap  0.03 %, margin cap  0.00 %) | pos 6-10: 2701 trades, blocked 0.00 % (pos 1-5: 0.08 %) | notional median 20.4$ p95 56.9$ max 362.2$ | margin in use median 14.2$ max 63.6$ | max open 10
  TP3      risk 0.5% c2 off      : 3941 trades | blocked  0.20 % (notional cap  0.20 %, margin cap  0.00 %) | pos 6-10: 2699 trades, blocked 0.19 % (pos 1-5: 0.24 %) | notional median 51.2$ p95 116.8$ max 596.7$ | margin in use median 31.4$ max 116.0$ | max open 10
  TP3      risk 0.5% c2 on       : 3941 trades | blocked  0.08 % (notional cap  0.08 %, margin cap  0.00 %) | pos 6-10: 2700 trades, blocked 0.00 % (pos 1-5: 0.24 %) | notional median 29.2$ p95 81.4$ max 517.4$ | margin in use median 20.3$ max 78.4$ | max open 10
  TP3      risk 1% c2 off        : 3941 trades | blocked  2.21 % (notional cap  2.21 %, margin cap  0.00 %) | pos 6-10: 2672 trades, blocked 1.95 % (pos 1-5: 2.76 %) | notional median 102.4$ p95 233.5$ max 1193.3$ | margin in use median 60.4$ max 174.3$ | max open 10
TP3      risk 1% c2 on         : 3941 trades | blocked  0.91 % (notional cap  0.91 %, margin cap  0.00 %) | pos 6-10: 2683 trades, blocked 0.37 % (pos 1-5: 2.07 %) | notional median 58.3$ p95 162.7$ max 1034.8$ | margin in use median 39.7$ max 133.5$ | max open 10
  CURRENT  risk 0.25% c2 off     : 3941 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2701 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 25.6$ p95 58.4$ max 298.3$ | margin in use median 15.8$ max 71.4$ | max open 10
  CURRENT  risk 0.25% c2 on      : 3941 trades | blocked  0.00 % (notional cap  0.00 %, margin cap  0.00 %) | pos 6-10: 2701 trades, blocked 0.00 % (pos 1-5: 0.00 %) | notional median 14.6$ p95 40.7$ max 258.7$ | margin in use median 10.2$ max 45.4$ | max open 10
  CURRENT  risk 0.35% c2 off     : 3941 trades | blocked  0.05 % (notional cap  0.05 %, margin cap  0.00 %) | pos 6-10: 2701 trades, blocked 0.04 % (pos 1-5: 0.08 %) | notional median 35.9$ p95 81.7$ max 417.7$ | margin in use median 22.1$ max 99.9$ | max open 10
  CURRENT  risk 0.35% c2 on      : 3941 trades | blocked  0.03 % (notional cap  0.03 %, margin cap  0.00 %) | pos 6-10: 2701 trades, blocked 0.00 % (pos 1-5: 0.08 %) | notional median 20.4$ p95 56.9$ max 362.2$ | margin in use median 14.2$ max 63.6$ | max open 10
  CURRENT  risk 0.5% c2 off      : 3941 trades | blocked  0.20 % (notional cap  0.20 %, margin cap  0.00 %) | pos 6-10: 2699 trades, blocked 0.19 % (pos 1-5: 0.24 %) | notional median 51.2$ p95 116.8$ max 596.7$ | margin in use median 31.4$ max 116.0$ | max open 10
  CURRENT  risk 0.5% c2 on       : 3941 trades | blocked  0.08 % (notional cap  0.08 %, margin cap  0.00 %) | pos 6-10: 2700 trades, blocked 0.00 % (pos 1-5: 0.24 %) | notional median 29.2$ p95 81.4$ max 517.4$ | margin in use median 20.3$ max 78.4$ | max open 10
  CURRENT  risk 1% c2 off        : 3941 trades | blocked  2.21 % (notional cap  2.21 %, margin cap  0.00 %) | pos 6-10: 2672 trades, blocked 1.95 % (pos 1-5: 2.76 %) | notional median 102.4$ p95 233.5$ max 1193.3$ | margin in use median 60.4$ max 174.3$ | max open 10
  CURRENT  risk 1% c2 on         : 3941 trades | blocked  0.91 % (notional cap  0.91 %, margin cap  0.00 %) | pos 6-10: 2683 trades, blocked 0.37 % (pos 1-5: 2.07 %) | notional median 58.3$ p95 162.7$ max 1034.8$ | margin in use median 39.7$ max 133.5$ | max open 10
SL-TO-ENTRY VARIANTS on the live SPOT setup - EXPLORATORY, NOT PRE-REGISTERED, descriptive only (B1 was on futures and found no evidence for s1-s5): s1 = TP3 + SL to entry after TP1, s3 = CURRENT + SL to entry at +1R, s5 = TP2 + SL to entry after TP1 (as in PREREG_B1); s6 = NEW: CURRENT with the SL moved to ENTRY for the remaining half after the 2R (TP2) leg fills. "pess" = the moved SL is live inside the trigger bar (the worst-case same-bar rule), "opt" = from the next bar (bracket). Same cells as the decision table at 0.25 % and 0.35 % risk, no funding. References = the plain plans.
-- TP1: 3808 trades, mean R +0.024, c2 halves 2044 --
  TP1        c2 on  risk 0.25%          : return     +8.3 % | MTM maxDD  -19.1 % | worst vs start   -6.0 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1        c2 on  risk 0.35%          : return    +11.3 % | MTM maxDD  -25.8 % | worst vs start   -8.7 % | STOP first never | DD>15 % from peak first 2026-02-05
TP1        c2 off risk 0.25%          : return    +24.6 % | MTM maxDD  -19.1 % | worst vs start   -2.2 % | STOP first never | DD>15 % from peak first 2026-03-06
  TP1        c2 off risk 0.35%          : return    +35.1 % | MTM maxDD  -25.8 % | worst vs start   -3.1 % | STOP first never | DD>15 % from peak first 2026-02-06
-- TP2: 2596 trades, mean R +0.064, c2 halves 1392 --
  TP2        c2 on  risk 0.25%          : return    +29.1 % | MTM maxDD  -12.9 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first never
  TP2        c2 on  risk 0.35%          : return    +42.6 % | MTM maxDD  -17.7 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2026-03-16
  TP2        c2 off risk 0.25%          : return    +50.0 % | MTM maxDD  -13.5 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first never
  TP2        c2 off risk 0.35%          : return    +75.5 % | MTM maxDD  -18.5 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first 2026-02-11
-- TP3: 2262 trades, mean R +0.070, c2 halves 1191 --
  TP3        c2 on  risk 0.25%          : return    +30.3 % | MTM maxDD  -13.8 % | worst vs start   -0.2 % | STOP first never | DD>15 % from peak first never
  TP3        c2 on  risk 0.35%          : return    +44.3 % | MTM maxDD  -18.8 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first 2026-04-25
  TP3        c2 off risk 0.25%          : return    +47.3 % | MTM maxDD  -17.2 % | worst vs start   -1.8 % | STOP first never | DD>15 % from peak first 2026-05-05
  TP3        c2 off risk 0.35%          : return    +71.0 % | MTM maxDD  -23.4 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-03-14
-- CURRENT: 2262 trades, mean R +0.092, c2 halves 1191 --
  CURRENT    c2 on  risk 0.25%          : return    +44.6 % | MTM maxDD  -15.1 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first 2026-05-07
  CURRENT    c2 on  risk 0.35%          : return    +66.8 % | MTM maxDD  -20.6 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2026-03-16
  CURRENT    c2 off risk 0.25%          : return    +65.9 % | MTM maxDD  -20.0 % | worst vs start   -2.7 % | STOP first never | DD>15 % from peak first 2026-04-24
  CURRENT    c2 off risk 0.35%          : return   +101.6 % | MTM maxDD  -26.9 % | worst vs start   -3.8 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s1 pess: 2740 trades, mean R -0.007, c2 halves 1449 --
  s1 pess    c2 on  risk 0.25%          : return     -9.3 % | MTM maxDD  -29.5 % | worst vs start  -19.3 % | STOP first 2026-08-02 | DD>15 % from peak first 2026-02-09  <-- crosses the 15 % stop
  s1 pess    c2 on  risk 0.35%          : return    -13.0 % | MTM maxDD  -38.9 % | worst vs start  -26.2 % | STOP first 2026-05-05 | DD>15 % from peak first 2025-12-26  <-- crosses the 15 % stop
  s1 pess    c2 off risk 0.25%          : return     -6.0 % | MTM maxDD  -33.0 % | worst vs start  -19.1 % | STOP first 2026-08-02 | DD>15 % from peak first 2025-12-27  <-- crosses the 15 % stop
  s1 pess    c2 off risk 0.35%          : return     -8.8 % | MTM maxDD  -43.0 % | worst vs start  -26.1 % | STOP first 2026-05-07 | DD>15 % from peak first 2025-12-25  <-- crosses the 15 % stop
-- s1 opt: 2642 trades, mean R +0.046, c2 halves 1409 --
  s1 opt     c2 on  risk 0.25%          : return    +21.1 % | MTM maxDD  -16.4 % | worst vs start   -0.3 % | STOP first never | DD>15 % from peak first 2026-05-06
s1 opt     c2 on  risk 0.35%          : return    +30.2 % | MTM maxDD  -22.3 % | worst vs start   -0.4 % | STOP first never | DD>15 % from peak first 2026-03-12
  s1 opt     c2 off risk 0.25%          : return    +34.4 % | MTM maxDD  -19.4 % | worst vs start   -1.7 % | STOP first never | DD>15 % from peak first 2026-03-17
  s1 opt     c2 off risk 0.35%          : return    +50.5 % | MTM maxDD  -26.2 % | worst vs start   -2.4 % | STOP first never | DD>15 % from peak first 2025-12-27
-- s3 pess: 2740 trades, mean R -0.017, c2 halves 1449 --
  s3 pess    c2 on  risk 0.25%          : return    -14.4 % | MTM maxDD  -34.9 % | worst vs start  -24.6 % | STOP first 2026-05-07 | DD>15 % from peak first 2025-12-28  <-- crosses the 15 % stop
  s3 pess    c2 on  risk 0.35%          : return    -19.8 % | MTM maxDD  -45.3 % | worst vs start  -32.9 % | STOP first 2026-04-19 | DD>15 % from peak first 2025-12-25  <-- crosses the 15 % stop
  s3 pess    c2 off risk 0.25%          : return    -12.3 % | MTM maxDD  -39.3 % | worst vs start  -25.4 % | STOP first 2026-05-07 | DD>15 % from peak first 2025-12-26  <-- crosses the 15 % stop
  s3 pess    c2 off risk 0.35%          : return    -17.4 % | MTM maxDD  -50.4 % | worst vs start  -34.0 % | STOP first 2026-04-19 | DD>15 % from peak first 2025-08-17  <-- crosses the 15 % stop
-- s3 opt: 2642 trades, mean R +0.059, c2 halves 1409 --
  s3 opt     c2 on  risk 0.25%          : return    +29.3 % | MTM maxDD  -17.0 % | worst vs start   -0.8 % | STOP first never | DD>15 % from peak first 2026-04-28
  s3 opt     c2 on  risk 0.35%          : return    +42.6 % | MTM maxDD  -23.1 % | worst vs start   -1.1 % | STOP first never | DD>15 % from peak first 2025-12-27
  s3 opt     c2 off risk 0.25%          : return    +45.7 % | MTM maxDD  -20.8 % | worst vs start   -2.2 % | STOP first never | DD>15 % from peak first 2026-03-12
  s3 opt     c2 off risk 0.35%          : return    +68.2 % | MTM maxDD  -28.0 % | worst vs start   -3.1 % | STOP first never | DD>15 % from peak first 2025-12-26
-- s5 pess: 3044 trades, mean R +0.002, c2 halves 1622 --
  s5 pess    c2 on  risk 0.25%          : return     -5.2 % | MTM maxDD  -25.3 % | worst vs start  -14.6 % | STOP first never | DD>15 % from peak first 2026-02-27
  s5 pess    c2 on  risk 0.35%          : return     -7.5 % | MTM maxDD  -33.7 % | worst vs start  -20.1 % | STOP first 2026-08-02 | DD>15 % from peak first 2025-12-27  <-- crosses the 15 % stop
  s5 pess    c2 off risk 0.25%          : return     +0.1 % | MTM maxDD  -28.1 % | worst vs start  -12.5 % | STOP first never | DD>15 % from peak first 2026-02-05
  s5 pess    c2 off risk 0.35%          : return     -0.3 % | MTM maxDD  -37.2 % | worst vs start  -17.5 % | STOP first 2026-08-06 | DD>15 % from peak first 2025-12-26  <-- crosses the 15 % stop
-- s5 opt: 2965 trades, mean R +0.041, c2 halves 1599 --
  s5 opt     c2 on  risk 0.25%          : return    +17.0 % | MTM maxDD  -15.4 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2026-08-13
  s5 opt     c2 on  risk 0.35%          : return    +24.2 % | MTM maxDD  -21.0 % | worst vs start   -0.0 % | STOP first never | DD>15 % from peak first 2026-03-05
  s5 opt     c2 off risk 0.25%          : return    +33.8 % | MTM maxDD  -17.6 % | worst vs start   -1.3 % | STOP first never | DD>15 % from peak first 2026-05-06
s5 opt     c2 off risk 0.35%          : return    +49.5 % | MTM maxDD  -23.9 % | worst vs start   -1.9 % | STOP first never | DD>15 % from peak first 2026-02-09
-- s6 pess: 2313 trades, mean R +0.079, c2 halves 1216 --
  s6 pess    c2 on  risk 0.25%          : return    +36.3 % | MTM maxDD  -19.1 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-03-17
  s6 pess    c2 on  risk 0.35%          : return    +53.6 % | MTM maxDD  -25.7 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-27
  s6 pess    c2 off risk 0.25%          : return    +55.9 % | MTM maxDD  -22.9 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-03-05
  s6 pess    c2 off risk 0.35%          : return    +84.8 % | MTM maxDD  -30.7 % | worst vs start   -3.7 % | STOP first never | DD>15 % from peak first 2025-06-21
-- s6 opt: 2305 trades, mean R +0.093, c2 halves 1214 --
  s6 opt     c2 on  risk 0.25%          : return    +43.4 % | MTM maxDD  -17.1 % | worst vs start   -0.6 % | STOP first never | DD>15 % from peak first 2026-04-29
  s6 opt     c2 on  risk 0.35%          : return    +64.9 % | MTM maxDD  -23.2 % | worst vs start   -0.9 % | STOP first never | DD>15 % from peak first 2025-12-27
  s6 opt     c2 off risk 0.25%          : return    +68.2 % | MTM maxDD  -19.7 % | worst vs start   -2.6 % | STOP first never | DD>15 % from peak first 2026-03-17
  s6 opt     c2 off risk 0.35%          : return   +105.5 % | MTM maxDD  -26.6 % | worst vs start   -3.7 % | STOP first never | DD>15 % from peak first 2025-06-21
STABILITY OVER SHIFTED WINDOWS (descriptive, report only): 8 full walk-forwards (same recipe, seed 7, 2 threads, train_q95, label cost; pinned), window k = the training start and EVERY quarterly fold boundary moved 3 x k days later (end of the data unchanged); this is the effect of one more or fewer day of data on a monthly run (the 3-year window start, and with it the folds, is anchored to the end date). Reproducibility: window 0 recomputed vs the main run's signals = IDENTICAL. c2 off, no funding. Per cell: median [min .. max] over windows.
  per window: k=0: 63167 sig, 8 folds, span 728 d, overlap with w0 100 % | k=1: 63570 sig, 8 folds, span 726.6 d, overlap with w0 82 % | k=2: 64076 sig, 8 folds, span 723.6 d, overlap with w0 79 % | k=3: 64958 sig, 8 folds, span 720.6 d, overlap with w0 76 % | k=4: 63058 sig, 8 folds, span 717.6 d, overlap with w0 73 % | k=5: 59991 sig, 8 folds, span 714.6 d, overlap with w0 69 % | k=6: 58860 sig, 8 folds, span 711.6 d, overlap with w0 66 % | k=7: 57564 sig, 8 folds, span 708.6 d, overlap with w0 65 %
  best mean R at risk 0.25% by window and cap (count of windows x caps where the plan has the highest mean R): TP2 0, TP3 0, CURRENT 16
  TP2      cap5   risk 0.25%: mean R +0.082 [+0.057 .. +0.110] | MTM maxDD -12.9 [-18.4 .. -11.3] % | 6-month stop share 0.0 [0.0 .. 11.5] % | 6-month median return +10.1 [+4.4 .. +18.1] %
  TP2      cap5   risk 0.35%: mean R +0.082 [+0.057 .. +0.110] | MTM maxDD -17.7 [-24.9 .. -15.5] % | 6-month stop share 3.2 [0.0 .. 24.4] % | 6-month median return +14.2 [+6.1 .. +26.1] %
  TP2      cap10  risk 0.25%: mean R +0.084 [+0.052 .. +0.115] | MTM maxDD -22.1 [-28.2 .. -17.6] % | 6-month stop share 14.2 [0.0 .. 28.2] % | 6-month median return +20.4 [+13.5 .. +36.5] %
TP2      cap10  risk 0.35%: mean R +0.084 [+0.052 .. +0.115] | MTM maxDD -29.5 [-37.3 .. -23.8] % | 6-month stop share 22.6 [15.4 .. 37.2] % | 6-month median return +29.4 [+19.2 .. +54.3] %
  TP3      cap5   risk 0.25%: mean R +0.101 [+0.070 .. +0.119] | MTM maxDD -13.5 [-17.9 .. -9.6] % | 6-month stop share 0.0 [0.0 .. 5.1] % | 6-month median return +10.3 [+6.7 .. +16.1] %
  TP3      cap5   risk 0.35%: mean R +0.101 [+0.070 .. +0.119] | MTM maxDD -18.5 [-24.3 .. -13.2] % | 6-month stop share 3.8 [0.0 .. 20.5] % | 6-month median return +14.6 [+9.3 .. +23.1] %
  TP3      cap10  risk 0.25%: mean R +0.101 [+0.066 .. +0.126] | MTM maxDD -21.8 [-25.4 .. -20.0] % | 6-month stop share 9.8 [3.9 .. 20.8] % | 6-month median return +23.0 [+10.8 .. +31.4] %
  TP3      cap10  risk 0.35%: mean R +0.101 [+0.066 .. +0.126] | MTM maxDD -29.1 [-33.8 .. -26.9] % | 6-month stop share 21.4 [18.2 .. 33.3] % | 6-month median return +33.2 [+15.1 .. +46.2] %
  CURRENT  cap5   risk 0.25%: mean R +0.127 [+0.092 .. +0.144] | MTM maxDD -13.9 [-21.3 .. -10.8] % | 6-month stop share 0.0 [0.0 .. 14.1] % | 6-month median return +14.6 [+9.3 .. +19.3] %
  CURRENT  cap5   risk 0.35%: mean R +0.127 [+0.092 .. +0.144] | MTM maxDD -19.1 [-28.7 .. -15.0] % | 6-month stop share 4.5 [1.3 .. 28.2] % | 6-month median return +20.8 [+13.1 .. +27.7] %
  CURRENT  cap10  risk 0.25%: mean R +0.125 [+0.086 .. +0.154] | MTM maxDD -24.9 [-29.7 .. -23.3] % | 6-month stop share 14.1 [7.8 .. 26.9] % | 6-month median return +31.0 [+15.0 .. +41.3] %
  CURRENT  cap10  risk 0.35%: mean R +0.125 [+0.086 .. +0.154] | MTM maxDD -33.2 [-39.1 .. -31.1] % | 6-month stop share 26.8 [19.5 .. 35.9] % | 6-month median return +45.5 [+21.2 .. +61.8] %
```

### Run 2026-11-23 15:17 UTC (chat message ids 3268..3268, 1 message(s))
```
monthly retrain WORSE / failed its gates - NOT published, files kept on the job volume. spot-20261122-xs1-ref-8c44fbbc: n 2596 meanR +0.087 (SE 0.027), MTM maxDD -18.2%, recipe_ok fail (gates FAILED: d_sanity, half-years 5/5, vs reference None)
```
