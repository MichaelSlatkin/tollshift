"""Exercise the Claude glue code with canned replies (no API key needed)."""
import json
from tollshift import llm
from tollshift.schedule import normalize, validate, to_trips, Settings, load_csv
from tollshift.whatif import apply_changes
from tollshift.optimizer import optimize_vehicle_day

PARSED = {"trips": [
  {"trip_id": "T4-1", "vehicle_id": "Truck 4", "vehicle_class": "small_truck", "day": "Tue", "entry_time": "07:00",
   "crossing": "Queensboro Bridge", "light_load": False,
   "stops": [{"customer": f"Tribeca stop {i}", "neighborhood": "Tribeca", "windows": "05:00-11:00", "service_min": None}
             for i in (1, 2, 3)]},
  {"trip_id": "T4-2", "vehicle_id": "Truck 4", "vehicle_class": "small_truck", "day": "Tue", "entry_time": "13:00",
   "crossing": "Queens-Midtown Tunnel", "light_load": False,
   "stops": [{"customer": f"Midtown stop {i}", "neighborhood": "Midtown", "windows": "07:00-11:00;13:00-15:00",
              "service_min": None} for i in (1, 2)]}],
 "clarifications": []}


def test_parse_and_whatif(monkeypatch):
    monkeypatch.setattr(llm, "_call", lambda *a, **k: "```json\n" + json.dumps(PARSED) + "\n```")
    df, qs = llm.parse_schedule("anything")
    df = normalize(df)
    assert qs == [] and validate(df) == []
    assert optimize_vehicle_day(to_trips(df), Settings())[0].net_saving == 14.60

    reply = {"changes": [{"target": "neighborhood", "name": "Midtown", "field": "earliest", "new_value": "10:00"}],
             "clarification": None}
    monkeypatch.setattr(llm, "_call", lambda *a, **k: json.dumps(reply))
    wi = llm.translate_whatif("What if Midtown can't receive before 10?", ["Midtown"], [])
    df2, s2, log = apply_changes(df, Settings(), wi["changes"])
    assert set(df2[df2.neighborhood == "Midtown"].windows) == {"10:00-11:00;13:00-15:00"}
    assert optimize_vehicle_day(to_trips(df2), s2)[0].net_saving == 10.80


def test_missing_fields_become_questions(monkeypatch):
    bad = {"trips": [{"trip_id": "x", "vehicle_id": "Van 2", "vehicle_class": None, "day": "Mon",
                      "entry_time": "08:00", "crossing": "Lincoln Tunnel", "stops": [{"customer": "A", "neighborhood": "Chelsea"}]}],
           "clarifications": ["Is Van 2 modified (raised roof)?"]}
    monkeypatch.setattr(llm, "_call", lambda *a, **k: json.dumps(bad))
    df, qs = llm.parse_schedule("x")
    assert any("vehicle class" in q for q in qs) and any("raised roof" in q for q in qs)
    assert validate(normalize(df))  # Python refuses to price it until answered
