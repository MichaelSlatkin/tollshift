# Deliverable 2 draft: fixes before submitting (review of Nov 15, 2026)

Checked against the code in this repo. Every number below is asserted in `tests/`.

## Must fix: Section 4 use case (numbers are wrong in the draft)
The draft uses a $7.20 Queens-Midtown credit. The MTA credit there is half the Lincoln/Holland one: $3.60.

- Intro: "from $21.60 to $3.60 ... about $11 a day" -> **from $25.20 to $3.60 ... $14.60 a day**
- Step 2: Entry 2 = $14.40 - $3.60 credit = **$10.80**. Total **$25.20 a day, $126 a week**.
- Step 3 table:

| Option | What changes | Toll/day | Extra labor/day | Net saving/day |
|---|---|---|---|---|
| Current plan | Nothing | $25.20 | $0 | $0 |
| A. Shift | Enter 4:45 AM, Tribeca 5:00-6:15, Midtown trip unchanged | $14.40 | $7.00 | $3.80 |
| Merge only (the app lists this too) | Enter 7:00 AM as today, Tribeca 7:15-8:30, Midtown at 9:00 without leaving the zone | $14.40 | $0 | $10.80 |
| **B. Shift + merge** | Enter 4:45 AM, Tribeca 5:00-6:15, Midtown at 7:00 without leaving the zone | **$3.60** | **$7.00** | **$14.60** |

- Recommendation: about **$73 a week** (not $55). 2031: current plan **$42.00 a day ($24 + $24 - $6 credit)**
  vs $6.00 for Option B, net **$29 a day** (not $23). Retype the garbled "36. 00aday" formula.
- Step 5 what-if: Option B is rejected because the truck would reach Midtown at 6:45 and **wait 3h15m in the
  zone, over the 60-minute wait limit** (not the shift limit). The new best plan is **merge without shifting,
  net $10.80 a day** (not Option A at $3.80). An earlier Midtown window is worth **$3.80 more a day** (not $7).
- State the assumptions: 12-hour driver day depot to depot, max 60-minute wait in the zone, $4/hour premium
  before 6 AM, travel times 30 min depot to zone, 15 to first stop, 30 between neighborhoods, 30 back.

## Should fix
- Delete page 1 (the pasted assignment text) and the "None" label on each prompt box (Google Docs code-block label).
- Section 1 example fleet: draft says $864/week today and $1,440 in 2031. The app's sample fleet shows
  **$774/week (about $40,000 a year) and $1,290/week in 2031 (about $67,000)** because afternoon trips use the
  Queens-Midtown Tunnel and earn the credit. Use the app's figures so the report matches the demo. The plan cuts
  the toll to $259.20, costs $206.28 in extra driver pay, and nets **$308.52 a week (about $16,000 a year)**.
- Section 1 credits sentence: say the credit is half at Queens-Midtown and Hugh L. Carey
  (small truck $7.20 at Lincoln/Holland, $3.60 at Queens-Midtown/Carey).
- Section 3 modules: CSV input is read by Python, only plain English goes to Claude. Add "maximum wait inside
  the zone" and "earliest depot departure" to the optimizer constraints (the use case depends on the wait limit).
  Merge combines any consecutive same-day entries of one truck, not only two.
- Section 3 prompts: paste the real ones from `tollshift/llm.py`. Differences from the draft: stops carry one
  `windows` string, not window_start/window_end; the parser has name-mapping rules; the what-if targets are
  customer | neighborhood | vehicle | setting (no "driver"); there is a fourth prompt that explains a what-if result.
- Section 3 data table: the cached file holds 432 rows (9 crossings x weekday/weekend x 24 hours), averaged from
  Sep 1, 2025 onward, not "since January 2025".
- Tools: "deployed on Streamlit Community Cloud" is not true yet; say "will be". Keep the "shared Claude
  Project" bullet only if the team really uses one.

## Nice to add
- Step 6 can quote real MTA numbers from the cached data: on weekdays the Queensboro Bridge averages about
  105 truck entries an hour at 4 AM against about 246 at 7 AM.
- Not checked: the news/MTA citations in "Why it matters". Our own MTA pull shows about 22,400 truck entries
  on an average weekday since Sep 2025, in line with the figures quoted.
