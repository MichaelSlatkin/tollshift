# TollShift

Congestion-toll planner for NYC delivery fleets. A dispatcher shares a week's schedule; TollShift prices every
Manhattan zone entry under today's, 2028 and 2031 rates and finds a cheaper plan (shift entries overnight, merge
same-day entries, swap light loads to vans) after accounting for extra driver pay.

**Claude handles the words, Python computes every dollar.**

| Module | File | Who does it |
|---|---|---|
| Input parser | `tollshift/llm.py` → `parse_schedule` | Claude (plain English → JSON), Python validates |
| Rate table | `tollshift/rates.py` | Python |
| Cost engine | `tollshift/cost.py` | Python |
| Optimizer | `tollshift/optimizer.py` | Python |
| Explainer (memo, customer message) | `tollshift/llm.py` → `explain` | Claude, using only numbers in the JSON |
| What-if loop | `tollshift/llm.py` → `translate_whatif`, `tollshift/whatif.py` | Claude → constraint JSON, Python re-plans |
| Traffic chart | `tollshift/traffic.py` | MTA Open Data API, server-side aggregation |
| UI | `app.py` | Streamlit |

## Run it locally

Needs **Python 3.11+** (tested on 3.12; pandas 3 won't install on older Pythons).

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # add your ANTHROPIC_API_KEY
python scripts/fetch_traffic.py                               # one-time: cache MTA truck entries by hour
streamlit run app.py
```

Without an API key the app still works: CSV upload, cost engine, optimizer, a manual what-if form and a template memo.
Plain-English input and the Claude-written memo need the key.

## Deploy (Streamlit Community Cloud)

1. Push this folder to a GitHub repo.
2. share.streamlit.io → Create app → pick the repo, branch `main`, main file `app.py`.
   Under **Advanced settings**, choose Python 3.12 and paste the secrets: `ANTHROPIC_API_KEY = "..."`.
3. `data/truck_entries_by_hour.csv` is committed (MTA data since Sep 1, 2025, fetched Nov 15, 2026), so the
   Traffic tab works right away. Click **Refresh from data.ny.gov** to update it.

## Tests

```bash
python -m pytest -q
```

`tests/test_use_case.py` reproduces the report's use case (Queens Provisions, Truck 4, Tuesday):
current plan $25.20/day; shift only nets $3.80; shift + merge cuts the toll to $3.60 and nets $14.60/day
($29/day at 2031 rates); with Midtown receiving only from 10 AM, merging without shifting nets $10.80/day.

## Schedule CSV format (one row per stop)

`trip_id, vehicle_id, vehicle_class, day, entry_time, crossing, stop_seq, customer, neighborhood, windows, service_min, light_load`

- `vehicle_class`: `small_van` (unmodified only), `small_truck`, `large_truck`
- `windows`: e.g. `07:00-11:00;13:00-15:00`
- `light_load`: `true` if the whole trip fits in an unmodified small van

`data/sample_fleet.csv` is a **fictional** week (6 box trucks, 60 entries) built by `scripts/make_sample_fleet.py`.

## Modelling rules and simplifications

- Peak: weekdays 05:00-21:00, weekends 09:00-21:00; overnight is 75% off. E-ZPass rates only.
- Phases: 60% of the full toll 2025-27, 80% 2028-30, 100% from 2031. Credits scale the same way.
- Crossing credits (peak only): full at Lincoln/Holland, half at Queens-Midtown/Hugh L. Carey
  (today: small truck $7.20 vs $3.60). Credits are applied on entry only.
- Trucks pay every entry. Vans pay once a day; we bill the highest single-entry charge that day (conservative).
- Travel times are fixed settings (depot→zone, zone→first stop, between neighborhoods, back to depot), not live routing.
- Extra labor = premium hours (before/after the cutoffs) × premium rate, plus optional base wage × change in day length.
- A merged route is rejected if a truck would wait inside the zone longer than the wait limit.
- Port Authority / MTA tunnel tolls themselves are not counted yet (a merge also skips those, so savings are understated).
