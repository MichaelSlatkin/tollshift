"""Traffic context from MTA Congestion Relief Zone Vehicle Entries (data.ny.gov, dataset t6yz-b64h).

The aggregation runs on the Socrata server, so we pull a few hundred rows instead
of the 10-minute history. Used ONLY for the traffic chart: the MTA says this
data cannot be used to estimate toll revenue, so no dollar figure comes from it.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import requests

API = "https://data.ny.gov/resource/t6yz-b64h.json"
CACHE = Path(__file__).resolve().parents[1] / "data" / "truck_entries_by_hour.csv"

# map MTA detection groups onto TollShift crossing names
DETECTION_TO_CROSSING = {
    "queensboro": "Queensboro Bridge", "williamsburg": "Williamsburg Bridge", "manhattan bridge": "Manhattan Bridge",
    "brooklyn bridge": "Brooklyn Bridge", "lincoln": "Lincoln Tunnel", "holland": "Holland Tunnel",
    "queens midtown": "Queens-Midtown Tunnel", "queens-midtown": "Queens-Midtown Tunnel",
    "carey": "Hugh L. Carey Tunnel", "60th": "60th St",
}


def _crossing(group: str) -> str:
    g = str(group).lower()
    for k, v in DETECTION_TO_CROSSING.items():
        if k in g:
            return v
    return str(group)


def _get(params: dict, token: str | None) -> pd.DataFrame:
    headers = {"X-App-Token": token} if token else {}
    r = requests.get(API, params=params, headers=headers, timeout=60)
    r.raise_for_status()
    return pd.DataFrame(r.json())


def fetch(since: str = "2025-09-01", token: str | None = None) -> pd.DataFrame:
    """Average truck (single- and multi-unit) entries per hour, by crossing and day type."""
    trucks = "(starts_with(vehicle_class, '2') OR starts_with(vehicle_class, '3'))"
    where = f"toll_date >= '{since}' AND {trucks}"
    sums = _get({
        "$select": "detection_group, date_extract_hh(toll_10_minute_block) AS hour, "
                   "date_extract_dow(toll_date) AS dow, sum(crz_entries) AS entries",
        "$where": where,
        "$group": "detection_group, hour, dow",
        "$limit": 50000,
    }, token)
    days = _get({
        "$select": "toll_date, date_extract_dow(toll_date) AS dow",
        "$where": f"toll_date >= '{since}'",
        "$group": "toll_date, dow",
        "$limit": 5000,
    }, token)
    for c in ["hour", "dow", "entries"]:
        sums[c] = pd.to_numeric(sums[c])
    days["dow"] = pd.to_numeric(days["dow"])
    # Socrata dow: 0 = Sunday ... 6 = Saturday
    sums["day_type"] = sums["dow"].map(lambda d: "Weekend" if d in (0, 6) else "Weekday")
    days["day_type"] = days["dow"].map(lambda d: "Weekend" if d in (0, 6) else "Weekday")
    n_days = days.groupby("day_type")["toll_date"].nunique()
    sums["crossing"] = sums["detection_group"].map(_crossing)
    out = sums.groupby(["crossing", "day_type", "hour"], as_index=False)["entries"].sum()
    out["avg_truck_entries"] = (out["entries"] / out["day_type"].map(n_days)).round(1)
    out = out.drop(columns="entries")
    out.attrs["since"] = since
    return out


def load(token: str | None = None, refresh: bool = False) -> tuple[pd.DataFrame | None, str]:
    """Cached CSV first; otherwise query the API and cache. Returns (data, status message)."""
    if CACHE.exists() and not refresh:
        return pd.read_csv(CACHE), f"Cached MTA data ({CACHE.name})"
    try:
        df = fetch(token=token)
        CACHE.parent.mkdir(exist_ok=True)
        df.to_csv(CACHE, index=False)
        return df, "Live from data.ny.gov (now cached)"
    except Exception as e:  # network blocked, schema change, etc.
        return None, f"Couldn't reach the MTA dataset: {e}"
