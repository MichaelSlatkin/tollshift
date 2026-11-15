"""The three language steps (Claude API): parse schedules, explain results, translate what-ifs.

Claude never computes a dollar figure. It turns text into JSON for Python to
check, or turns Python's results into prose using only the numbers it is given.
Every step has a non-AI fallback so the app still runs without an API key.
"""

from __future__ import annotations

import json
import os
import re

import pandas as pd

from . import rates
from .schedule import COLUMNS, parse_windows

DEFAULT_MODEL = os.environ.get("TOLLSHIFT_MODEL", "claude-sonnet-5-5")

PARSER_PROMPT = f"""You convert a fleet dispatcher's description of a schedule into JSON trips for a toll calculator.

Output ONLY a JSON object, no prose, matching this schema:
{{"trips": [{{"trip_id": str, "vehicle_id": str,
  "vehicle_class": "small_van" | "small_truck" | "large_truck" | null,
  "day": "Mon"|"Tue"|"Wed"|"Thu"|"Fri"|"Sat"|"Sun" | null,
  "entry_time": "HH:MM" (24-hour, when the vehicle enters Manhattan below 60th St) | null,
  "crossing": one of {rates.CROSSINGS} | null,
  "light_load": bool,
  "stops": [{{"customer": str, "neighborhood": str,
             "windows": "HH:MM-HH:MM;HH:MM-HH:MM" | null, "service_min": int | null}}]}}],
 "clarifications": [str]}}

Rules:
- Each separate entry into the zone is its own trip. If a vehicle returns to the depot and goes out again, that is a second trip.
- "Around 7" with no AM/PM for a morning delivery means 07:00. Use 24-hour times.
- Map common names: "Queensboro"/"59th St Bridge" -> "Queensboro Bridge", "Midtown Tunnel" -> "Queens-Midtown Tunnel",
  "Battery Tunnel"/"Brooklyn-Battery" -> "Hugh L. Carey Tunnel".
- A box truck is a small_truck. A tractor-trailer or multi-unit truck is a large_truck.
  A van is small_van ONLY if the dispatcher says it is unmodified (no raised roof or modified body); otherwise set null and ask.
- If a customer's receiving window is stated for a neighborhood, apply it to every stop in that neighborhood.
- If stops are unnamed, call them "<Neighborhood> stop 1", "<Neighborhood> stop 2", ...
- If any field is not stated, set it to null and add a short question to "clarifications". Never guess times or vehicle types.
"""

EXPLAINER_PROMPT = """You write for a fleet owner who is not technical. You receive JSON produced by a toll optimizer.

Use ONLY numbers that appear in the JSON. Never compute, round differently, or estimate new figures.
If a figure you want is not in the JSON, leave it out.

Write two sections in Markdown:
1. "Memo" (under 200 words): lead with the net saving. Then one line per recommended change: what moves,
   toll saved, extra labor, net. Flag any change that needs a customer to agree to a new delivery time.
2. "Customer message": a short, friendly message (2-4 sentences) to the affected customers asking them to accept
   the new delivery time, naming the time from the JSON. One message per neighborhood whose time changes.
"""

WHATIF_PROMPT = f"""Translate a fleet dispatcher's what-if question into constraint changes for a toll optimizer.

Output ONLY JSON: {{"changes": [{{"target": "customer"|"neighborhood"|"vehicle"|"setting",
  "name": str, "field": str, "new_value": str|number|bool}}], "clarification": str|null}}

Fields you may use:
- target customer/neighborhood: "earliest" (HH:MM, customer can't receive before this), "latest" (HH:MM, can't receive
  after this), "windows" (replace windows, "HH:MM-HH:MM;HH:MM-HH:MM")
- target vehicle (name = vehicle id like "Truck 4"): "vehicle_class" (small_van|small_truck|large_truck), "light_load" (bool)
- target setting (name = the setting): one of premium_per_hour, max_shift_hours, max_wait_min, earliest_departure,
  latest_return, spare_vans_per_day, allow_swap, allow_shift, allow_merge, phase ("current"|"2028"|"2031"),
  hourly_wage, van_cost_per_day

Known neighborhoods: {{neighborhoods}}
Known customers: {{customers}}

If the question cannot be expressed with these fields, return an empty "changes" list and put a clarifying question
in "clarification".
"""


