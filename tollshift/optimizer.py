"""Rule-based optimizer: shift, merge and swap levers under dispatcher constraints.

For each vehicle-day the optimizer enumerates candidate plans:
  1. Merge: split the day's trips into consecutive groups; each group becomes
     one zone entry (the truck stays inside the zone between them).
  2. Shift: each group may keep its time, enter just before peak starts
     ("early") or after 9 PM ("late").
  3. Swap: a light-load group may go in an unmodified small van (charged once a day).

A plan is kept only if every stop is served inside a receiving window, waits
stay under the limit, routes don't overlap, and the driver's day fits the
shift and departure/return limits. Plans are scored as toll saved minus extra
labor. All math is plain Python, so every figure is exact and reproducible.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

import pandas as pd

from . import rates
from .cost import price_entries
from .schedule import Settings, Trip, Stop, time_route, premium_minutes, to_min, to_hhmm, format_windows

MAX_TRIPS_FOR_MERGE = 6


@dataclass
class Route:
    trips: list[Trip]
    timing: str          # as_is | early | late
    vehicle_class: str
    entry: int
    crossing: str
    stops: list[Stop]
    depart: int = 0
    back: int = 0
    stop_times: list = field(default_factory=list)
    wait_min: int = 0
    swapped: bool = False

    @property
    def trip_ids(self) -> list[str]:
        return [t.trip_id for t in self.trips]


@dataclass
class Plan:
    vehicle_id: str
    day: str
    routes: list[Route]
    toll: float
    labor_extra: float
    toll_saved: float
    net_saving: float
    label: str
    changes: list[str]
    swaps: int


def _partitions(n: int):
    """All ways to split n ordered items into consecutive groups."""
    for cuts in itertools.product([False, True], repeat=max(n - 1, 0)):
        groups, cur = [], [0]
        for i, cut in enumerate(cuts, start=1):
            if cut:
                cur.append(i)
            else:
                groups.append(cur)
                cur = [i]
        groups.append(cur)
        yield groups


def _timing_options(trips: list[Trip], stops: list[Stop], s: Settings) -> list[tuple[str, int]]:
    first = trips[0]
    opts = [("as_is", first.entry)]
    if not s.allow_shift:
        return opts
    lead = s.entry_to_first_stop_min
    earliest_entry = to_min(s.earliest_departure) + s.depot_to_zone_min
    first_open = stops[0].windows[0][0]
    ps = rates.peak_start(first.day)
    early = min(ps - 1, first_open - lead)
    early = max(early, earliest_entry)
    if early < ps and not (early == first.entry):
        opts.append(("early", early))
    late = max(rates.PEAK_END, first_open - lead)
    if late != first.entry:
        opts.append(("late", late))
    # drop shifts that don't change the period (as_is already overnight)
    if not rates.is_peak(first.day, first.entry):
        opts = [o for o in opts if o[0] == "as_is"]
    return opts


def _build_route(trips, timing, entry, vclass, s: Settings) -> Route | None:
    stops = [st for t in trips for st in t.stops]
    check = not (timing == "as_is" and len(trips) == 1)  # keep the dispatcher's own trip as given
    rt = time_route(entry, stops, s, check_windows=check)
    if not rt.feasible:
        return None
    return Route(trips=trips, timing=timing, vehicle_class=vclass, entry=entry,
                 crossing=trips[0].crossing, stops=stops, depart=rt.depart, back=rt.back,
                 stop_times=rt.stop_times, wait_min=rt.wait_min,
                 swapped=(vclass != trips[0].vehicle_class))


def _plan_toll(vehicle_id: str, day: str, routes: list[Route], phase: str) -> float:
    entries, van_n = [], 0
    for r in routes:
        vid = vehicle_id
        if r.swapped:
            van_n += 1
            vid = f"{vehicle_id}-van{van_n}"
        entries.append({"trip_id": "+".join(r.trip_ids), "vehicle_id": vid, "vehicle_class": r.vehicle_class,
                        "day": day, "entry": r.entry, "crossing": r.crossing})
    return round(float(price_entries(entries, phase)["billed"].sum()), 2)


def _labor_cost(routes: list[Route], s: Settings) -> float:
    prem = sum(premium_minutes(r.depart, r.back, s) for r in routes)
    cost = prem / 60 * s.premium_per_hour
    if s.hourly_wage:
        truck = [r for r in routes if not r.swapped]
        span = (max(r.back for r in truck) - min(r.depart for r in truck)) if truck else 0
        span += sum(r.back - r.depart for r in routes if r.swapped)
        cost += span / 60 * s.hourly_wage
    return cost


def _feasible_day(routes: list[Route], s: Settings) -> bool:
    for r in routes:
        if r.depart < to_min(s.earliest_departure) or r.back > to_min(s.latest_return):
            return False
    truck = sorted([r for r in routes if not r.swapped], key=lambda r: r.depart)
    for a, b in zip(truck, truck[1:]):
        if a.back > b.depart:
            return False
    if truck and (truck[-1].back - truck[0].depart) > s.max_shift_hours * 60:
        return False
    return True


def _describe(route: Route) -> list[str]:
    out = []
    ids = route.trip_ids
    if len(ids) > 1:
        out.append(f"Merge trips {' + '.join(ids)} into one zone entry")
    orig = route.trips[0].entry
    if route.timing != "as_is":
        out.append(f"Enter at {to_hhmm(route.entry)} instead of {to_hhmm(orig)} (overnight rate)")
    if route.swapped:
        out.append(f"Send trip {'+'.join(ids)} in an unmodified small van")
    return out


def _label(changes: list[str]) -> str:
    kinds = []
    if any(c.startswith("Enter at") for c in changes):
        kinds.append("Shift")
    if any(c.startswith("Merge") for c in changes):
        kinds.append("Merge")
    if any("small van" in c for c in changes):
        kinds.append("Swap")
    return " + ".join(kinds) if kinds else "Current plan"


def optimize_vehicle_day(trips: list[Trip], s: Settings, allow_swap: bool | None = None) -> list[Plan]:
    """Return every feasible plan for one vehicle-day, best first. The current plan is always included."""
    trips = sorted(trips, key=lambda t: t.entry)
    vid, day = trips[0].vehicle_id, trips[0].day
    swap_ok = s.allow_swap if allow_swap is None else allow_swap

    # baseline: the dispatcher's own plan, priced and timed as given
    base_routes = [_build_route([t], "as_is", t.entry, t.vehicle_class, s) for t in trips]
    base_toll = _plan_toll(vid, day, base_routes, s.phase)
    base_labor = _labor_cost(base_routes, s)

    merge_ok = s.allow_merge and len(trips) <= MAX_TRIPS_FOR_MERGE
    partitions = _partitions(len(trips)) if merge_ok else [[[i] for i in range(len(trips))]]

    plans, seen = [], set()
    for groups in partitions:
        per_group = []
        for g in groups:
            gtrips = [trips[i] for i in g]
            stops = [st for t in gtrips for st in t.stops]
            vclasses = [gtrips[0].vehicle_class]
            if (swap_ok and gtrips[0].vehicle_class != "small_van"
                    and all(t.light_load for t in gtrips)):
                vclasses.append("small_van")
            opts = []
            for timing, entry in _timing_options(gtrips, stops, s):
                for vc in vclasses:
                    r = _build_route(gtrips, timing, entry, vc, s)
                    if r:
                        opts.append(r)
            per_group.append(opts)
        for combo in itertools.product(*per_group):
            routes = list(combo)
            if not _feasible_day(routes, s):
                continue
            key = tuple((tuple(r.trip_ids), r.entry, r.vehicle_class) for r in routes)
            if key in seen:
                continue
            seen.add(key)
            toll = _plan_toll(vid, day, routes, s.phase)
            swaps = sum(r.swapped for r in routes)
            labor_extra = round(_labor_cost(routes, s) - base_labor + swaps * s.van_cost_per_day, 2)
            saved = round(base_toll - toll, 2)
            changes = [c for r in routes for c in _describe(r)]
            plans.append(Plan(vid, day, routes, toll, labor_extra, saved,
                              round(saved - labor_extra, 2), _label(changes), changes, swaps))

    plans.sort(key=lambda p: (-p.net_saving, len(p.changes)))
    # make sure the current plan is present and labelled
    if not any(not p.changes for p in plans):
        plans.append(Plan(vid, day, base_routes, base_toll, 0.0, 0.0, 0.0, "Current plan", [], 0))
    return plans


@dataclass
class FleetResult:
    best: dict            # (vehicle_id, day) -> Plan
    options: dict         # (vehicle_id, day) -> list[Plan]
    current: dict         # (vehicle_id, day) -> Plan (current plan)


def optimize_fleet(trips: list[Trip], s: Settings) -> FleetResult:
    by_vd: dict[tuple, list[Trip]] = {}
    for t in trips:
        by_vd.setdefault((t.vehicle_id, t.day), []).append(t)

    options, best, current = {}, {}, {}
    for key, ts in by_vd.items():
        plans = optimize_vehicle_day(ts, s)
        options[key] = plans
        current[key] = next(p for p in plans if not p.changes)
        good = [p for p in plans if p.net_saving > 0]
        best[key] = good[0] if good else current[key]

    # enforce the spare-van pool per day: drop the least valuable swaps first
    if s.allow_swap:
        for day in rates.DAYS:
            while True:
                keys = [k for k in best if k[1] == day and best[k].swaps > 0]
                used = sum(best[k].swaps for k in keys)
                if used <= s.spare_vans_per_day:
                    break

                def no_swap_best(k):
                    alts = [p for p in options[k] if p.swaps == 0 and p.net_saving > 0]
                    return alts[0] if alts else current[k]

                k = min(keys, key=lambda k: best[k].net_saving - no_swap_best(k).net_saving)
                best[k] = no_swap_best(k)
    return FleetResult(best, options, current)


# ---------------------------------------------------------------- outputs
def plan_table(plans: list[Plan], limit: int = 6) -> pd.DataFrame:
    rows = []
    for p in plans[:limit]:
        rows.append({
            "Option": p.label,
            "What changes": "; ".join(p.changes) if p.changes else "Nothing",
            "Toll per day": p.toll,
            "Extra labor per day": p.labor_extra,
            "Net saving per day": p.net_saving,
        })
    return pd.DataFrame(rows)


def fleet_summary(res: FleetResult) -> pd.DataFrame:
    rows = []
    for key, p in sorted(res.best.items(), key=lambda kv: (kv[0][0], rates.DAYS.index(kv[0][1]))):
        cur = res.current[key]
        rows.append({
            "Vehicle": key[0], "Day": key[1],
            "Current toll": cur.toll, "New toll": p.toll,
            "Extra labor": p.labor_extra, "Net saving": p.net_saving,
            "Changes": "; ".join(p.changes) if p.changes else "Keep as is",
        })
    return pd.DataFrame(rows)


def revised_schedule(res: FleetResult) -> pd.DataFrame:
    """The recommended week in the upload CSV format, plus planned times and the change made."""
    rows = []
    for (vid, day), p in res.best.items():
        van_n = 0
        for r in p.routes:
            vehicle = vid
            if r.swapped:
                van_n += 1
                vehicle = f"{vid}-van{van_n}"
            change = "; ".join(_describe(r)) or "unchanged"
            tid = "+".join(r.trip_ids)
            for seq, (st, (a, b)) in enumerate(zip(r.stops, r.stop_times), start=1):
                rows.append({
                    "trip_id": tid, "vehicle_id": vehicle, "vehicle_class": r.vehicle_class,
                    "day": day, "entry_time": to_hhmm(r.entry), "crossing": r.crossing,
                    "stop_seq": seq, "customer": st.customer, "neighborhood": st.neighborhood,
                    "windows": format_windows(st.windows), "service_min": st.service_min,
                    "light_load": all(t.light_load for t in r.trips),
                    "planned_arrival": to_hhmm(a), "depart_depot": to_hhmm(r.depart),
                    "back_at_depot": to_hhmm(r.back), "change": change,
                })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["_d"] = df["day"].map(rates.DAYS.index)
        df = df.sort_values(["vehicle_id", "_d", "depart_depot", "stop_seq"]).drop(columns="_d")
    return df


def plan_to_json(plans: list[Plan], best: Plan, current: Plan) -> dict:
    """Structured data handed to the explainer. Claude may only use these numbers."""
    def p2d(p: Plan):
        return {"option": p.label, "changes": p.changes, "toll_per_day": p.toll,
                "extra_labor_per_day": p.labor_extra, "toll_saved_per_day": p.toll_saved,
                "net_saving_per_day": p.net_saving,
                "routes": [{"trips": r.trip_ids, "entry_time": to_hhmm(r.entry), "crossing": r.crossing,
                            "vehicle_class": r.vehicle_class,
                            "stops": [{"customer": st.customer, "neighborhood": st.neighborhood,
                                       "arrival": to_hhmm(a)} for st, (a, _) in zip(r.stops, r.stop_times)]}
                           for r in p.routes]}
    return {"vehicle_id": best.vehicle_id, "day": best.day, "current": p2d(current),
            "recommended": p2d(best), "alternatives": [p2d(p) for p in plans[:4]]}
