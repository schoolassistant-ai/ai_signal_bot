# Brain month 2026-12 (report only): A-2026-12-01 F-COOLDOWN, 24 h cooldown after a stop-loss, same coin and side

Prereg: A-2026-12-01.md (frozen 2026-12-09, sha256 f0ae2dbce597d028...). By-hand run 2026-12-10 from 08:39 UTC, code 3051c59e; brain stage 2087 s, peak RSS 3580 MB
(container peak 4718 of 7629 MB), oom kills 0. Four files uploaded to research/brain/2026-12/ in the bucket: the month's one run is used.

**VERDICT: IMPROVEMENT NO EVIDENCE.** Confirmation segment (2025H2, 2026H1, 2026H2): mean R +0.1174 (n 1610) vs F0x +0.1160 (n 1649), diff +0.0013 R (t 0.09, month-Holm p 0.93);
stressed diff +0.0014. Fails criteria i, ii, v and viii.

Note: the entry check I-003 (re-entries -0.31 R vs +0.10, n 65) was read on the first two half-years and did not carry into a gain on the later ones with the rule applied inside
the book. Why was not tested.

An earlier attempt the same day stopped with NOT RUN before any computation (MONTHLY_BRAIN_AUTO=true sends the job to the auto path); a by-hand month needs
MONTHLY_BRAIN_AUTO=false for that run.

## Full report block (from the trainer log)
```
BRAIN 2026-12: 1 idea(s) verified
BRAIN v1.1 2026-12 (report only; docs/RESEARCH_AUTOPILOT.md section 12): 1 frozen ideas, 8 windows x seeds 7, 11, 13, control F0x (PIT + exclusion), stress 0.03 R; Holm across ALL ideas of the month; time guard 90 min per idea, 8 h per month
F-FILTER confirmation segment: entries from hour 15984 (2025H2, 2026H1, 2026H2); the loss autopsy read only the hours before it
== A-2026-12-01 F-COOLDOWN {"cooldown_h": 24, "side": "both"} (prereg research/autopilot/2026-12/A-2026-12-01.md, sha256 f0ae2dbce597d028) - completed ==
  rule: skip a LONG and SHORT signal when the book's own last trade on the SAME coin and side ended with a stop-loss exit and the signal hour is within 24 h of that exit (the stop-loss history of the arm's own taken trades; exits that already happened only); skipped 969 candidate signals by the cooldown (window 0 / seed 7)
  base (confirmation segment 2025H2, 2026H1, 2026H2): mean R +0.1174 (n 1610) vs F0x +0.1160 (n 1649); diff 0.0013 (paired 7-day-block SE 0.0148, t 0.091), month-Holm p 0.9275
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | ii t >= 2 and Holm p < 0.05: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 2 of 3 half-years: yes | v not negative on long and on short: NO | vi return at 0.35 % not lower by > 10 % of itself: yes | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | seeds 11 / 13: mean R difference has seed 7's sign (8-window mean): yes
  stress (confirmation segment 2025H2, 2026H1, 2026H2): mean R +0.1010 (n 1610) vs F0x +0.0996 (n 1649); diff 0.0014 (paired 7-day-block SE 0.0149, t 0.094), month-Holm p 0.9251
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | ii t >= 2 and Holm p < 0.05: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 2 of 3 half-years: yes | v not negative on long and on short: NO | vi return at 0.35 % not lower by > 10 % of itself: yes | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | seeds 11 / 13: mean R difference has seed 7's sign (8-window mean): yes
  seed 7 per window (filter - F0x mean R, base, confirmation segment): +0.0013 -0.0007 -0.0140 +0.0035 -0.0294 -0.0023 -0.0036 +0.0107
  seed 11 per window (filter - F0x mean R, base, confirmation segment): -0.0195 +0.0003 -0.0048 -0.0200 +0.0022 -0.0009 +0.0247 -0.0207
  seed 13 per window (filter - F0x mean R, base, confirmation segment): -0.0157 -0.0037 +0.0136 +0.0192 -0.0032 -0.0216 -0.0213 -0.0014
  VERDICT A-2026-12-01: IMPROVEMENT NO EVIDENCE
BRAIN VERDICTS: A-2026-12-01 RR - IMP NO EVIDENCE
```
