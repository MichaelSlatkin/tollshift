"""The three language steps (Claude API): parse schedules, explain results, translate what-ifs.

Claude never computes a dollar figure. It turns text into JSON for Python to
check, or turns Python's results into prose using only the numbers it is given.
Every step has a non-AI fallback so the app still runs without an API key.
"""

from __future__ import annotations

import json
import os
import re
import threading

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
- The time stated together with a trip's crossing or its stops is that trip's entry_time: "does three Tribeca
  restaurants around 7 via the Queensboro" enters at 07:00; "goes out again at 1 through the Queens-Midtown Tunnel"
  enters at 13:00. A depot departure time is NOT the entry time and needs no question. A bare hour from 1 to 6 for
  a trip that follows a morning trip the same day is PM.
- Map common names: "Queensboro"/"59th St Bridge" -> "Queensboro Bridge", "Midtown Tunnel" -> "Queens-Midtown Tunnel",
  "Battery Tunnel"/"Brooklyn-Battery" -> "Hugh L. Carey Tunnel".
- A box truck is a small_truck. A tractor-trailer or multi-unit truck is a large_truck.
  A van is small_van ONLY if the dispatcher says it is unmodified (no raised roof or modified body); otherwise set null and ask.
- If a customer's receiving window is stated for a neighborhood, apply it to every stop in that neighborhood.
- If stops are unnamed, call them "<Neighborhood> stop 1", "<Neighborhood> stop 2", ...
- If vehicle_class, day, entry_time or crossing is not stated, set it to null and add a short question to
  "clarifications". Never guess times or vehicle types.
- windows, service_min and light_load are optional: if not stated use null (false for light_load) and do NOT ask about them.
"""

EXPLAINER_PROMPT = """You write for a fleet owner who is not technical. You receive JSON produced by a toll optimizer.

Use ONLY numbers that appear in the JSON. Never compute, round differently, or estimate new figures.
If a figure you want is not in the JSON, leave it out.
Write every dollar amount with two decimals ($14.60, not $14.6) and times as 12-hour with AM/PM.
Write for a person: never mention JSON, "the data", "alternatives" or "optimizer output".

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


WHATIF_EXPLAINER_PROMPT = """You explain to a fleet dispatcher, who is not technical, what a what-if change does to the plan.
You receive JSON from a toll optimizer: the dispatcher's question, the rule changes applied, the best plan
before the change ("before") and the best plan after it ("after"), with fleet-wide weekly totals.

Use ONLY numbers that appear in the JSON. Never compute, round differently, or estimate new figures.
In under 120 words of plain Markdown: say what the best plan is now and its net saving per day, how that
compares with before (use "net_saving_change_per_day"), which stops change time, and the fleet-wide weekly
effect. If the saving dropped, end with one sentence on what the dispatcher could ask the customer for.
Write for a person: never mention JSON, field names such as net_saving_change_per_day, or raw values like -3.8;
say "$3.80 a day less" instead. Use 12-hour times with AM/PM and two decimals on every dollar amount.
"""


# ---------------------------------------------------------------- spending cap
# Claude calls stop once the app has spent BUDGET_USD since it last started, so a shared link can't
# drain the API credit. The tally is shared by every visitor and resets when the app restarts.
# Prices are USD per million tokens for the default model; update them if TOLLSHIFT_MODEL changes.
PRICE_IN_PER_M = float(os.environ.get("TOLLSHIFT_PRICE_IN", "2.00"))
PRICE_OUT_PER_M = float(os.environ.get("TOLLSHIFT_PRICE_OUT", "10.00"))
DEFAULT_BUDGET_USD = 1.00
_spent_usd = 0.0
_spend_lock = threading.Lock()


class BudgetExceeded(RuntimeError):
    pass


def _secret(name: str) -> str | None:
    v = os.environ.get(name)
    if v:
        return v
    try:
        import streamlit as st
        return st.secrets.get(name)
    except Exception:
        return None


def budget() -> float:
    try:
        return float(_secret("TOLLSHIFT_BUDGET_USD") or DEFAULT_BUDGET_USD)
    except ValueError:
        return DEFAULT_BUDGET_USD


def spent() -> float:
    return _spent_usd


