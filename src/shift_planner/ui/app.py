"""Streamlit app: rota grid, plan status, warnings and a developer plan-week action
(FR-15, FR-17, NFR-4, NFR-6, NFR-7, §15 UX-1-UX-6, SG-4, HR-9, D-22, D-23, D-24).

Run with: uv run streamlit run src/shift_planner/ui/app.py

Logic lives in shift_planner.ui.grid; this module only wires data sources to the
solver and renders. No tool-calling agent and no write confirmation flow yet (FR-3):
the developer action calls the solver directly, for a demo and test path that does
not depend on the model (D-24).
"""

from __future__ import annotations

import html
import os
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

import streamlit as st

from shift_planner.config.loader import ConfigError, load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.sources import DataSourceError
from shift_planner.data.week_inputs import load_week_inputs
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Rota, ShiftInstance
from shift_planner.solver.solve import SolveStatus, solve_week
from shift_planner.store import (
    AbsenceStore,
    EventStore,
    InputStoreError,
    RotaStore,
    RotaStoreError,
)
from shift_planner.ui.grid import (
    GridRow,
    GridRowKind,
    RotaWarnings,
    build_venue_grid,
    build_warnings,
    plan_status_label,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO_ROOT / "config"
DATA_DIR = REPO_ROOT / "data" / "generated"

_DAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_ERROR_TYPES = (ConfigError, DataSourceError, PlanningDataError, InputStoreError, RotaStoreError)


class Proposal(NamedTuple):
    rota: Rota
    solve_status: SolveStatus
    shifts: list[ShiftInstance]


def _db_dir() -> Path:
    env_dir = os.environ.get("SHIFT_PLANNER_DB_DIR")
    return Path(env_dir) if env_dir else REPO_ROOT / "data" / "store"


def _db_path(stem: str) -> Path:
    return _db_dir() / f"{stem}.db"


def _employee_source(stem: str) -> FileEmployeeSource:
    return FileEmployeeSource(DATA_DIR / stem / "dev" / "employees.json")


def _absence_source(stem: str) -> FileAbsenceSource:
    return FileAbsenceSource(DATA_DIR / stem / "dev" / "absences.json")


def _configs() -> list[str]:
    return sorted(path.stem for path in CONFIG_DIR.glob("*.yaml"))


def _week_start_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _default_week() -> date:
    return _week_start_of(date.today()) + timedelta(days=7)


def _day_header(week_start: date, day_index: int) -> str:
    day = week_start + timedelta(days=day_index)
    return f"{_DAY_ABBR[day_index]} {day.strftime('%d.%m.')}"


def _render_line(line: str) -> str:
    """Time part on its own nowrap span; a trailing " · <role>" (grid.py's
    _line_text separator) below it in a smaller grey font."""
    time_part, separator, role_part = line.partition(" · ")
    html_line = f"<span style='white-space:nowrap'>{html.escape(time_part)}</span>"
    if separator:
        html_line += (
            f"<br><span style='font-size:0.8em;opacity:0.7'>{html.escape(role_part)}</span>"
        )
    return html_line


def _render_grid_html(rows: list[GridRow], week_start: date) -> str:
    headers = "".join(f"<th>{html.escape(_day_header(week_start, i))}</th>" for i in range(7))
    body_rows = []
    for row in rows:
        if row.kind == GridRowKind.area:
            body_rows.append(
                "<tr class='area-row'><td colspan='8' style='white-space:nowrap'>"
                f"{html.escape(row.label)}</td></tr>"
            )
            continue
        css_class = "external-row" if row.kind == GridRowKind.external else "person-row"
        cells = "".join(
            f"<td>{'<br>'.join(_render_line(line) for line in cell)}</td>" for cell in row.cells
        )
        body_rows.append(
            f"<tr class='{css_class}'><td style='white-space:nowrap'>"
            f"{html.escape(row.label)}</td>{cells}</tr>"
        )
    return (
        "<style>"
        ".rota-grid{width:100%;border-collapse:collapse;font-size:0.85em;}"
        ".rota-grid th,.rota-grid td{border:1px solid rgba(127,127,127,0.4);padding:4px 6px;"
        "text-align:left;vertical-align:top;}"
        ".rota-grid tr.area-row td{font-weight:700;background-color:rgba(127,127,127,0.18);}"
        ".rota-grid tr.external-row td{background-color:rgba(255,193,7,0.25);}"
        "</style>"
        "<table class='rota-grid'><thead><tr><th>Employee</th>"
        f"{headers}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"
    )


def _render_warnings(warnings: RotaWarnings, config: PlanningConfig) -> None:
    venues_by_id = {venue.id: venue for venue in config.venues}
    with st.container(border=True):
        st.markdown("**Warnings**")

        st.markdown("External – book")
        if warnings.external:
            for slot in warnings.external:
                venue_name = venues_by_id[slot.venue_id].name
                weekday = _DAY_ABBR[slot.on_date.weekday()]
                st.warning(
                    f"{venue_name}: {weekday} {slot.on_date.strftime('%d.%m.')}, "
                    f"{slot.time_range} {slot.role} ({slot.count}×)"
                )
        else:
            st.caption("External – book: none")

        st.markdown("Unmet wishes")
        if warnings.unmet_wishes:
            for wish in warnings.unmet_wishes:
                weekday = _DAY_ABBR[wish.on_date.weekday()]
                st.warning(
                    f"{wish.pseudonym}: wished a day off on "
                    f"{weekday} {wish.on_date.strftime('%d.%m.')}"
                )
        else:
            st.caption("Unmet wishes: none")

        st.markdown("Mini-job cap")
        if warnings.mini_job:
            for mini_job in warnings.mini_job:
                st.warning(
                    f"{mini_job.pseudonym}: {mini_job.earnings_eur:.2f} EUR of "
                    f"{mini_job.cap_eur:.2f} EUR"
                )
        else:
            st.caption("Mini-job cap: none")


def _plan_week(config: PlanningConfig, stem: str, scope_id: str, week_start: date) -> None:
    rota_store = RotaStore(_db_path(stem))
    inputs = load_week_inputs(
        scope_id,
        week_start,
        employee_source=_employee_source(stem),
        absence_sources=[_absence_source(stem), AbsenceStore(_db_path(stem))],
        event_source=EventStore(_db_path(stem)),
        rota_store=rota_store,
    )
    with st.spinner("Planning..."):
        result = solve_week(
            config,
            scope_id,
            week_start,
            employees=inputs.employees,
            absences=inputs.absences,
            events=inputs.events,
            previous_work_end=inputs.previous_work_end or None,
            time_limit_s=30,
            num_workers=8,
            random_seed=0,
        )

    key = (stem, scope_id, week_start)
    if result.rota is not None:
        version = rota_store.next_version(scope_id, week_start)
        rota = result.rota.model_copy(update={"version": version})
        shifts = build_shift_instances(config, scope_id, week_start, inputs.events)
        st.session_state["proposals"][key] = Proposal(
            rota=rota, solve_status=result.status, shifts=shifts
        )
    else:
        message = f"No plan found: {result.status.value}"
        if result.conflict_rule_ids:
            message += f" ({', '.join(result.conflict_rule_ids)})"
        st.session_state["errors"].append(message)


def _render_rota(config: PlanningConfig, stem: str, scope_id: str, week_start: date) -> None:
    rota_store = RotaStore(_db_path(stem))
    key = (stem, scope_id, week_start)
    proposal: Proposal | None = st.session_state["proposals"].get(key)

    rota: Rota | None
    if proposal is not None:
        rota = proposal.rota
        shifts = proposal.shifts
        solve_status: SolveStatus | None = proposal.solve_status
    else:
        rota = rota_store.latest(scope_id, week_start)
        shifts = rota_store.shifts(scope_id, week_start) if rota is not None else []
        solve_status = None

    if rota is None:
        st.info("No rota for this week yet. Use 'Plan week' in the developer section.")
        return

    st.markdown(f"### {plan_status_label(rota.status, rota.version, solve_status)}")

    employees = _employee_source(stem).list_employees()
    tabs = st.tabs([venue.name for venue in config.venues])
    for tab, venue in zip(tabs, config.venues, strict=True):
        with tab:
            rows = build_venue_grid(rota, shifts, employees, config, venue.id)
            if rows:
                st.markdown(_render_grid_html(rows, rota.week_start), unsafe_allow_html=True)
            else:
                st.info("No shifts in this venue.")

    _render_warnings(build_warnings(rota, shifts, employees, config), config)


def main() -> None:
    st.set_page_config(page_title="Shift Planner", layout="wide")
    st.session_state.setdefault("errors", [])
    st.session_state.setdefault("proposals", {})

    config: PlanningConfig | None = None
    scope_id: str | None = None
    week_start = _default_week()
    plan_clicked = False

    with st.sidebar:
        stem = st.selectbox("Config", _configs(), key="config")

        try:
            config = load_config(CONFIG_DIR / f"{stem}.yaml")
        except ConfigError as exc:
            st.error(str(exc))

        if config is not None:
            scope_name_to_id = {scope.name: scope.id for scope in config.planning_scopes}
            chosen_scope_name = st.selectbox("Scope", list(scope_name_to_id), key="scope")
            scope_id = scope_name_to_id[chosen_scope_name]

        chosen_week = st.date_input("Week", value=_default_week(), key="week")
        if isinstance(chosen_week, date):
            week_start = _week_start_of(chosen_week)
        week_end = week_start + timedelta(days=6)
        st.caption(
            f"Week {week_start.isocalendar().week} · "
            f"{week_start.strftime('%d.%m.')}–{week_end.strftime('%d.%m.%Y')}"
        )

        with st.expander("Developer"):
            plan_clicked = st.button("Plan week (solver only, no agent)", key="plan_week")

    if plan_clicked and config is not None and scope_id is not None:
        try:
            _plan_week(config, stem, scope_id, week_start)
        except _ERROR_TYPES as exc:
            st.session_state["errors"].append(str(exc))

    if st.session_state["errors"]:
        for message in st.session_state["errors"]:
            st.error(message)
        if st.button("Dismiss errors"):
            st.session_state["errors"] = []
            st.rerun()

    left, right = st.columns([7, 3])
    with left:
        if config is not None and scope_id is not None:
            try:
                _render_rota(config, stem, scope_id, week_start)
            except _ERROR_TYPES as exc:
                st.error(str(exc))

    with right:
        st.markdown("### Chat")
        st.caption("The assistant chat is not connected yet.")


if __name__ == "__main__":
    main()
