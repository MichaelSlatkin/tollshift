"""Refresh data/truck_entries_by_hour.csv from data.ny.gov (needs internet).

Usage: python scripts/fetch_traffic.py [since-date, default 2025-09-01]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tollshift import traffic  # noqa: E402

since = sys.argv[1] if len(sys.argv) > 1 else "2025-09-01"
df = traffic.fetch(since=since)
df.to_csv(traffic.CACHE, index=False)
print(f"wrote {len(df)} rows to {traffic.CACHE}")
print(df.groupby("crossing")["avg_truck_entries"].sum().round(0).to_string())
