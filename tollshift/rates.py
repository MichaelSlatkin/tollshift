"""MTA Congestion Relief Zone toll rules (E-ZPass rates).

Every dollar figure in TollShift comes from this module. Nothing here is
estimated by the LLM.

Sources: MTA toll schedule (mta.info), NYC 311 (portal.311.nyc.gov KA-03612),
MTA 2031 rate flyer (mta.info/document/131571).

Full (2031) peak tolls: passenger/small van $15, small truck $24, large truck $36.
Phase-in: 60% of full toll 2025-2027, 80% 2028-2030, 100% from 2031.
Overnight = 25% of the peak toll (75% off). No crossing credits overnight.

Crossing credits (peak, E-ZPass only). Full-phase amounts:
  Lincoln / Holland tunnels:         car $5,   small truck $12, large truck $20
  Queens-Midtown / Hugh L. Carey:    half of the above
Credits scale with the same phase factor (so today: small truck $7.20 at
Lincoln/Holland and $3.60 at Queens-Midtown/Hugh Carey).
"""

from __future__ import annotations

PHASES = {
    "current": 0.60,  # 2025-2027
    "2028": 0.80,     # 2028-2030
    "2031": 1.00,     # 2031 onward
}
PHASE_LABELS = {"current": "Today (2025-27)", "2028": "2028 rates", "2031": "2031 rates"}

VEHICLE_CLASSES = ["small_van", "small_truck", "large_truck"]
CLASS_LABELS = {
    "small_van": "Small van (unmodified)",
    "small_truck": "Small truck (box truck)",
    "large_truck": "Large truck (multi-unit)",
}

FULL_PEAK_TOLL = {"small_van": 15.00, "small_truck": 24.00, "large_truck": 36.00}
OVERNIGHT_FACTOR = 0.25

# Vans/cars are charged at most once a day; trucks are charged on every entry.
CHARGED_ONCE_A_DAY = {"small_van": True, "small_truck": False, "large_truck": False}

FULL_CREDIT_LINCOLN_HOLLAND = {"small_van": 5.00, "small_truck": 12.00, "large_truck": 20.00}

CROSSINGS = [
    "Queensboro Bridge",
    "Williamsburg Bridge",
    "Manhattan Bridge",
    "Brooklyn Bridge",
    "Lincoln Tunnel",
    "Holland Tunnel",
    "Queens-Midtown Tunnel",
    "Hugh L. Carey Tunnel",
    "60th St",
]
CREDIT_SHARE = {  # share of the Lincoln/Holland credit each crossing earns
    "Lincoln Tunnel": 1.0,
    "Holland Tunnel": 1.0,
    "Queens-Midtown Tunnel": 0.5,
    "Hugh L. Carey Tunnel": 0.5,
}

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
DAYS = WEEKDAYS + ["Sat", "Sun"]


def is_peak(day: str, minute_of_day: int) -> bool:
    """Peak: weekdays 5 AM-9 PM, weekends 9 AM-9 PM. Everything else is overnight."""
    start = 5 * 60 if day in WEEKDAYS else 9 * 60
    return start <= (minute_of_day % 1440) < 21 * 60


def peak_start(day: str) -> int:
    return 5 * 60 if day in WEEKDAYS else 9 * 60


PEAK_END = 21 * 60


def peak_toll(vclass: str, phase: str) -> float:
    return round(FULL_PEAK_TOLL[vclass] * PHASES[phase], 2)


def crossing_credit(vclass: str, crossing: str, phase: str) -> float:
    share = CREDIT_SHARE.get(crossing, 0.0)
    return round(FULL_CREDIT_LINCOLN_HOLLAND[vclass] * share * PHASES[phase], 2)


def entry_charge(vclass: str, day: str, minute_of_day: int, crossing: str, phase: str) -> dict:
    """Price one entry. Returns the toll, credit and net charge with a reason string."""
    toll = peak_toll(vclass, phase)
    if is_peak(day, minute_of_day):
        credit = min(crossing_credit(vclass, crossing, phase), toll)
        period = "peak"
    else:
        toll = round(toll * OVERNIGHT_FACTOR, 2)
        credit = 0.0
        period = "overnight"
    return {
        "period": period,
        "toll": toll,
        "credit": credit,
        "charge": round(toll - credit, 2),
    }


def rate_table() -> list[dict]:
    """Human-readable rate table for the UI."""
    rows = []
    for vc in VEHICLE_CLASSES:
        for ph in PHASES:
            p = peak_toll(vc, ph)
            rows.append({
                "Vehicle": CLASS_LABELS[vc],
                "Phase": PHASE_LABELS[ph],
                "Peak": p,
                "Overnight": round(p * OVERNIGHT_FACTOR, 2),
                "Credit (Lincoln/Holland)": crossing_credit(vc, "Lincoln Tunnel", ph),
                "Credit (Queens-Midtown/Carey)": crossing_credit(vc, "Queens-Midtown Tunnel", ph),
                "Charged": "Once a day" if CHARGED_ONCE_A_DAY[vc] else "Every entry",
            })
    return rows
