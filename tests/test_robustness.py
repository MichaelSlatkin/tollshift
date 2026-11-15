"""Inputs a live demo can throw at the app: blank table rows and odd what-if replies from Claude."""
import pandas as pd

from tollshift.schedule import COLUMNS, Settings, load_csv, normalize, validate
from tollshift.whatif import apply_changes


def test_blank_row_from_table_editor_is_empty_not_nan():
    df = load_csv("data/sample_fleet.csv")
    blank = pd.DataFrame([{c: None for c in COLUMNS}])
    out = normalize(pd.concat([df, blank], ignore_index=True))
    last = out.iloc[-1]
    assert last["trip_id"] == "" and last["vehicle_class"] == "" and last["windows"] == ""
    assert "nan" not in " ".join(validate(out))


def test_bad_whatif_changes_are_skipped_not_raised():
    df = load_csv("data/sample_fleet.csv")
    s = Settings()
    changes = [
        {"target": "neighborhood", "name": "Midtown", "field": "earliest", "new_value": "10am"},  # not HH:MM
        {"target": "setting", "name": "phase", "new_value": "2029"},                              # unknown phase
        {"target": "vehicle", "name": "Truck 1", "field": "vehicle_class", "new_value": "bus"},
        "not a dict",
        {"target": "neighborhood", "name": "midtown", "field": "earliest", "new_value": "10:00"},  # valid
    ]
    df2, s2, log = apply_changes(df, s, changes)
    assert s2.phase == "current"
    assert set(df2[df2.vehicle_id == "Truck 1"].vehicle_class) == {"small_truck"}
    assert sum(line.startswith("Skipped") for line in log) == 4
    assert set(df2[df2.neighborhood == "Midtown"].windows) == {"10:00-11:00;13:00-15:00"}
    assert validate(df2) == []
