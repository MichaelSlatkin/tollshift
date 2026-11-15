# CLAUDE.md: TollShift project context

Read this first. It summarizes the planning chat this code came from.

## What this is
Group term project for TECH-GB.3332 (Prof. Alex Tuzhilin, NYU Stern, Fall 2026). Team: Michael Slatkin,
Jaewon Chang, Jung Kang. **TollShift** helps NYC delivery fleets (5-50 vehicles: food distributors, linen services,
contractors, movers) cut MTA Congestion Relief Zone tolls by shifting entries overnight, merging same-day entries
and swapping light loads to vans, net of extra driver pay.

Core design rule: **Claude handles language (parse schedules, write memos, translate what-ifs); Python computes
every dollar figure.** Never let the LLM produce or estimate a number shown to the user.

## Course deadlines
- Oct 21: one-page proposal (done, Deliverable #1)
- Nov 14: progress report on deliverable items 1, 3, 4 (done, Deliverable #2)
- **Dec 9: final report (items 1-5) + 5-minute in-class presentation and live demo.** Item 2 = a link to the
  working prototype, so the app must be deployed (Streamlit Community Cloud) by then.

Final report items: (1) purpose/users/fit, (2) access to software, (3) detailed functionality (modules, prompts,
workflows, data), (4) one specific use case, (5) broader capabilities, integration, stakeholders, future releases.

## Status (as of Nov 15, 2026)
- On GitHub (private repo `tollshift`). `python -m pytest -q` → 13 tests pass. Python 3.12, versions pinned in
  requirements.txt (Python 3.9 can't install a Streamlit new enough for `altair_chart(width=...)`).
- Verified live: MTA Open Data fetch (field names confirmed; `data/truck_entries_by_hour.csv` committed) and every
  app tab in a browser without an API key (sample fleet, costs, plan, manual what-if, template memo, traffic, rates).
- Verified live Nov 15 with a real key and `claude-sonnet-5-5`: plain-English parsing of the Truck 4 example
  (no clarifications, $25.20 -> $3.60, net $14.60), the Claude memo and customer messages, the typed what-if
  ("Midtown can't receive before 10" -> Merge, net $10.80) and its explanation. Each call takes 2-9 seconds.
- NOT yet done: deploying on share.streamlit.io (needs ANTHROPIC_API_KEY in Secrets, Python 3.12).
- Fixed Nov 15: table-editor edits stuck after "Load sample fleet" (bad rows piled up until a browser refresh);
  blank cells showed as "nan"; a malformed what-if reply from Claude (e.g. "10am") could crash the page; traffic
  data is now cached instead of re-queried on every click; chart labels overlapped.
- Spending cap: Claude calls stop once the app has spent $1.00 since it last started (all visitors combined;
  set `TOLLSHIFT_BUDGET_USD` in Secrets to change it; restarting the app resets the tally). A full demo run
  costs about 6 cents. When the cap is hit the app falls back to the manual what-if form and template memos.
- Default model is `claude-sonnet-5-5` (override with env `TOLLSHIFT_MODEL`).

## Layout
- `app.py`: Streamlit UI, tabs: Schedule · What tolls cost · Cheaper plan · What if? · Memo & messages · Traffic · Rates
- `tollshift/rates.py`: MTA rate table and rules (single source of truth for tolls)
- `tollshift/schedule.py`: CSV format, validation, Settings (dispatcher constraints), route timing
- `tollshift/cost.py`: cost engine; `tollshift/optimizer.py`: shift/merge/swap enumeration + scoring
- `tollshift/llm.py`: the three prompts + Claude calls, with no-key fallbacks; `tollshift/whatif.py`: applies constraint JSON
- `tollshift/traffic.py`: MTA entries by hour (chart context only; MTA says it can't be used to estimate revenue)
- `data/sample_fleet.csv`: FICTIONAL week, "Queens Provisions" (6 box trucks, 60 entries), from `scripts/make_sample_fleet.py`

## Toll rules implemented (verified against MTA/311 sources)
- Peak weekdays 05:00-21:00, weekends 09:00-21:00; overnight 75% off. E-ZPass only.
- Phases: 60% of full toll 2025-27, 80% 2028-30, 100% 2031. Full peak: small van $15, small truck $24, large truck $36.
- Trucks pay every entry; unmodified small vans pay once a day (we bill the day's highest single charge).
- Crossing credits, peak only: **full at Lincoln/Holland, HALF at Queens-Midtown/Hugh L. Carey**
  (today small truck $7.20 vs $3.60; large $12 vs $6; van $3 vs $1.50). Credits scale with phase.

## Corrections the final report must carry (found while building)
The Nov 14 progress report's use case (Truck 4, Tuesday) used a $7.20 Queens-Midtown credit; the correct credit is
$3.60. Corrected numbers (all asserted in `tests/test_use_case.py`):
- Current plan: $14.40 + $10.80 = **$25.20/day** (was $21.60)
- Option A (shift only): toll $14.40, labor $7.00, net **$3.80/day** (unchanged)
- Option B (shift + merge): toll $3.60, labor $7.00, net **$14.60/day (~$73/week)**; at 2031 rates current $42 → net **$29/day**
- What-if "Midtown can't receive before 10": Option B is rejected because the truck would **wait 3h15m in the zone**
  (over the 60-min wait limit), not because of the shift limit. The optimizer then picks **merge without shifting:
  net $10.80/day**, better than Option A.
- State assumed constraints in the report: 12-hour driver day (depot to depot), max 60-min wait in zone,
  $4/hr premium before 6 AM, travel times 30/15/30/30 min.
Also fix in the report: the garbled "36. 00𝑎𝑑𝑎𝑦" formula (Google Docs ate the $ signs).

Sample fleet week: $774/week today, $1,290/week at 2031 rates; plan nets ~$309/week (~$16K/year).

## Known simplifications / ideas for v2 (useful for report item 5)
Fixed travel-time settings (no live routing); credits on entry only; Port Authority/MTA tunnel tolls not counted
(merges also save those, so savings are understated); one driver per truck-day; van pool = spare vans per day.
Future: routing APIs (traffic-aware times), telematics/routing-tool integrations (Samsara, Onfleet, etc.), multi-week
history, Tolls-by-Mail rates, off-hours delivery program incentives, auto-sent customer messages.

## Working preferences
Michael prefers direct, honest communication. Keep dollar math in Python with tests; add a test whenever a toll
rule or the use case changes.