def has_key() -> bool:
    return bool(_key())


def _key() -> str | None:
    k = os.environ.get("ANTHROPIC_API_KEY")
    if k:
        return k
    try:
        import streamlit as st
        return st.secrets.get("ANTHROPIC_API_KEY")
    except Exception:
        return None


def _call(system: str, user: str, max_tokens: int = 2000) -> str:
    import anthropic
    client = anthropic.Anthropic(api_key=_key())
    msg = client.messages.create(
        model=DEFAULT_MODEL, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": user}],
    )
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def _json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


# ---------------------------------------------------------------- 1. parser
def parse_schedule(text: str) -> tuple[pd.DataFrame, list[str]]:
    """Plain English -> schedule DataFrame (upload format) + clarification questions."""
    data = _json(_call(PARSER_PROMPT, text))
    rows, questions = [], list(data.get("clarifications") or [])
    for i, t in enumerate(data.get("trips", []), start=1):
        tid = t.get("trip_id") or f"trip-{i}"
        for f in ["vehicle_class", "day", "entry_time", "crossing"]:
            if not t.get(f):
                questions.append(f"Trip {tid}: what is the {f.replace('_', ' ')}?")
        for seq, s in enumerate(t.get("stops") or [], start=1):
            win = s.get("windows") or ""
            try:
                parse_windows(win)
            except Exception:
                questions.append(f"Trip {tid}: couldn't read the window '{win}' for {s.get('customer')}.")
                win = ""
            rows.append({
                "trip_id": tid, "vehicle_id": t.get("vehicle_id") or "", "vehicle_class": t.get("vehicle_class") or "",
                "day": t.get("day") or "", "entry_time": t.get("entry_time") or "", "crossing": t.get("crossing") or "",
                "stop_seq": seq, "customer": s.get("customer") or f"stop {seq}",
                "neighborhood": s.get("neighborhood") or "", "windows": win,
                "service_min": s.get("service_min") or 25, "light_load": bool(t.get("light_load")),
            })
    return pd.DataFrame(rows, columns=COLUMNS), questions


# ---------------------------------------------------------------- 2. explainer
def explain(plan_json: dict) -> str:
    return _call(EXPLAINER_PROMPT, json.dumps(plan_json, indent=1), max_tokens=1200)


def explain_fallback(plan_json: dict) -> str:
    """Template memo used when no API key is set. Same rule: only numbers from the JSON."""
    rec, cur = plan_json["recommended"], plan_json["current"]
    lines = [f"### Memo: {plan_json['vehicle_id']}, {plan_json['day']}",
             f"**Net saving: ${rec['net_saving_per_day']:.2f} per day** "
             f"(toll ${cur['toll_per_day']:.2f} → ${rec['toll_per_day']:.2f}, "
             f"extra labor ${rec['extra_labor_per_day']:.2f}).", ""]
    for c in rec["changes"] or ["Keep the current plan."]:
        lines.append(f"- {c}")
    new_times = {}
    for r in rec["routes"]:
        for s in r["stops"]:
            new_times.setdefault(s["neighborhood"], s["arrival"])
    lines += ["", "### Customer message"]
    for hood, t in new_times.items():
        lines.append(f"**{hood}:** Hi, we're adjusting our delivery routes to keep costs down. "
                     f"Could we deliver to you starting around {t}? Let us know if that time doesn't work.")
    return "\n".join(lines)


# ---------------------------------------------------------------- 3. what-if
def translate_whatif(question: str, neighborhoods: list[str], customers: list[str]) -> dict:
    system = WHATIF_PROMPT.replace("{neighborhoods}", ", ".join(sorted(set(neighborhoods)))) \
                          .replace("{customers}", ", ".join(sorted(set(customers))))
    return _json(_call(system, question, max_tokens=600))
