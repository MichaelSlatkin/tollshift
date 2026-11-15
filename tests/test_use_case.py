"""Reproduces the report's use case: Queens Provisions, Truck 4, Tuesday."""

import io

import pandas as pd
import pytest

from tollshift import rates
from tollshift.schedule import Settings, load_csv, to_trips, validate
from tollshift.optimizer import optimize_vehicle_day, optimize_fleet, revised_schedule
from tollshift.cost import cost_summary, weekly_totals

TRUCK4 = """trip_id,vehicle_id,vehicle_class,day,entry_time,crossing,stop_seq,customer,neighborhood,windows,service_min,light_load
T4-TUE-1,Truck 4,small_truck,Tue,07:00,Queensboro Bridge,1,Tribeca Bistro,Tribeca,05:00-11:00,25,false
T4-TUE-1,Truck 4,small_truck,Tue,07:00,Queensboro Bridge,2,Duane St Kitchen,Tribeca,05:00-11:00,25,false
T4-TUE-1,Truck 4,small_truck,Tue,07:00,Queensboro Bridge,3,Hudson Oyster Bar,Tribeca,05:00-11:00,25,false
T4-TUE-2,Truck 4,small_truck,Tue,13:00,Queens-Midtown Tunnel,1,Bryant Park Deli,Midtown,07:00-11:00;13:00-15:00,25,false
T4-TUE-2,Truck 4,small_truck,Tue,13:00,Queens-Midtown Tunnel,2,Madison Ave Cafe,Midtown,07:00-11:00;13:00-15:00,25,false
"""


def trips():
    df = load_csv(io.StringIO(TRUCK4))
    assert validate(df) == []
    return to_trips(df)


def test_rates_today_and_2031():
    assert rates.peak_toll("small_truck", "current") == 14.40
    assert rates.peak_toll("small_truck", "2031") == 24.00
    assert rates.peak_toll("large_truck", "current") == 21.60
    assert rates.peak_toll("small_van", "current") == 9.00
    assert rates.crossing_credit("small_truck", "Lincoln Tunnel", "current") == 7.20
    assert rates.crossing_credit("small_truck", "Queens-Midtown Tunnel", "current") == 3.60
    assert rates.crossing_credit("large_truck", "Holland Tunnel", "current") == 12.00
    assert rates.entry_charge("small_truck", "Tue", 4 * 60 + 45, "Queensboro Bridge", "current")["charge"] == 3.60
    assert not rates.is_peak("Sat", 8 * 60)          # weekend peak starts at 9
    assert rates.is_peak("Sat", 9 * 60)


def test_current_plan_cost():
    plans = optimize_vehicle_day(trips(), Settings())
    cur = next(p for p in plans if not p.changes)
    # 14.40 (Queensboro, no credit) + 14.40 - 3.60 (Queens-Midtown credit) = 25.20
    assert cur.toll == 25.20


def test_best_plan_is_shift_plus_merge():
    plans = optimize_vehicle_day(trips(), Settings())
    best = plans[0]
    assert best.label == "Shift + Merge"
    assert best.toll == 3.60
    assert best.labor_extra == 7.00          # 1.75 h before 6 AM x $4
    assert best.net_saving == 14.60
    r = best.routes[0]
    assert r.entry == 4 * 60 + 45 and r.depart == 4 * 60 + 15


def test_shift_only_option():
    plans = optimize_vehicle_day(trips(), Settings())
    shift = next(p for p in plans if p.label == "Shift")
    assert shift.toll == 14.40 and shift.labor_extra == 7.00 and shift.net_saving == 3.80


def test_2031_rates():
    plans = optimize_vehicle_day(trips(), Settings(phase="2031"))
    cur = next(p for p in plans if not p.changes)
    assert cur.toll == 42.00                  # 24 + (24 - 6)
    assert plans[0].net_saving == 29.00       # 42 - 6 - 7


def test_what_if_midtown_after_10():
    df = load_csv(io.StringIO(TRUCK4))
    df.loc[df.neighborhood == "Midtown", "windows"] = "10:00-11:00;13:00-15:00"
    plans = optimize_vehicle_day(to_trips(df), Settings())
    # shift+merge now needs a 3h15m wait in the zone -> rejected by the 60-min wait limit
    assert not any(p.label == "Shift + Merge" for p in plans)
    # merging at the original 7 AM time still works: Midtown at 10:00 after a 60-min wait
    assert plans[0].label == "Merge" and plans[0].net_saving == 10.80


def test_sample_fleet_runs():
    df = load_csv("data/sample_fleet.csv")
    assert validate(df) == []
    t = to_trips(df)
    totals = weekly_totals(cost_summary(t))
    assert len(totals) == 3
    res = optimize_fleet(t, Settings())
    out = revised_schedule(res)
    assert not out.empty
    assert sum(p.net_saving for p in res.best.values()) >= 0
