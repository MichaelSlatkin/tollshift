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


def test_whatif_explanation_and_fleet_memo_templates_use_only_given_numbers():
    """The no-key templates (also the fallback if a Claude call fails mid-demo)."""
    from tollshift.optimizer import optimize_fleet, fleet_summary, plan_to_json
    df = load_csv("data/sample_fleet.csv")
    res = optimize_fleet(to_trips(df), Settings())
    df2, s2, log = apply_changes(df, Settings(), [
        {"target": "neighborhood", "name": "Midtown", "field": "earliest", "new_value": "10:00"}])
    res2 = optimize_fleet(to_trips(df2), s2)
    k = ("Truck 4", "Tue")
    wi = {"question": "q", "rule_changes_applied": log, "vehicle_id": k[0], "day": k[1],
          "before": plan_to_json(res.options[k], res.best[k], res.current[k])["recommended"],
          "after": plan_to_json(res2.options[k], res2.best[k], res2.current[k])["recommended"],
          "net_saving_change_per_day": round(res2.best[k].net_saving - res.best[k].net_saving, 2),
          "fleet_weekly_net_saving_before": 308.52, "fleet_weekly_net_saving_after": 217.72}
    note = llm.explain_whatif_fallback(wi)
    assert "Shift + Merge" in note and "*Merge*" in note
    assert "$14.60" in note and "$10.80" in note and "$3.80 a day lower" in note

    s = fleet_summary(res)
    fleet = {"scope": "whole fleet, one week", "rates": "Today (2025-27)", "weekly_toll_now": 774.0,
             "weekly_toll_with_plan": 259.2, "weekly_extra_labor": 206.28, "weekly_net_saving": 308.52,
             "annual_net_saving": 16043.04,
             "changes": s[s["Net saving"] > 0][["Vehicle", "Day", "Changes", "Net saving"]].to_dict("records")}
    memo = llm.explain_fallback(fleet)
    assert "$308.52 per week" in memo and "$16,043.04 a year" in memo and "Truck 4, Tue" in memo
    json.dumps(fleet)  # what the app sends to Claude must be serializable


def test_spending_cap_blocks_calls_once_budget_is_used(monkeypatch):
    import pytest
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("TOLLSHIFT_BUDGET_USD", "1.00")
    monkeypatch.setattr(llm, "_spent_usd", 0.0)
    assert llm.available()
    llm._record(100_000, 50_000)                 # $0.20 + $0.50 at $2 / $10 per million tokens
    assert round(llm.spent(), 2) == 0.70 and llm.available()
    llm._record(0, 30_000)                       # +$0.30 -> $1.00, cap reached
    assert not llm.available()
    with pytest.raises(llm.BudgetExceeded):
        llm._call("system", "user")              # refused before any request is made
