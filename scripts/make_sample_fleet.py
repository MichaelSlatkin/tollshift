"""Builds data/sample_fleet.csv: one fictional week for Queens Provisions (LIC food distributor).

6 box trucks x 5 weekdays x 2 Manhattan entries = 60 entries. Clearly fictional.
Truck 4 on Tuesday is the report's use case.
"""

import csv
import random
from pathlib import Path

random.seed(7)

HOODS = {
    # neighborhood: (receiving windows, sample customers)
    "Tribeca": ("05:00-11:00", ["Tribeca Bistro", "Duane St Kitchen", "Hudson Oyster Bar", "Franklin Diner"]),
    "SoHo": ("05:00-10:00", ["Spring St Trattoria", "Prince Bakery", "Greene St Grill"]),
    "West Village": ("06:00-11:00", ["Bleecker Pasta", "Perry St Cafe", "Jane St Tavern"]),
    "East Village": ("05:00-12:00", ["Avenue A Ramen", "St Marks Taqueria", "Tompkins Deli"]),
    "Lower East Side": ("06:00-11:00;14:00-16:00", ["Orchard Pickles", "Ludlow Dumpling", "Essex Market Stall"]),
    "Chelsea": ("12:00-15:00", ["High Line Hotel Kitchen", "Chelsea Market Grocer", "10th Ave Pizza"]),
    "Midtown": ("07:00-11:00;13:00-15:00", ["Bryant Park Deli", "Madison Ave Cafe", "Grand Central Oyster Co", "5th Ave Bistro"]),
    "Murray Hill": ("13:00-16:00", ["Lexington Curry House", "3rd Ave Bagels", "Kips Bay Grill"]),
    "FiDi": ("05:00-09:00", ["Stone St Tavern", "Wall St Sandwich", "Pearl St Salad Bar"]),
}
CROSSINGS = {
    "Tribeca": "Queensboro Bridge", "SoHo": "Williamsburg Bridge", "West Village": "Queensboro Bridge",
    "East Village": "Williamsburg Bridge", "Lower East Side": "Williamsburg Bridge",
    "Chelsea": "Queens-Midtown Tunnel", "Midtown": "Queens-Midtown Tunnel",
    "Murray Hill": "Queens-Midtown Tunnel", "FiDi": "Manhattan Bridge",
}
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
MORNING = ["Tribeca", "SoHo", "West Village", "East Village", "FiDi", "Lower East Side"]
AFTERNOON = ["Midtown", "Chelsea", "Murray Hill", "Lower East Side"]

rows = []
for d in DAYS:
    for n in range(1, 7):
        vid = f"Truck {n}"
        if vid == "Truck 4" and d == "Tue":
            plan = [("07:00", "Tribeca", ["Tribeca Bistro", "Duane St Kitchen", "Hudson Oyster Bar"], False),
                    ("13:00", "Midtown", ["Bryant Park Deli", "Madison Ave Cafe"], False)]
        else:
            am = random.choice(MORNING)
            pm = random.choice(AFTERNOON)
            am_time = random.choice(["06:30", "07:00", "07:15", "07:30", "08:00"])
            pm_time = random.choice(["12:30", "13:00", "13:15", "14:00"])
            plan = [
                (am_time, am, random.sample(HOODS[am][1], random.choice([2, 3])), False),
                (pm_time, pm, random.sample(HOODS[pm][1], random.choice([1, 2])), random.random() < 0.3),
            ]
        for k, (t, hood, customers, light) in enumerate(plan, start=1):
            tid = f"{vid.replace('Truck ', 'T')}-{d.upper()}-{k}"
            for seq, c in enumerate(customers, start=1):
                rows.append([tid, vid, "small_truck", d, t, CROSSINGS[hood], seq, c, hood,
                             HOODS[hood][0], 25, str(light).lower()])

out = Path(__file__).resolve().parents[1] / "data" / "sample_fleet.csv"
with out.open("w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["trip_id", "vehicle_id", "vehicle_class", "day", "entry_time", "crossing", "stop_seq",
                "customer", "neighborhood", "windows", "service_min", "light_load"])
    w.writerows(rows)
print(f"wrote {len(rows)} stop rows, {len({r[0] for r in rows})} trips -> {out}")
