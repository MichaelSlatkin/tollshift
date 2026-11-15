"""TollShift: congestion-toll planner for NYC delivery fleets (Streamlit app).

Claude handles the words (parsing, explaining, what-ifs). Python computes every dollar.
Run locally:  streamlit run app.py
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from tollshift import llm, rates, traffic
from tollshift.cost import cost_summary, weekly_totals
from tollshift.optimizer import fleet_summary, optimize_fleet, plan_table, plan_to_json, revised_schedule
from tollshift.schedule import Settings, load_csv, normalize, to_hhmm, to_trips, validate
from tollshift.whatif import apply_changes

SAMPLE = Path(__file__).parent / "data" / "sample_fleet.csv"
EXAMPLE_TEXT = (
    "Tuesday: Truck 4 is a box truck. It leaves the depot at 6:30, does three Tribeca restaurants around 7 "
    "via the Queensboro, comes back to the depot, then goes out again at 1 through the Queens-Midtown Tunnel "
    "for two Midtown stops. Tribeca accepts deliveries from 5 AM to 11 AM. Midtown accepts 7 to 11 AM or 1 to 3 PM."
)

st.set_page_config(page_title="TollShift", page_icon="🚚", layout="wide")
ss = st.session_state
ss.setdefault("base", load_csv(SAMPLE))   # the loaded schedule (sample, upload or parsed text)
ss.setdefault("df", ss.base)               # the working schedule: base plus the user's table edits
ss.setdefault("ver", 0)                    # bumped on every load so the table editor starts clean
ss.setdefault("source", "Sample fleet (Queens Provisions, fictional)")
ss.setdefault("questions", [])
ss.setdefault("whatif", None)


def set_schedule(df: pd.DataFrame, source: str, questions: list[str] | None = None) -> None:
    """Replace the schedule and discard any table edits made to the previous one."""
    ss.base = ss.df = df
    ss.source, ss.questions = source, questions or []
    ss.ver += 1
    ss.whatif = None
    ss.memo = ss.whatif_note = None


def secret(name: str):
    try:
        return st.secrets.get(name)
    except Exception:
        return None


@st.cache_data(ttl=24 * 3600, show_spinner="Loading MTA traffic data...")
def load_traffic(refresh: bool = False):
    # cached so the MTA API isn't queried again on every click when the CSV isn't there yet
    return traffic.load(token=secret("SOCRATA_APP_TOKEN"), refresh=refresh)


def money(x: float) -> str:
    return f"-${abs(x):,.2f}" if x < 0 else f"${x:,.2f}"


# ---------------------------------------------------------------- sidebar: constraints
with st.sidebar:
    st.header("Your constraints")
    phase = st.selectbox("Optimize for rates", list(rates.PHASES), format_func=rates.PHASE_LABELS.get)
    premium = st.number_input("Overnight pay premium ($/hour)", 0.0, 50.0, 4.0, 0.5)
    c1, c2 = st.columns(2)
    early_cut = c1.text_input("Premium before", "06:00")
    late_cut = c2.text_input("Premium after", "20:00")
    max_shift = st.slider("Max driver day (hours, depot to depot)", 6.0, 14.0, 12.0, 0.5)
    max_wait = st.slider("Max wait inside the zone (min)", 0, 180, 60, 15)
    c3, c4 = st.columns(2)
    earliest_dep = c3.text_input("Earliest depot departure", "03:00")
    latest_ret = c4.text_input("Latest return", "23:30")
    with st.expander("Travel times (minutes)"):
        d2z = st.number_input("Depot → zone entry", 0, 120, 30)
        e2s = st.number_input("Zone entry → first stop", 0, 60, 15)
        xh = st.number_input("Between neighborhoods", 0, 90, 30)
        z2d = st.number_input("Last stop → depot", 0, 120, 30)
        wage = st.number_input("Base hourly wage (0 = ignore day-length changes)", 0.0, 80.0, 0.0, 1.0)
    st.subheader("Levers")
    allow_shift = st.checkbox("Shift entries to overnight", True)
    allow_merge = st.checkbox("Merge same-day entries", True)
    vans_ok = st.checkbox("Swap light loads to vans", False,
                          help="Only unmodified small vans pay the once-a-day car rate. Vans with a raised "
                               "roof or modified body are tolled as small trucks.")
    spare_vans, van_cost = 0, 0.0
    if vans_ok:
        confirm = st.checkbox("I confirm our spare vans are unmodified (no raised roof / modified body)")
        spare_vans = st.number_input("Spare vans available per day", 0, 20, 1)
        van_cost = st.number_input("Extra cost per van-day ($)", 0.0, 500.0, 0.0, 5.0)
        vans_ok = confirm
    st.divider()
    claude_status = st.empty()   # filled in at the end of the run so it reflects calls made during it


def show_claude_status() -> None:
    if not llm.has_key():
        claude_status.caption("⚪ No Claude API key: CSV upload, optimizer and template memo still work. "
                              "Add ANTHROPIC_API_KEY to secrets for plain-English input and what-ifs.")
    elif llm.available():
        claude_status.caption(f"🟢 Claude API connected · ${llm.spent():.2f} of ${llm.budget():.2f} budget used  \n"
                              f"Model: `{llm.DEFAULT_MODEL}`")
    else:
        claude_status.caption(f"🟠 Claude budget used up (${llm.budget():.2f}). Everything still works with "
                              "the manual what-if form and template memos.")


settings = Settings(
    premium_per_hour=premium, early_cutoff=early_cut, late_cutoff=late_cut, hourly_wage=wage,
    max_shift_hours=max_shift, earliest_departure=earliest_dep, latest_return=latest_ret,
    max_wait_min=max_wait, depot_to_zone_min=d2z, entry_to_first_stop_min=e2s, cross_neighborhood_min=xh,
    zone_to_depot_min=z2d, phase=phase, allow_shift=allow_shift, allow_merge=allow_merge,
    allow_swap=vans_ok, spare_vans_per_day=spare_vans, van_cost_per_day=van_cost,
)

st.title("🚚 TollShift")
st.caption("Find the cheapest way to run your Manhattan deliveries under the congestion toll. "
           "Claude reads and explains; every dollar figure is computed by Python from the MTA rate table.")

tabs = st.tabs(["1 · Schedule", "2 · What tolls cost", "3 · Cheaper plan", "4 · What if?", "5 · Memo & messages",
                "6 · Traffic", "Rates"])

# ---------------------------------------------------------------- 1. schedule
with tabs[0]:
    src = st.radio("Share the week's schedule", ["Use the sample fleet", "Upload a CSV", "Type it in plain English"],
                   horizontal=True)
    if src == "Use the sample fleet":
        if st.button("Load sample fleet (6 box trucks, 60 entries, fictional)"):
            set_schedule(load_csv(SAMPLE), "Sample fleet (Queens Provisions, fictional)")
    elif src == "Upload a CSV":
        up = st.file_uploader("Schedule CSV (one row per stop)", type="csv")
        st.download_button("Download a blank template", ",".join(load_csv(SAMPLE).columns) + "\n",
                           "tollshift_template.csv")
        if up is not None and st.button("Use this file"):
            try:
                set_schedule(load_csv(up), up.name)
            except Exception as e:
                st.error(f"Couldn't read that CSV: {e}")
    else:
        text = st.text_area("Describe the schedule", EXAMPLE_TEXT, height=120)
        if st.button("Read it with Claude", disabled=not llm.available()):
            with st.spinner("Claude is reading the schedule..."):
                try:
                    df, qs = llm.parse_schedule(text)
                    set_schedule(normalize(df), "Typed schedule", qs)
                except Exception as e:
                    st.error(f"Couldn't parse that: {e}")
        if not llm.available():
            st.info("Plain-English input needs a Claude API key with budget left (see sidebar). "
                    "Use the sample fleet or upload a CSV instead.")

    header = st.empty()   # filled in after the editor so the counts include the user's edits
    for q in ss.questions:
        st.warning(f"Claude needs to check: {q}")
    # The editor always starts from the loaded schedule (ss.base) and keeps the user's edits in its own
    # state. Feeding its output back in as input made stale edits stick, even after reloading the sample.
    edited = st.data_editor(
        ss.base, num_rows="dynamic", width="stretch", height=320,
        column_config={
            "vehicle_class": st.column_config.SelectboxColumn(options=rates.VEHICLE_CLASSES),
            "day": st.column_config.SelectboxColumn(options=rates.DAYS),
            "crossing": st.column_config.SelectboxColumn(options=rates.CROSSINGS),
            "windows": st.column_config.TextColumn(help="e.g. 07:00-11:00;13:00-15:00"),
        }, key=f"editor-{ss.ver}")
    ss.df = normalize(edited)
    header.markdown(f"**Current schedule:** {ss.source} · {ss.df['trip_id'].nunique()} trips · "
                    f"{len(ss.df)} stops · {ss.df['vehicle_id'].nunique()} vehicles")

problems = validate(ss.df)
if problems:
    with tabs[0]:
        st.error("Fix these before TollShift can price the schedule:\n\n- " + "\n- ".join(problems[:15]))
    for t in tabs[1:6]:
        with t:
            st.info("Fix the schedule on tab 1 first.")
    show_claude_status()
    st.stop()

trips = to_trips(ss.df)
priced = cost_summary(trips)
result = optimize_fleet(trips, settings)
summary = fleet_summary(result)

# ---------------------------------------------------------------- 2. cost
with tabs[1]:
    tot = weekly_totals(priced)
    cols = st.columns(3)
    for col, (_, r) in zip(cols, tot.iterrows()):
        col.metric(r["Phase"], money(r["Weekly toll"]) + " / week", f"{money(r['Annual toll (x52)'])} a year",
                   delta_color="off")
    by_vehicle = pd.concat([df.assign(Phase=rates.PHASE_LABELS[ph]) for ph, df in priced.items()])
    chart = by_vehicle.groupby(["vehicle_id", "Phase"], as_index=False)["billed"].sum()
    st.altair_chart(alt.Chart(chart).mark_bar().encode(
        x=alt.X("vehicle_id:N", title=None), xOffset="Phase:N",
        y=alt.Y("billed:Q", title="Weekly toll ($)"), color=alt.Color("Phase:N", sort=list(rates.PHASE_LABELS.values())),
        tooltip=["vehicle_id", "Phase", alt.Tooltip("billed:Q", format="$.2f")]), width="stretch")
    cur = priced[phase]
    st.subheader(f"Every entry, {rates.PHASE_LABELS[phase]}")
    st.dataframe(cur[["vehicle_id", "day", "trip_id", "entry_time", "crossing", "period", "toll", "credit", "billed"]]
                 .rename(columns={"billed": "charged"})
                 .style.format({c: "${:.2f}" for c in ["toll", "credit", "charged"]}),
                 width="stretch", hide_index=True)
    st.subheader("By vehicle and day")
    pivot = cur.pivot_table(index="vehicle_id", columns="day", values="billed", aggfunc="sum", fill_value=0)
    pivot = pivot[[d for d in rates.DAYS if d in pivot.columns]]
    pivot["Week"] = pivot.sum(axis=1)
    st.dataframe(pivot.style.format("${:.2f}"), width="stretch")

# ---------------------------------------------------------------- 3. plan
with tabs[2]:
    cur_wk, new_wk = summary["Current toll"].sum(), summary["New toll"].sum()
    labor_wk, net_wk = summary["Extra labor"].sum(), summary["Net saving"].sum()
    m = st.columns(4)
    m[0].metric("Toll now", money(cur_wk) + " / wk")
    m[1].metric("Toll with plan", money(new_wk) + " / wk", money(new_wk - cur_wk), delta_color="inverse")
    m[2].metric("Extra driver pay", money(labor_wk) + " / wk")
    m[3].metric("Net saving", money(net_wk) + " / wk", f"{money(net_wk * 52)} a year")
    st.caption(f"Optimized for {rates.PHASE_LABELS[phase]}. Only changes with a positive net saving are recommended; "
               "the dispatcher has the final say.")
    st.dataframe(summary.style.format({c: "${:.2f}" for c in ["Current toll", "New toll", "Extra labor", "Net saving"]}),
                 width="stretch", hide_index=True, height=min(300, 38 * (len(summary) + 1)))

    st.subheader("Compare options for one truck-day")
    keys = sorted(result.options, key=lambda k: (-result.best[k].net_saving, k))
    default = ("Truck 4", "Tue") if ("Truck 4", "Tue") in result.options else keys[0]
    pick = st.selectbox("Vehicle and day", keys, index=keys.index(default), format_func=lambda k: f"{k[0]}, {k[1]}")
    ss.pick = pick
    st.dataframe(plan_table(result.options[pick]).style.format(
        {c: "${:.2f}" for c in ["Toll per day", "Extra labor per day", "Net saving per day"]}),
        width="stretch", hide_index=True)
    best = result.best[pick]
    for r in best.routes:
        st.markdown(f"- **{'+'.join(r.trip_ids)}**: leave depot {to_hhmm(r.depart)}, enter {r.crossing} at "
                    f"{to_hhmm(r.entry)}, " + ", ".join(f"{s.customer} {to_hhmm(a)}" for s, (a, _) in
                                                        zip(r.stops, r.stop_times))
                    + f", back {to_hhmm(r.back)}" + (" · *van*" if r.swapped else ""))
    st.download_button("⬇ Download the revised schedule (CSV)", revised_schedule(result).to_csv(index=False),
                       "tollshift_revised_schedule.csv", "text/csv")

# ---------------------------------------------------------------- 4. what if
with tabs[3]:
    st.write("Change a rule and TollShift re-plans. Claude turns your question into a constraint; Python re-runs "
             "the optimizer, so every number stays exact.")
    q = st.text_input("Ask a what-if", "What if the Midtown customers can't receive before 10 AM?")
    changes = None
    if st.button("Re-plan", disabled=not llm.available()):
        with st.spinner("Translating your question..."):
            try:
                ss.whatif_note = None
                ss.whatif = llm.translate_whatif(q, ss.df["neighborhood"].tolist(), ss.df["customer"].tolist())
            except Exception as e:
                st.error(f"Claude couldn't translate that: {e}")
    with st.expander("Or set the constraint by hand (no Claude needed)", expanded=not llm.available()):
        f1, f2, f3 = st.columns(3)
        hood = f1.selectbox("Neighborhood", sorted(ss.df["neighborhood"].unique()))
        fld = f2.selectbox("Rule", ["earliest", "latest"], format_func={"earliest": "can't receive before",
                                                                         "latest": "can't receive after"}.get)
        val = f3.text_input("Time (HH:MM)", "10:00")
        if st.button("Apply rule"):
            ss.whatif_note = None
            ss.whatif = {"changes": [{"target": "neighborhood", "name": hood, "field": fld, "new_value": val}],
                         "clarification": None}
    if ss.whatif:
        st.code(json.dumps(ss.whatif, indent=1), language="json")
        if ss.whatif.get("clarification"):
            st.warning(ss.whatif["clarification"])
        df2, s2, log = apply_changes(ss.df, settings, ss.whatif.get("changes", []))
        for line in log:
            st.write("• " + line)
        if not validate(df2):
            res2 = optimize_fleet(to_trips(df2), s2)
            sum2 = fleet_summary(res2)
            a, b = st.columns(2)
            a.metric("Net saving before", money(net_wk) + " / wk")
            b.metric("Net saving after the change", money(sum2["Net saving"].sum()) + " / wk",
                     money(sum2["Net saving"].sum() - net_wk))
            changed = summary.merge(sum2, on=["Vehicle", "Day"], suffixes=("", " (what-if)"))
            changed = changed[changed["Changes"] != changed["Changes (what-if)"]]
            st.write(f"{len(changed)} truck-days get a different plan:")
            st.dataframe(changed[["Vehicle", "Day", "Net saving", "Net saving (what-if)", "Changes", "Changes (what-if)"]]
                         .style.format({c: "${:.2f}" for c in ["Net saving", "Net saving (what-if)"]}),
                         width="stretch", hide_index=True)
            if pick in res2.options:
                st.markdown(f"**{pick[0]}, {pick[1]} under the new rule**")
                st.dataframe(plan_table(res2.options[pick]).style.format(
                    {c: "${:.2f}" for c in ["Toll per day", "Extra labor per day", "Net saving per day"]}),
                    width="stretch", hide_index=True)
                wi = {"question": q, "rule_changes_applied": log, "vehicle_id": pick[0], "day": pick[1],
                      "before": plan_to_json(result.options[pick], result.best[pick], result.current[pick])["recommended"],
                      "after": plan_to_json(res2.options[pick], res2.best[pick], res2.current[pick])["recommended"],
                      "net_saving_change_per_day": round(res2.best[pick].net_saving - result.best[pick].net_saving, 2),
                      "fleet_weekly_net_saving_before": round(float(net_wk), 2),
                      "fleet_weekly_net_saving_after": round(float(sum2["Net saving"].sum()), 2)}
                if st.button("Explain this result"):
                    ss.whatif_note = llm.explain_whatif_fallback(wi)
                    if llm.available():
                        with st.spinner("Claude is explaining..."):
                            try:
                                ss.whatif_note = llm.explain_whatif(wi)
                            except Exception as e:
                                st.error(f"Claude call failed, using the template instead: {e}")
                if ss.get("whatif_note"):
                    st.info(ss.whatif_note)
        else:
            st.error("That change leaves the schedule unusable, so nothing was re-planned.")

# ---------------------------------------------------------------- 5. memo
with tabs[4]:
    scope = st.radio("Write about", [f"{pick[0]}, {pick[1]} (picked on tab 3)", "The whole fleet"], horizontal=True)
    if scope.startswith("The whole"):
        data = {"scope": "whole fleet, one week", "rates": rates.PHASE_LABELS[phase],
                "weekly_toll_now": round(cur_wk, 2), "weekly_toll_with_plan": round(new_wk, 2),
                "weekly_extra_labor": round(labor_wk, 2), "weekly_net_saving": round(net_wk, 2),
                "annual_net_saving": round(net_wk * 52, 2),
                "changes": summary[summary["Net saving"] > 0][["Vehicle", "Day", "Changes", "Net saving"]]
                .to_dict("records")}
    else:
        data = plan_to_json(result.options[pick], result.best[pick], result.current[pick])
    with st.expander("Data Claude receives (the only numbers it may use)"):
        st.json(data)
    if st.button("Write memo and customer message"):
        ss.memo = llm.explain_fallback(data)       # template; replaced by Claude's version when the call works
        if llm.available():
            with st.spinner("Claude is writing..."):
                try:
                    ss.memo = llm.explain(data)
                except Exception as e:
                    st.error(f"Claude call failed, using the template instead: {e}")
    if ss.get("memo"):
        st.markdown(ss.memo)
        st.download_button("⬇ Download memo", ss.memo, "tollshift_memo.md")

# ---------------------------------------------------------------- 6. traffic
with tabs[5]:
    tdata, status = load_traffic()
    st.caption(status + " · MTA Congestion Relief Zone Vehicle Entries (data.ny.gov t6yz-b64h), trucks only. "
               "Used for context only: the MTA says it can't be used to estimate toll revenue.")
    if st.button("Refresh from data.ny.gov"):
        load_traffic.clear()
        tdata, status = load_traffic(refresh=True)
        st.caption(status)
    if tdata is not None and not tdata.empty:
        best = result.best[pick]
        cross = st.selectbox("Crossing", sorted(tdata["crossing"].unique()),
                             index=sorted(tdata["crossing"].unique()).index(best.routes[0].crossing)
                             if best.routes[0].crossing in set(tdata["crossing"]) else 0)
        dtype = "Weekend" if pick[1] in ("Sat", "Sun") else "Weekday"
        sub = tdata[(tdata["crossing"] == cross) & (tdata["day_type"] == dtype)]
        marks = []
        for t in [t for t in trips if (t.vehicle_id, t.day) == pick and t.crossing == cross]:
            marks.append({"hour": t.entry / 60, "label": f"current {to_hhmm(t.entry)}"})
        for r in result.best[pick].routes:
            if r.timing != "as_is" and r.crossing == cross:
                marks.append({"hour": r.entry / 60, "label": f"proposed {to_hhmm(r.entry)}"})
        for i, m in enumerate(marks):   # stagger labels so nearby times don't overlap
            m["y"] = 10 + 16 * i
        base = alt.Chart(sub).mark_area(opacity=0.5).encode(
            x=alt.X("hour:Q", title="Hour of day", scale=alt.Scale(domain=[0, 24])),
            y=alt.Y("avg_truck_entries:Q", title=f"Avg truck entries per hour ({dtype.lower()})"))
        layers = [base]
        if marks:
            mk = pd.DataFrame(marks)
            layers += [alt.Chart(mk).mark_rule(strokeDash=[4, 3]).encode(x="hour:Q"),
                       alt.Chart(mk).mark_text(align="left", dx=4).encode(
                           x="hour:Q", y=alt.Y("y:Q", scale=None, axis=None), text="label:N")]
        st.altair_chart(alt.layer(*layers), width="stretch")
    else:
        st.info("Traffic data isn't loaded yet. Click Refresh (works once the app is deployed with internet access), "
                "or run `python scripts/fetch_traffic.py` locally.")

# ---------------------------------------------------------------- rates
with tabs[6]:
    st.dataframe(pd.DataFrame(rates.rate_table()), width="stretch", hide_index=True)
    st.caption("E-ZPass rates. Peak: weekdays 5 AM-9 PM, weekends 9 AM-9 PM; overnight is 75% off. Trucks pay every "
               "entry; unmodified small vans pay once a day. Crossing credits apply at peak only: full credit at "
               "Lincoln/Holland, half at Queens-Midtown/Hugh L. Carey. Source: MTA toll schedule.")

show_claude_status()
