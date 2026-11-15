"""Apply what-if constraint changes (JSON from Claude, or from the manual form) in Python."""

from __future__ import annotations

from dataclasses import replace

import pandas as pd

from . import rates
from .schedule import Settings, parse_windows, format_windows, to_min

SETTING_FIELDS = {
    "premium_per_hour": float, "max_shift_hours": float, "max_wait_min": int, "earliest_departure": str,
    "latest_return": str, "spare_vans_per_day": int, "allow_swap": bool, "allow_shift": bool,
    "allow_merge": bool, "phase": str, "hourly_wage": float, "van_cost_per_day": float,
}


def _clip(windows_text: str, earliest: int | None = None, latest: int | None = None) -> str:
    out = []
    for a, b in parse_windows(windows_text):
        if earliest is not None:
            a = max(a, earliest)
        if latest is not None:
            b = min(b, latest)
        if a < b:
            out.append((a, b))
    return format_windows(out) if out else "00:00-00:00"


def _bool(v) -> bool:
    return v if isinstance(v, bool) else str(v).strip().lower() in ("true", "1", "yes")


def apply_changes(df: pd.DataFrame, s: Settings, changes: list[dict]) -> tuple[pd.DataFrame, Settings, list[str]]:
    """Apply each change in turn. A change that can't be applied (unknown name, bad time such as
    "10am", unknown phase) is skipped and logged instead of crashing the app."""
    df, log = df.copy(), []
    for ch in changes or []:
        if not isinstance(ch, dict):
            log.append(f"Skipped: couldn't read {ch!r}.")
            continue
        try:
            df, s = _apply_one(df, s, ch, log)
        except Exception as e:
            log.append(f"Skipped: couldn't apply {ch} ({e}).")
    return df, s, log


def _apply_one(df: pd.DataFrame, s: Settings, ch: dict, log: list[str]) -> tuple[pd.DataFrame, Settings]:
    target, name, fld, val = ch.get("target"), str(ch.get("name", "")), ch.get("field"), ch.get("new_value")
    if target in ("customer", "neighborhood"):
        col = "customer" if target == "customer" else "neighborhood"
        mask = df[col].str.lower() == name.lower()
        if not mask.any():
            log.append(f"Skipped: no {target} named '{name}'.")
            return df, s
        if fld == "earliest":
            t = to_min(val)
            df.loc[mask, "windows"] = df.loc[mask, "windows"].map(lambda w: _clip(w, earliest=t))
        elif fld == "latest":
            t = to_min(val)
            df.loc[mask, "windows"] = df.loc[mask, "windows"].map(lambda w: _clip(w, latest=t))
        elif fld == "windows":
            df.loc[mask, "windows"] = format_windows(parse_windows(val))
        else:
            log.append(f"Skipped: unknown field '{fld}' for {target}.")
            return df, s
        log.append(f"{name}: windows now {df.loc[mask, 'windows'].iloc[0]}")
    elif target == "vehicle":
        mask = df["vehicle_id"].str.lower() == name.lower()
        if not mask.any() or fld not in ("vehicle_class", "light_load"):
            log.append(f"Skipped: vehicle change {ch}.")
            return df, s
        if fld == "vehicle_class" and str(val) not in rates.VEHICLE_CLASSES:
            raise ValueError(f"vehicle class must be one of {rates.VEHICLE_CLASSES}")
        df.loc[mask, fld] = _bool(val) if fld == "light_load" else str(val)
        log.append(f"{name}: {fld} = {val}")
    elif target == "setting" and name in SETTING_FIELDS:
        cast = SETTING_FIELDS[name]
        v = _bool(val) if cast is bool else cast(val)
        if name == "phase" and v not in rates.PHASES:
            raise ValueError(f"phase must be one of {list(rates.PHASES)}")
        if name in ("earliest_departure", "latest_return"):
            to_min(v)
        s = replace(s, **{name: v})
        log.append(f"Setting {name} = {val}")
    else:
        log.append(f"Skipped: couldn't apply {ch}.")
    return df, s
