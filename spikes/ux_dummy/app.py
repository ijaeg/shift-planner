"""WP-03 click dummy for S-1, S-2 and S-4 (FR-15, FR-16, FR-17).

Run with:  uv run streamlit run spikes/ux_dummy/app.py

Throwaway UX-prototype spike: loads pre-computed fixtures only (see
make_fixtures.py), never solves at runtime, and never writes outside
Streamlit's own session state. Nothing here goes into src/ or tests/.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

FRIDAY, SATURDAY = 4, 5

# Fictional first-name pseudonyms for the spike's hard-coded employee ids.
PSEUDONYMS: dict[str, str] = {
    "HC1": "Mara",
    "COOK1": "Tomas",
    "COOK2": "Lena",
    "COOK3": "Pavel",
    "COOK4": "Nadia",
    "COOK5": "Dario",
    "COOK6": "Ines",
    "COOK7": "Felix",
    "COOK8": "Greta",
    "SVCLEAD1": "Noah",
    "SVC_FT1": "Petra",
    "SVC_FT2": "Jonas",
    "SVC_FT3": "Mira",
    "SVC_FT4": "Elian",
    "SVC_FT5": "Sofie",
    "SVC_FT6": "Finn",
    "SVC_PT1": "Clara",
    "SVC_PT2": "Theo",
    "SVC_PT3": "Ada",
    "SVC_MJ1": "Luca",
    "SVC_MJ2": "Rosa",
    "SVC_MJ3": "Ben",
    "SVC_MJ4": "Vera",
    "SVC_MJ5": "Sam",
    "DW1": "Omar",
    "DW2": "Inga",
    "DW3": "Kai",
}

# The product reads venue labels from the venue config (FR-14); these are
# generic venue *types*, not names, same exception as WP-02's sample data.
VENUE_LABELS: dict[str, str] = {
    "restaurant": "Restaurant",
    "bistro": "Bistro",
    "event_venue": "Event venue",
}
VENUES_IN_ORDER = ["restaurant", "bistro", "event_venue"]

AREA_LABELS: dict[str, str] = {
    "kitchen": "Kitchen",
    "service": "Service",
    "dishwashing": "Dishwashing",
}
AREA_ORDER: dict[str, int] = {"service": 0, "kitchen": 1, "dishwashing": 2}

# The product reads which roles exist in each area from config; used to
# decide whether a grid cell needs the role label alongside the time
# (areas with only one role don't).
AREA_ROLES: dict[str, list[str]] = {
    "dishwashing": ["dishwasher"],
    "kitchen": ["head_chef", "cook"],
    "service": ["service_lead", "service"],
}

ROLE_LABELS: dict[str, str] = {
    "cook": "Cook",
    "head_chef": "Head chef",
    "dishwasher": "Dishwasher",
    "service": "Service",
    "service_lead": "Service lead",
}

GROUP_LABELS: dict[str, str] = {
    "HR5": "bar coverage on peak evenings",
    "HR7": "split-shift limit",
    "HR8": "rest period between shifts",
    "HR9": "mini-job hours cap",
    "HR11": "double booking",
}

STATUS_BADGES: dict[str | None, str] = {
    "OPTIMAL": "Optimal plan",
    "FEASIBLE": "Good plan – time limit reached, a better one may exist",
    None: "No rota yet",
}

DAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DAY_DATES = ["07.12", "08.12", "09.12", "10.12", "11.12", "12.12", "13.12"]
DAY_LABELS = [f"{DAY_ABBR[i]} {DAY_DATES[i]}" for i in range(7)]

SCENARIO_CHOICES = {
    "S-1 Plan a week": "s1",
    "S-2 Absence": "s2",
    "S-4 Infeasible plan": "s4",
}


def name_of(employee_id: str) -> str:
    if employee_id == "EXTERNAL":
        return "External staff"
    return PSEUDONYMS.get(employee_id, employee_id)


def format_time(abs_min: int, day: int) -> str:
    offset = abs_min - day * 1440
    hh = (offset // 60) % 24
    mm = offset % 60
    return f"{hh:02d}:{mm:02d}"


def fmt_shift(a: dict[str, Any]) -> str:
    start = format_time(a["start_min"], a["day"])
    end = format_time(a["end_min"], a["day"])
    role = ROLE_LABELS.get(a["role"], a["role"])
    return f"{start}–{end} {role}"


def status_label(status_name: str | None) -> str:
    return STATUS_BADGES.get(status_name, status_name or "No rota yet")


# --- fixture loading (AGENTS.md rule 6 / NFR-6: errors stay visible) ------


def load_fixtures() -> dict[str, Any] | None:
    try:
        data = {}
        for name in ["s1_base", "s2_replan", "s4_conflict", "s4_external", "s4_later_start"]:
            path = FIXTURES_DIR / f"{name}.json"
            with path.open() as f:
                data[name] = json.load(f)
        st.session_state.fixture_error = None
        return data
    except (OSError, json.JSONDecodeError) as exc:
        st.session_state.fixture_error = (
            f"Could not load fixtures from {FIXTURES_DIR}: {exc}. "
            "Run `uv run python spikes/ux_dummy/make_fixtures.py` first."
        )
        return None


# --- displayed-rota state ---------------------------------------------------


def empty_displayed() -> dict[str, Any]:
    return {
        "status_name": None,
        "rota_status": None,
        "version": 0,
        "assignments": [],
        "external_slots": [],
        "employee_minutes": {},
    }


def displayed_from_payload(
    payload: dict[str, Any], rota_status: str, version: int
) -> dict[str, Any]:
    return {
        "status_name": payload["status"],
        "rota_status": rota_status,
        "version": version,
        "assignments": payload["assignments"],
        "external_slots": payload["external_slots"],
        "employee_minutes": payload["employee_minutes"],
    }


def append_user(text: str) -> None:
    st.session_state.chat.append({"role": "user", "content": text})


def append_agent(text: str) -> None:
    st.session_state.chat.append({"role": "assistant", "content": text})


def propose_with_message(payload: dict[str, Any], title: str, message: str) -> None:
    append_agent(message)
    before = st.session_state.displayed
    version = (before["version"] or 0) + 1
    after = displayed_from_payload(payload, rota_status="proposed", version=version)
    st.session_state.pending = {"title": title, "before": before, "after": after}
    st.session_state.displayed = after
    st.session_state.last_proposal = {"payload": payload, "title": title, "message": message}
    st.session_state.step = "pending"


def confirm_pending() -> None:
    st.session_state.displayed["rota_status"] = "published"
    version = st.session_state.displayed["version"]
    st.session_state.pending = None
    st.session_state.step = "published"
    append_agent(f"Published week 50 (v{version}).")


def reject_pending() -> None:
    st.session_state.displayed = st.session_state.pending["before"]
    st.session_state.pending = None
    st.session_state.step = "rejected"
    append_agent("Kept the previous state; nothing is stored.")


def redo_proposal() -> None:
    append_user("Propose it again.")
    lp = st.session_state.last_proposal
    propose_with_message(lp["payload"], lp["title"], lp["message"])


def reset_scenario(scenario: str, fixtures: dict[str, Any]) -> None:
    st.session_state.scenario = scenario
    st.session_state.chat = []
    st.session_state.pending = None
    st.session_state.last_proposal = None
    st.session_state.session_conflicts = []
    if scenario == "s1":
        st.session_state.step = "ask_times"
        st.session_state.displayed = empty_displayed()
    else:
        st.session_state.step = "ask_sick" if scenario == "s2" else "ask_fix"
        st.session_state.displayed = displayed_from_payload(
            fixtures["s1_base"], rota_status="published", version=1
        )


# --- diffing -----------------------------------------------------------------


def diff_assignments(
    before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    before_by_key = {(a["employee_id"], a["instance_id"]): a for a in before}
    after_by_key = {(a["employee_id"], a["instance_id"]): a for a in after}
    removed = [a for key, a in before_by_key.items() if key not in after_by_key]
    added = [a for key, a in after_by_key.items() if key not in before_by_key]
    return removed, added


def diff_external(
    before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    before_ids = {e["instance_id"] for e in before}
    after_ids = {e["instance_id"] for e in after}
    removed = [e for e in before if e["instance_id"] not in after_ids]
    added = [e for e in after if e["instance_id"] not in before_ids]
    return removed, added


# --- S-1 scripted texts ------------------------------------------------------


def hours_shortfall_summary(employee_minutes: dict[str, Any]) -> tuple[int, float]:
    under_count = 0
    shortfall_min = 0
    for info in employee_minutes.values():
        if info["contract_type"] in ("full_time", "part_time"):
            delta = info["minutes"] - info["weekly_target_min"]
            if delta < 0:
                under_count += 1
                shortfall_min += -delta
    return under_count, shortfall_min / 60


def get_illustrative_wish(displayed: dict[str, Any]) -> tuple[str, str, str] | None:
    saturday = [a for a in displayed["assignments"] if a["day"] == SATURDAY]
    if not saturday:
        return None
    saturday.sort(key=lambda a: a["venue"] != "event_venue")
    a = saturday[0]
    return name_of(a["employee_id"]), fmt_shift(a), VENUE_LABELS[a["venue"]]


def build_s1_summary(payload: dict[str, Any]) -> str:
    under_count, shortfall_h = hours_shortfall_summary(payload["employee_minutes"])
    ext_count = len(payload["external_slots"])
    lines = [
        f"{status_label(payload['status'])}. Proposed the rota for all venues, week 50.",
        f"External slots needed: {ext_count if ext_count else 'none'}.",
        f"{under_count} permanent staff are under their weekly target, "
        f"{shortfall_h:.1f}h in total.",
    ]
    return "\n\n".join(lines)


def s1_user_plan() -> None:
    append_user("Plan week 50. Saturday wedding at the event venue, 120 guests.")
    append_agent("What time does the Saturday event start and end?")
    st.session_state.step = "await_times"


def s1_user_times(fixtures: dict[str, Any]) -> None:
    append_user("18:00 to 02:00.")
    payload = fixtures["s1_base"]
    propose_with_message(payload, "Publish rota week 50 v1", build_s1_summary(payload))


# --- S-2 scripted texts ------------------------------------------------------


def build_s2_report(s2_payload: dict[str, Any]) -> str:
    sick_name = name_of(s2_payload["sick_employee_id"])
    removed = s2_payload["diff"]["removed"]
    shift_text = ", ".join(f"{fmt_shift(a)} ({VENUE_LABELS[a['venue']]})" for a in removed)
    lines = [f"Affected: {sick_name}'s {shift_text}.", "Candidates:"]
    for c in s2_payload["candidates"]:
        candidate_name = name_of(c["employee_id"])
        if c["feasible"]:
            if c["employee_id"] == "EXTERNAL":
                reason = "last resort, agency booking"
            else:
                reason = (
                    f"{c['contract_type']}, {c['remaining_to_target_min'] / 60:.1f}h under target"
                )
            lines.append(f"- {candidate_name} — compliant ({reason})")
        else:
            groups = ", ".join(GROUP_LABELS.get(g, g) for g in c.get("conflicting_groups", []))
            lines.append(f"- {candidate_name} — not possible ({groups})")
    lines.append("")
    lines.append("I don't contact staff — please tell me who accepted.")
    return "\n".join(lines)


def build_s2_replan_message(s2_payload: dict[str, Any]) -> str:
    sick_name = name_of(s2_payload["sick_employee_id"])
    chosen_name = name_of(s2_payload["chosen_candidate_id"])
    removed = s2_payload["diff"]["removed"]
    shift_text = ", ".join(f"{fmt_shift(a)} ({VENUE_LABELS[a['venue']]})" for a in removed)
    return (
        f"Re-planned with minimal changes: {sick_name} removed from {shift_text}; "
        f"{chosen_name} added to the same shift(s). No one else is affected."
    )


def s2_report_sick(fixtures: dict[str, Any]) -> None:
    s2_payload = fixtures["s2_replan"]
    sick_name = name_of(s2_payload["sick_employee_id"])
    append_user(f"{sick_name} is sick on Friday.")
    append_agent(build_s2_report(s2_payload))
    st.session_state.step = "await_accept"


def s2_top_accepted(fixtures: dict[str, Any]) -> None:
    s2_payload = fixtures["s2_replan"]
    chosen_name = name_of(s2_payload["chosen_candidate_id"])
    append_user(f"{chosen_name} accepted.")
    propose_with_message(
        s2_payload["replan"], "Publish rota week 50 v2", build_s2_replan_message(s2_payload)
    )


def s2_other_accepted(fixtures: dict[str, Any], employee_id: str) -> None:
    s2_payload = fixtures["s2_replan"]
    chosen_name = name_of(s2_payload["chosen_candidate_id"])
    append_user(f"{name_of(employee_id)} accepted.")
    append_agent(f"In this dummy only {chosen_name} is prepared.")


# --- S-4 scripted texts ------------------------------------------------------


def build_s4_conflict_message(payload: dict[str, Any]) -> str:
    lead_name = name_of(payload["person"])
    a, b = payload["shift_a"], payload["shift_b"]
    required_h = payload["required_rest_min"] / 60
    actual_h = payload["actual_rest_min"] / 60
    return (
        f"No compliant plan: {lead_name} would get only {actual_h:.1f}h rest between "
        f"{fmt_shift(a)} at {VENUE_LABELS[a['venue']]} ({DAY_LABELS[a['day']]}) and "
        f"{fmt_shift(b)} at {VENUE_LABELS[b['venue']]} ({DAY_LABELS[b['day']]}) — "
        f"rule HR-8 requires at least {required_h:.1f}h. No rota is proposed.\n\n"
        f"Ways out: a second qualified event lead isn't possible (only {lead_name} is "
        "qualified); book an external event lead for Saturday; or start the Sunday "
        "opening later at 13:00."
    )


def build_s4_external_message(payload: dict[str, Any]) -> str:
    ext = payload["external_slots"]
    booked = ", ".join(
        f"{ROLE_LABELS.get(e['role'], e['role'])} at {VENUE_LABELS[e['venue']]} "
        f"({DAY_LABELS[e['day']]})"
        for e in ext
    )
    return f"Booked external staff for: {booked}. {status_label(payload['status'])}."


def build_s4_later_message(payload: dict[str, Any]) -> str:
    sunday_shift = next(
        a for a in payload["assignments"] if a["instance_id"] == "fixed_sunday_opening"
    )
    start = format_time(sunday_shift["start_min"], sunday_shift["day"])
    end = format_time(sunday_shift["end_min"], sunday_shift["day"])
    return (
        f"Moved the Sunday opening to {start}–{end} for {name_of(sunday_shift['employee_id'])} "
        f"— the rest requirement is now met. {status_label(payload['status'])}."
    )


def s4_report_conflict(fixtures: dict[str, Any]) -> None:
    payload = fixtures["s4_conflict"]
    lead_name = name_of(payload["person"])
    append_user(f"Put {lead_name} on the Sunday opening shift 08:00–16:00.")
    message = build_s4_conflict_message(payload)
    append_agent(message)
    st.session_state.session_conflicts.append(message)
    st.session_state.step = "await_wayout"


def s4_external_wayout(fixtures: dict[str, Any]) -> None:
    append_user("Book external event lead for Saturday.")
    payload = fixtures["s4_external"]
    propose_with_message(payload, "Publish rota week 50 v2", build_s4_external_message(payload))


def s4_later_wayout(fixtures: dict[str, Any]) -> None:
    lead_name = name_of(fixtures["s4_conflict"]["person"])
    append_user(f"Use a later Sunday start (13:00) for {lead_name}.")
    payload = fixtures["s4_later_start"]
    if payload["status"] in ("OPTIMAL", "FEASIBLE"):
        propose_with_message(payload, "Publish rota week 50 v2", build_s4_later_message(payload))
    else:
        groups = ", ".join(GROUP_LABELS.get(g, g) for g in payload.get("conflicting_groups", []))
        append_agent(f"This way out is also infeasible: conflicting rule group(s) {groups}.")


# --- rendering ---------------------------------------------------------------


def fmt_shift_cell_html(a: dict[str, Any]) -> str:
    """Compact two-line grid-cell form: time on one line, role smaller below
    it (time is what fills the weekend columns; the role rarely needs to be
    as prominent). Areas with only one role (AREA_ROLES) show just the time,
    since the role would add no information there."""
    start = format_time(a["start_min"], a["day"])
    end = format_time(a["end_min"], a["day"])
    if len(AREA_ROLES.get(a["area"], [])) == 1:
        return f"{start}–{end}"
    role = ROLE_LABELS.get(a["role"], a["role"])
    return f"{start}–{end}<br><span style='font-size:0.82em;color:#555'>{role}</span>"


#: A group-header row ("group", area label) or a person/external row
#: ("person", row label, one HTML cell per day, is_external).
GridRow = tuple[str, str, list[str], bool]


def build_rows_for_venue(venue: str, displayed: dict[str, Any]) -> list[GridRow]:
    assignments = [a for a in displayed["assignments"] if a["venue"] == venue]
    external = [e for e in displayed["external_slots"] if e["venue"] == venue]
    emp_area = {a["employee_id"]: a["area"] for a in assignments}
    emp_ids = sorted(emp_area, key=lambda e: (AREA_ORDER.get(emp_area[e], 99), name_of(e)))

    rows: list[GridRow] = []
    current_area: str | None = None
    for emp_id in emp_ids:
        area = emp_area[emp_id]
        if area != current_area:
            rows.append(("group", AREA_LABELS.get(area, area), [], False))
            current_area = area
        cells = []
        for day in range(7):
            day_assignments = sorted(
                (a for a in assignments if a["employee_id"] == emp_id and a["day"] == day),
                key=lambda a: a["start_min"],
            )
            cells.append("<br>".join(fmt_shift_cell_html(a) for a in day_assignments))
        rows.append(("person", name_of(emp_id), cells, False))

    if external:
        cells = []
        for day in range(7):
            day_ext = [e for e in external if e["day"] == day]
            cells.append(
                "<br>".join(
                    f"{e['count']}× {ROLE_LABELS.get(e['role'], e['role'])}" for e in day_ext
                )
            )
        rows.append(("person", "External – book", cells, True))
    return rows


def render_grid_table(venue: str, displayed: dict[str, Any]) -> None:
    rows = build_rows_for_venue(venue, displayed)
    if not rows:
        st.info(f"No shifts for {VENUE_LABELS[venue]} in this plan.")
        return
    n_cols = 1 + len(DAY_LABELS)  # Employee + one per day
    header_cells = "".join(
        f"<th style='padding:3px 5px;text-align:left'>{d}</th>" for d in DAY_LABELS
    )
    html = [
        "<div style='overflow-x:auto;max-width:100%'>",
        "<table style='width:100%;border-collapse:collapse;font-size:0.8em;table-layout:fixed'>",
        "<tr><th style='padding:3px 5px;text-align:left;width:9%'>Employee</th>"
        f"{header_cells}</tr>",
    ]
    for kind, label, cells, is_external in rows:
        if kind == "group":
            html.append(
                f"<tr><td colspan='{n_cols}' style='padding:4px 5px;font-weight:700;"
                "background-color:#f0f0f0;border-top:1px solid #ccc'>"
                f"{label}</td></tr>"
            )
            continue
        bg = "background-color:#fff3cd;" if is_external else ""
        row_cells = "".join(
            f"<td style='padding:3px 5px;border-top:1px solid #ddd;{bg}'>{c or '&nbsp;'}</td>"
            for c in cells
        )
        html.append(f"<tr><td style='padding:3px 5px;{bg}'>{label}</td>{row_cells}</tr>")
    html.append("</table></div>")
    st.markdown("".join(html), unsafe_allow_html=True)


def render_pending_panel() -> None:
    pending = st.session_state.pending
    if not pending:
        return
    with st.container(border=True):
        st.markdown(f"**Pending change:** {pending['title']}")
        removed, added = diff_assignments(
            pending["before"]["assignments"], pending["after"]["assignments"]
        )
        ext_removed, ext_added = diff_external(
            pending["before"]["external_slots"], pending["after"]["external_slots"]
        )
        rows = []
        for a in removed:
            rows.append(
                ("removed", name_of(a["employee_id"]), fmt_shift(a), VENUE_LABELS[a["venue"]])
            )
        for a in added:
            rows.append(
                ("added", name_of(a["employee_id"]), fmt_shift(a), VENUE_LABELS[a["venue"]])
            )
        for e in ext_removed:
            role = ROLE_LABELS.get(e["role"], e["role"])
            rows.append(("removed", "External", f"{e['count']}× {role}", VENUE_LABELS[e["venue"]]))
        for e in ext_added:
            role = ROLE_LABELS.get(e["role"], e["role"])
            rows.append(("added", "External", f"{e['count']}× {role}", VENUE_LABELS[e["venue"]]))
        if rows:
            df = pd.DataFrame(rows, columns=["change", "employee", "shift", "venue"])
            st.dataframe(df, hide_index=True, width="stretch")
        else:
            st.caption("No change in assignments (status update only).")
        col1, col2 = st.columns(2)
        if col1.button("Confirm", key="confirm_pending"):
            confirm_pending()
            st.rerun()
        if col2.button("Reject", key="reject_pending"):
            reject_pending()
            st.rerun()


def render_hours_panel(displayed: dict[str, Any]) -> None:
    with st.expander("Hours"):
        if not displayed["employee_minutes"]:
            st.caption("No rota yet.")
            return
        rows = []
        for emp_id, info in displayed["employee_minutes"].items():
            if info["contract_type"] in ("full_time", "part_time"):
                actual_h = info["minutes"] / 60
                target_h = info["weekly_target_min"] / 60
                rows.append(
                    (
                        AREA_ORDER.get(info["area"], 99),
                        name_of(emp_id),
                        AREA_LABELS.get(info["area"], info["area"]),
                        info["contract_type"],
                        round(actual_h, 1),
                        round(target_h, 1),
                        round(actual_h - target_h, 1),
                    )
                )
        df = (
            pd.DataFrame(
                rows,
                columns=[
                    "_area_order",
                    "Employee",
                    "Area",
                    "Contract",
                    "Hours",
                    "Target h",
                    "Delta h",
                ],
            )
            .sort_values(["_area_order", "Employee"])
            .drop(columns=["_area_order"])
        )
        st.dataframe(df, hide_index=True, width="stretch")

        mj_rows = []
        for emp_id, info in displayed["employee_minutes"].items():
            if info["contract_type"] == "mini_job":
                hours = info["minutes"] / 60
                cap_h = (info["mini_job_cap_min"] or 0) / 60
                mj_rows.append(
                    (
                        name_of(emp_id),
                        round(hours, 1),
                        round(cap_h, 1),
                        "over cap" if hours > cap_h else "OK",
                    )
                )
        if mj_rows:
            st.markdown("**Mini-job hours**")
            st.dataframe(
                pd.DataFrame(mj_rows, columns=["Employee", "Hours", "Cap h", "Status"]),
                hide_index=True,
                width="stretch",
            )


def render_warnings(displayed: dict[str, Any], scenario: str) -> None:
    with st.container(border=True):
        st.markdown("**Warnings**")
        ext = displayed["external_slots"]
        if ext:
            for e in ext:
                role = ROLE_LABELS.get(e["role"], e["role"])
                st.warning(
                    f"External – book: {role} at {VENUE_LABELS[e['venue']]} "
                    f"({DAY_LABELS[e['day']]}, {e['count']}×)."
                )
        else:
            st.caption("External slots: none.")

        mj_over = [
            (emp_id, info)
            for emp_id, info in displayed["employee_minutes"].items()
            if info["contract_type"] == "mini_job"
            and info["minutes"] > (info["mini_job_cap_min"] or 0)
        ]
        if mj_over:
            for emp_id, info in mj_over:
                cap_h = info["mini_job_cap_min"] / 60
                hours = info["minutes"] / 60
                st.warning(f"Mini-job cap exceeded: {name_of(emp_id)} {hours:.1f}h / {cap_h:.1f}h.")
        else:
            st.caption("Mini-job cap: OK.")

        if scenario == "s1" and displayed["rota_status"]:
            wish = get_illustrative_wish(displayed)
            if wish:
                wish_name, shift_text, venue_label = wish
                st.warning(
                    f"Unmet wish: {wish_name} asked not to work Saturdays but is "
                    f"scheduled {shift_text} ({venue_label})."
                )

    if st.session_state.session_conflicts:
        with st.container(border=True):
            st.markdown("**Session conflict warnings** _(kept only for this session, not stored)_")
            for msg in st.session_state.session_conflicts:
                st.warning(msg)


def render_suggested_buttons(fixtures: dict[str, Any]) -> None:
    scenario = st.session_state.scenario
    step = st.session_state.step

    if scenario == "s1":
        if step == "ask_times":
            if st.button(
                "Plan week 50. Saturday wedding at the event venue, 120 guests.", key="s1_1"
            ):
                s1_user_plan()
                st.rerun()
        elif step == "await_times":
            if st.button("18:00 to 02:00.", key="s1_2"):
                s1_user_times(fixtures)
                st.rerun()
        elif step == "rejected" and st.button("Propose it again.", key="s1_3"):
            redo_proposal()
            st.rerun()

    elif scenario == "s2":
        s2_payload = fixtures["s2_replan"]
        sick_name = name_of(s2_payload["sick_employee_id"])
        if step == "ask_sick":
            if st.button(f"{sick_name} is sick on Friday.", key="s2_1"):
                s2_report_sick(fixtures)
                st.rerun()
        elif step == "await_accept":
            chosen_id = s2_payload["chosen_candidate_id"]
            chosen_name = name_of(chosen_id)
            if st.button(f"{chosen_name} accepted.", key="s2_top"):
                s2_top_accepted(fixtures)
                st.rerun()
            for c in s2_payload["candidates"]:
                if c["feasible"] and c["employee_id"] not in (chosen_id, "EXTERNAL"):
                    label = f"{name_of(c['employee_id'])} accepted."
                    if st.button(label, key=f"s2_other_{c['employee_id']}"):
                        s2_other_accepted(fixtures, c["employee_id"])
                        st.rerun()
        elif step == "rejected" and st.button("Propose it again.", key="s2_3"):
            redo_proposal()
            st.rerun()

    elif scenario == "s4":
        lead_name = name_of(fixtures["s4_conflict"]["person"])
        if step == "ask_fix":
            if st.button(f"Put {lead_name} on the Sunday opening shift 08:00–16:00.", key="s4_1"):
                s4_report_conflict(fixtures)
                st.rerun()
        elif step == "await_wayout":
            if st.button("Book external event lead for Saturday.", key="s4_ext"):
                s4_external_wayout(fixtures)
                st.rerun()
            if st.button(f"Use a later Sunday start (13:00) for {lead_name}.", key="s4_later"):
                s4_later_wayout(fixtures)
                st.rerun()
        elif step == "rejected" and st.button("Propose it again.", key="s4_3"):
            redo_proposal()
            st.rerun()


def render_chat(fixtures: dict[str, Any]) -> None:
    st.markdown("**Chat**")
    for msg in st.session_state.chat:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
    render_suggested_buttons(fixtures)
    user_text = st.chat_input("Type a message")
    if user_text:
        append_user(user_text)
        append_agent("This click dummy only follows the suggested steps.")
        st.rerun()


def main() -> None:
    st.set_page_config(page_title="Shift Planner – click dummy", layout="wide")

    fixtures = load_fixtures()
    if st.session_state.get("fixture_error"):
        st.error(st.session_state.fixture_error)
        st.stop()
    assert fixtures is not None

    if "scenario" not in st.session_state:
        reset_scenario("s1", fixtures)

    with st.sidebar:
        st.caption("Click dummy – scripted answers, no AI")
        current_label = next(
            label for label, value in SCENARIO_CHOICES.items() if value == st.session_state.scenario
        )
        chosen_label = st.radio(
            "Scenario", list(SCENARIO_CHOICES), index=list(SCENARIO_CHOICES).index(current_label)
        )
        chosen_scenario = SCENARIO_CHOICES[chosen_label]
        if chosen_scenario != st.session_state.scenario:
            reset_scenario(chosen_scenario, fixtures)
            st.rerun()
        if st.button("Reset scenario"):
            reset_scenario(st.session_state.scenario, fixtures)
            st.rerun()

    left, right = st.columns([7, 3])
    with left:
        render_pending_panel()
        displayed = st.session_state.displayed
        badge = status_label(displayed["status_name"])
        if displayed["rota_status"]:
            st.markdown(f"### {badge} — {displayed['rota_status']} v{displayed['version']}")
        else:
            st.markdown(f"### {badge}")
        tabs = st.tabs([VENUE_LABELS[v] for v in VENUES_IN_ORDER])
        for tab, venue in zip(tabs, VENUES_IN_ORDER, strict=True):
            with tab:
                render_grid_table(venue, displayed)
        render_hours_panel(displayed)
        render_warnings(displayed, st.session_state.scenario)
    with right:
        render_chat(fixtures)


if __name__ == "__main__":
    main()
