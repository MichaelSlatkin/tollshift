"""Cost engine: prices every zone entry exactly from the rate table."""

from __future__ import annotations

import pandas as pd

from . import rates
from .schedule import Trip, to_hhmm


def price_entries(entries: list[dict], phase: str) -> pd.DataFrame:
    """Price a list of entries.

    Each entry: {vehicle_id, vehicle_class, day, entry (min), crossing, trip_id}.
    Trucks pay on every entry. Vans pay once a day: we charge the highest
    single-entry amount that vehicle incurs that day and zero for the rest
    (a conservative reading of the once-a-day cap).
    """
    rows = []
    for e in entries:
        c = rates.entry_charge(e["vehicle_class"], e["day"], e["entry"], e["crossing"], phase)
        rows.append({**e, "entry_time": to_hhmm(e["entry"]), **c})
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["billed"] = df["charge"]
    vans = df["vehicle_class"].map(rates.CHARGED_ONCE_A_DAY)
    if vans.any():
        for (_, _), g in df[vans].groupby(["vehicle_id", "day"]):
            keep = g["charge"].idxmax()
            df.loc[g.index.difference([keep]), "billed"] = 0.0
    df["billed"] = df["billed"].round(2)
    return df


def trips_to_entries(trips: list[Trip]) -> list[dict]:
    return [{
        "trip_id": t.trip_id, "vehicle_id": t.vehicle_id, "vehicle_class": t.vehicle_class,
        "day": t.day, "entry": t.entry, "crossing": t.crossing,
    } for t in trips]


def cost_summary(trips: list[Trip]) -> dict[str, pd.DataFrame]:
    """Weekly toll bill by vehicle and by day under every rate phase."""
    entries = trips_to_entries(trips)
    out = {}
    for ph in rates.PHASES:
        out[ph] = price_entries(entries, ph)
    return out


def weekly_totals(priced: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for ph, df in priced.items():
        wk = float(df["billed"].sum()) if not df.empty else 0.0
        rows.append({
            "Phase": rates.PHASE_LABELS[ph],
            "Entries": len(df),
            "Peak entries": int((df["period"] == "peak").sum()) if not df.empty else 0,
            "Weekly toll": round(wk, 2),
            "Annual toll (x52)": round(wk * 52, 2),
        })
    return pd.DataFrame(rows)
