# Seed committee (A65): shadow books and the optional live C1 filter

Rules: `research/PREREG_FORWARD_COMMITTEE.md` (frozen 2026-12-14, Lane B). This file is the build.

## What it is
- ONE registry entry (`committee-g1`, one challenger slot, `members`) holding 3 members: the live champion (seed 7, scored by the live model) and two same-recipe re-fits (seeds 11 and 13, `registry/<id>/m11`, `m13`). Each member keeps its own thresholds (`meta.json` thr_L / thr_S). Members belong to ONE champion (`for_trained_at`); when the live champion is another model they are stale and nothing scores them.
- Code: `shadow_committee.py` (pure: numpy / pandas / lightgbm / json / hashlib / os / threading; a test fails on any other import). Registry: `Registry.register_committee`, `active_committee`; a committee is never promoted (`swap_champion` refuses; `/promote` does not list it).
- `tools/register_committee.py` (dry run unless `--write`; RESTART the bot after `--write`).

## Shadow books (SHADOW_COMMITTEE, default off; needs SHADOW_ENABLED)
- Books `committee-g1__C1` (all 3 members >= their own threshold on the side) and `committee-g1__C2` (mean p >= mean threshold). Side = larger relative margin, long on a tie; ranking = mean(p - thr) (committee.py, frozen). Same hypothetical-trade rules as every book: plan CURRENT, cap = MAX_OPEN, one position per coin.
- The flag off: the entry is neither scored nor suspended. Stale members / a missing or broken member file: a gap per hour, 3 failed hours in a row suspend the entry (the champion book is never affected).
- Each book's state carries `members` (file sha256 of every extra member) and `first_t` (= the prereg's START), and `agree` = per hour [t, champion candidates, candidates the other members confirm]. The runner logs `shadow committee: hour ... N of the champion's M candidate(s) confirmed ...` once per hour.
- `/shadow`: COUNTS ONLY for the committee books (closed, open, signal rate, gaps, days since START, agreement). No mean R, no difference, no verdict, no daily-report line, no comparison block (prereg section 4).

## Live C1 filter (LIVE_COMMITTEE_C1, default off, HIGH tier, NOT to be switched on before Ahmed's decision)
- In `bot.run_cycle`, right after the champion's candidate list is built: a candidate stays only if the other members are >= their own threshold on the candidate's side. Survivors keep the champion's order. It never adds, reorders or resizes a trade; slots go to the next confirmed candidate.
- Fail-safe: no/suspended entry, stale members, missing or unloadable member files, a failed score = the champion's candidates unchanged for that hour + ONE alert per episode (again after 24 h). It never blocks entries silently. One log line per hour with candidates / confirmed / dropped symbols.
- It filters the SIGNAL (Telegram card, friends' channel, auto execution all follow the signal), so signal = trade stays true. The shadow champion book stays unfiltered (it is the control).
- Generation 2 (the 2027-01-02 refit): the members of generation 1 become stale on the refit day; the filter then runs unfiltered + alert until a new committee is registered.
