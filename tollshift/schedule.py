"""Schedule data model: loading, validating and timing a fleet's week.

CSV format (one row per stop, the same format TollShift exports):

trip_id, vehicle_id, vehicle_class, day, entry_time, crossing,
stop_seq, customer, neighborhood, windows, service_min, light_load

- vehicle_class: small_van | small_truck | large_truck
- day: Mon..Sun
- entry_time: HH:MM when the vehicle enters the zone
- windows: receiving windows, e.g. "07:00-11:00;13:00-15:00"
- service_min: minutes spent at the stop (default 25)
- light_load: true if the whole trip could fit in an unmodified small van
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

import pandas as pd

from . import rates

COLUMNS = [
    "trip_id", "vehicle_id", "vehicle_class", "day", "entry_time", "crossing",
    "stop_seq", "customer", "neighborhood", "windows", "service_min", "light_load",
]


# ---------------------------------------------------------------- time helpers
def to_min(hhmm) -> int:
    s = str(hhmm).strip()
    h, m = s.split(":")[:2]
    return int(h) * 60 + int(m)


def to_hhmm(minutes: int) -> str:
    minutes = int(round(minutes))
    return f"{(minutes // 60) % 24:02d}:{minutes % 60:02d}"


def parse_windows(text) -> list[tuple[int, int]]:
    if text is None or (isinstance(text, float) and pd.isna(text)) or str(text).strip() == "":
        return [(0, 24 * 60)]
    out = []
    for part in str(text).split(";"):
        part = part.strip()
        if not part:
            continue
        a, b = part.split("-")
        out.append((to_min(a), to_min(b)))
    return sorted(out)


def format_windows(wins: list[tuple[int, int]]) -> str:
    return ";".join(f"{to_hhmm(a)}-{to_hhmm(b)}" for a, b in wins)


# ---------------------------------------------------------------- settings
@dataclass
class Settings:
    """Dispatcher-set constraints and travel assumptions."""
    premium_per_hour: float = 4.0        # extra pay per hour worked in premium hours
    early_cutoff: str = "06:00"          # hours before this earn the premium
    late_cutoff: str = "20:00"           # hours after this earn the premium
    hourly_wage: float = 0.0             # base wage; >0 also counts shorter/longer days
    max_shift_hours: float = 12.0   # on-duty window, depot departure to final return
    earliest_departure: str = "03:00"
    latest_return: str = "23:30"
    max_wait_min: int = 60               # longest a truck may sit in the zone waiting for a window
    depot_to_zone_min: int = 30          # depot -> zone entry
    entry_to_first_stop_min: int = 15
    cross_neighborhood_min: int = 30     # travel between neighborhoods inside the zone
    zone_to_depot_min: int = 30
    phase: str = "current"               # rate phase the optimizer minimizes
    allow_shift: bool = True
    allow_merge: bool = True
    allow_swap: bool = False             # only after the dispatcher confirms vans are unmodified
    spare_vans_per_day: int = 0
    van_cost_per_day: float = 0.0        # any extra cost of running a van instead of the truck

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- trips
@dataclass
class Stop:
    customer: str
    neighborhood: str
    windows: list[tuple[int, int]]
    service_min: int = 25


@dataclass
class Trip:
    trip_id: str
    vehicle_id: str
    vehicle_class: str
    day: str
    entry: int            # minutes after midnight
    crossing: str
    stops: list[Stop] = field(default_factory=list)
    light_load: bool = False


def load_csv(path_or_buffer) -> pd.DataFrame:
    df = pd.read_csv(path_or_buffer, dtype=str).fillna("")
    return normalize(df)


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [c.strip().lower() for c in df.columns]
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = ""
    # blank cells (e.g. a row just added in the table editor) arrive as None/NaN: keep them as ""
    df = df[COLUMNS].fillna("").astype(str).replace({"nan": "", "None": "", "<NA>": ""})
    df["stop_seq"] = pd.to_numeric(df["stop_seq"], errors="coerce").fillna(1).astype(int)
    df["service_min"] = pd.to_numeric(df["service_min"], errors="coerce").fillna(25).astype(int)
    df["light_load"] = df["light_load"].str.strip().str.lower().isin(["true", "1", "yes", "y"])
    return df


def validate(df: pd.DataFrame) -> list[str]:
    """Return a list of problems; an empty list means the schedule is usable."""
    problems = []
    for i, r in df.iterrows():
        tag = f"Row {i + 1} (trip {r['trip_id'] or '?'})"
        if r["vehicle_class"] not in rates.VEHICLE_CLASSES:
            problems.append(f"{tag}: vehicle class '{r['vehicle_class']}' must be one of {rates.VEHICLE_CLASSES}.")
        if r["day"] not in rates.DAYS:
            problems.append(f"{tag}: day '{r['day']}' must be one of {rates.DAYS}.")
        if r["crossing"] not in rates.CROSSINGS:
            problems.append(f"{tag}: crossing '{r['crossing']}' is not a known zone entry.")
        try:
            to_min(r["entry_time"])
        except Exception:
            problems.append(f"{tag}: entry time '{r['entry_time']}' is not HH:MM.")
        try:
            parse_windows(r["windows"])
        except Exception:
            problems.append(f"{tag}: windows '{r['windows']}' should look like 07:00-11:00;13:00-15:00.")
    # trip-level fields must agree across a trip's stops
    for tid, g in df.groupby("trip_id"):
        for c in ["vehicle_id", "vehicle_class", "day", "entry_time", "crossing"]:
            if g[c].nunique() > 1:
                problems.append(f"Trip {tid}: '{c}' differs between its stops.")
    return problems


def to_trips(df: pd.DataFrame) -> list[Trip]:
    trips = []
    for tid, g in df.sort_values(["trip_id", "stop_seq"]).groupby("trip_id", sort=False):
        r = g.iloc[0]
        stops = [
            Stop(s["customer"], s["neighborhood"], parse_windows(s["windows"]), int(s["service_min"]))
            for _, s in g.iterrows()
        ]
        trips.append(Trip(
            trip_id=str(tid), vehicle_id=r["vehicle_id"], vehicle_class=r["vehicle_class"],
            day=r["day"], entry=to_min(r["entry_time"]), crossing=r["crossing"],
            stops=stops, light_load=bool(g["light_load"].all()),
        ))
    return trips


# ---------------------------------------------------------------- timing
@dataclass
class RouteTiming:
    feasible: bool
    depart: int
    entry: int
    stop_times: list[tuple[int, int]]   # (start, end) per stop
    back: int
    wait_min: int
    reason: str = ""


def _next_window_start(t: int, service: int, wins) -> int | None:
    """Earliest start >= t such that the stop fits inside one of its windows."""
    for a, b in wins:
        start = max(t, a)
        if start + service <= b:
            return start
    return None


def time_route(entry: int, stops: list[Stop], s: Settings, check_windows: bool = True) -> RouteTiming:
    """Drive a route that enters the zone at `entry` and visits `stops` in order."""
    t = entry + s.entry_to_first_stop_min
    times, total_wait, prev_hood = [], 0, None
    for st in stops:
        if prev_hood is not None and st.neighborhood != prev_hood:
            t += s.cross_neighborhood_min
        start = _next_window_start(t, st.service_min, st.windows)
        if start is None:
            if check_windows:
                return RouteTiming(False, entry - s.depot_to_zone_min, entry, times, 0, total_wait,
                                   f"{st.customer} cannot be served inside its window")
            start = t
        wait = start - t
        if wait > s.max_wait_min and check_windows:
            return RouteTiming(False, entry - s.depot_to_zone_min, entry, times, 0, total_wait + wait,
                               f"would wait {wait} min in the zone for {st.customer}")
        total_wait += wait
        times.append((start, start + st.service_min))
        t = start + st.service_min
        prev_hood = st.neighborhood
    return RouteTiming(True, entry - s.depot_to_zone_min, entry, times, t + s.zone_to_depot_min, total_wait)


def premium_minutes(depart: int, back: int, s: Settings) -> int:
    early, late = to_min(s.early_cutoff), to_min(s.late_cutoff)
    m = max(0, min(back, early) - depart)
    m += max(0, back - max(depart, late))
    return m