def _record(input_tokens: int, output_tokens: int) -> None:
    global _spent_usd
    with _spend_lock:
        _spent_usd += input_tokens * PRICE_IN_PER_M / 1e6 + output_tokens * PRICE_OUT_PER_M / 1e6


def has_key() -> bool:
    return bool(_key())


def available() -> bool:
    """True when Claude can be called: a key is set and the spending cap has not been reached."""
    return has_key() and spent() < budget()


def _key() -> str | None:
    return _secret("ANTHROPIC_API_KEY")


def _call(system: str, user: str, max_tokens: int = 4000) -> str:
    # max_tokens is a ceiling, not a target: it must cover the model's reasoning as well as the visible
    # answer, so the caps are generous. Billing is for tokens actually used.
    if spent() >= budget():
        raise BudgetExceeded(f"the app's Claude spending cap (${budget():.2f}) has been reached")
    import anthropic
    client = anthropic.Anthropic(api_key=_key())
    msg = client.messages.create(
        model=DEFAULT_MODEL, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": user}],
    )
    _record(msg.usage.input_tokens, msg.usage.output_tokens)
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
    asked = " ".join(questions).lower()
    # backstop for fields Claude left empty without asking; skip ones Claude already asked about in its own words
    # (a missing field is still flagged by schedule.validate before anything is priced)
    already = {"entry_time": ("enter", "entry"), "crossing": ("crossing",), "day": ("what day", "which day"),
               "vehicle_class": ("vehicle class",)}
    for i, t in enumerate(data.get("trips", []), start=1):
        tid = t.get("trip_id") or f"trip-{i}"
        for f in ["vehicle_class", "day", "entry_time", "crossing"]:
            if not t.get(f) and not any(k in asked for k in already[f]):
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
    return _call(EXPLAINER_PROMPT, json.dumps(plan_json, indent=1), max_tokens=4000)


def explain_fallback(plan_json: dict) -> str:
    """Template memo used when no API key is set. Same rule: only numbers from the JSON."""
    if "recommended" not in plan_json:      # whole-fleet summary
        d = plan_json
        lines = [f"### Memo: whole fleet, one week ({d['rates']})",
                 f"**Net saving: ${d['weekly_net_saving']:,.2f} per week (${d['annual_net_saving']:,.2f} a year)** "
                 f"(toll ${d['weekly_toll_now']:,.2f} → ${d['weekly_toll_with_plan']:,.2f}, "
                 f"extra labor ${d['weekly_extra_labor']:,.2f}).", ""]
        for c in d["changes"] or []:
            lines.append(f"- {c['Vehicle']}, {c['Day']}: {c['Changes']} (net ${c['Net saving']:,.2f})")
        if not d["changes"]:
            lines.append("- Keep the current plan: no change has a positive net saving.")
        lines += ["", "Changes that move a delivery time need the customer to agree first."]
        return "\n".join(lines)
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
    return _json(_call(system, question, max_tokens=1500))


def explain_whatif(data: dict) -> str:
    return _call(WHATIF_EXPLAINER_PROMPT, json.dumps(data, indent=1), max_tokens=2500)


def explain_whatif_fallback(data: dict) -> str:
    """Template used when no API key is set (or the call fails). Only numbers from the JSON."""
    b, a = data["before"], data["after"]
    delta = data["net_saving_change_per_day"]
    word = "unchanged" if delta == 0 else (f"${abs(delta):.2f} a day {'lower' if delta < 0 else 'higher'}")
    lines = [f"**{data['vehicle_id']}, {data['day']}:** before the change the best plan was "
             f"*{b['option']}* (net ${b['net_saving_per_day']:.2f} a day). With the new rule it is "
             f"*{a['option']}* (toll ${a['toll_per_day']:.2f}, extra labor ${a['extra_labor_per_day']:.2f}, "
             f"net ${a['net_saving_per_day']:.2f} a day), which is {word}."]
    for c in a["changes"]:
        lines.append(f"- {c}")
    lines.append(f"\nFleet-wide, the weekly net saving goes from ${data['fleet_weekly_net_saving_before']:,.2f} "
                 f"to ${data['fleet_weekly_net_saving_after']:,.2f}.")
    return "\n".join(lines)
