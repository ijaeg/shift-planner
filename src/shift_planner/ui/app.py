"""Streamlit app: rota grid, plan status, pending-change confirmation, warnings, a
chat panel with input confirmations, a PDF download of a published rota and a
developer plan/replan action and the stored manager rules of the planning scope
(FR-3, FR-4, FR-10, FR-15-FR-18, FR-22, NFR-4, NFR-6, NFR-7, §15 UX-1-UX-10, SG-4,
HR-9, D-22-D-29, D-36, D-37, D-43).

Run with: uv run streamlit run src/shift_planner/ui/app.py

Logic lives in shift_planner.ui.grid, shift_planner.ui.chat and shift_planner.agent;
this module only wires data sources to the proposal function and renders. The
developer actions and the agent's solve_week tool share one proposal function
(shift_planner.agent.propose_week), so the developer actions keep a demo and test
path that does not depend on the model (D-24). A proposed rota is held as a pending
change in the session until the manager confirms (publishes, after re-reading the
week's inputs) or rejects it (FR-3, D-25). The chat runs the agent inside the app
with one conversation (checkpointer thread) per config and planning scope (D-27);
when the assistant proposes a rota for another week, the week selector switches to
that week. When add_event or add_absence pauses the run, the chat shows the change
with Confirm/Reject and blocks new messages until the manager decides (D-28); the
same holds for save_manager_rule and delete_manager_rule. The sidebar lists the
stored manager rules of the planning scope read-only; rules are saved and deleted
only through the chat (D-36). The agent's check and explain tools read the open
proposal of a week: one created in the running turn, otherwise one from a snapshot
of the session taken before the turn (D-37). A swap that check_swap allows is a
pending change of kind swap, shown and confirmed like a re-plan (D-43).
"""

from __future__ import annotations

import html
import os
from datetime import date, timedelta
from pathlib import Path

import streamlit as st

from shift_planner.agent import (
    AgentConfigError,
    AgentContext,
    AgentSettings,
    PendingChange,
    build_agent,
    build_model,
    load_agent_settings,
    propose_week,
    scripted_model_path,
)
from shift_planner.agent.confirmation import InputChangeKind
from shift_planner.agent.guard import (
    GUARD_MODEL_LABEL,
    InputClassifier,
    MarkerClassifier,
    build_input_classifier,
)
from shift_planner.agent.pending import PendingChangeKind, pending_lookup
from shift_planner.agent.rule_tools import manager_rule_views
from shift_planner.agent.screening import MarkerChecker, build_input_checker
from shift_planner.config.loader import ConfigError, load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.sources import DataSourceError
from shift_planner.data.week_inputs import WeekInputs, load_week_inputs
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Rota
from shift_planner.domain.staff import Employee
from shift_planner.memory import ManagerRuleStore
from shift_planner.observability import configure_logging
from shift_planner.solver.solve import SolveStatus
from shift_planner.store import (
    AbsenceStore,
    EventStore,
    InputStoreError,
    RotaRejectedError,
    RotaStore,
    RotaStoreError,
)
from shift_planner.ui.chat import (
    ChatItemKind,
    OpenConfirmation,
    build_chat_items,
    open_confirmations,
    resume_chat_turn,
    run_chat_turn,
)
from shift_planner.ui.grid import (
    GridRow,
    GridRowKind,
    RotaWarnings,
    build_change_rows,
    build_venue_grid,
    build_warnings,
    plan_status_label,
    summarize_rota,
)
from shift_planner.ui.help_texts import (
    CHAT_CAPTION,
    CONFIG_HELP,
    CONFIRM_INPUT_HELP,
    CONFIRM_PENDING_HELP,
    DEVELOPER_CAPTION,
    DOWNLOAD_PDF_HELP,
    EVENT_TIMES_CAPTION,
    GRID_CAPTION,
    HOW_TO_USE,
    HOW_TO_USE_TITLE,
    MANAGER_RULES_CAPTION,
    NEW_CHAT_HELP,
    PLAN_STATUS_CAPTION,
    PLAN_WEEK_HELP,
    REJECT_INPUT_HELP,
    REJECT_PENDING_HELP,
    REPLAN_WEEK_HELP,
    SCOPE_HELP,
    WARNINGS_CAPTION,
    WEEK_HELP,
    config_label,
    no_rota_message,
    pending_notice,
)
from shift_planner.ui.pdf import RotaExportError, build_rota_pdf, rota_pdf_filename

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO_ROOT / "config"
DATA_DIR = REPO_ROOT / "data" / "generated"

_DAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_ERROR_TYPES = (
    AgentConfigError,
    ConfigError,
    DataSourceError,
    PlanningDataError,
    InputStoreError,
    RotaStoreError,
)

PendingKey = tuple[str, str, date]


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
        st.caption(WARNINGS_CAPTION)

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


def _no_plan_message(status: SolveStatus, conflict_rule_ids: list[str]) -> str:
    message = f"No plan found: {status.value}"
    if conflict_rule_ids:
        message += f" ({', '.join(conflict_rule_ids)})"
    return message


def _load_inputs(stem: str, scope_id: str, week_start: date, rota_store: RotaStore) -> WeekInputs:
    return load_week_inputs(
        scope_id,
        week_start,
        employee_source=_employee_source(stem),
        absence_sources=[_absence_source(stem), AbsenceStore(_db_path(stem))],
        event_source=EventStore(_db_path(stem)),
        rota_store=rota_store,
        rule_store=ManagerRuleStore(_db_path(stem)),
    )


def _propose_week(
    config: PlanningConfig,
    stem: str,
    scope_id: str,
    week_start: date,
    settings: AgentSettings,
) -> None:
    rota_store = RotaStore(_db_path(stem))
    inputs = _load_inputs(stem, scope_id, week_start, rota_store)
    with st.spinner("Planning..."):
        result = propose_week(
            config,
            scope_id,
            week_start,
            inputs=inputs,
            rota_store=rota_store,
            time_limit_s=settings.solver_time_limit_s,
            num_workers=settings.solver_num_workers,
            random_seed=settings.solver_random_seed,
        )

    if result.pending is None:
        st.session_state["errors"].append(
            _no_plan_message(result.solve_result.status, result.solve_result.conflict_rule_ids)
        )
        return

    key: PendingKey = (stem, scope_id, week_start)
    st.session_state["pending"][key] = result.pending


def _render_pending_panel(
    config: PlanningConfig,
    stem: str,
    scope_id: str,
    week_start: date,
    rota_store: RotaStore,
    pending: PendingChange,
    employees: list[Employee],
    key: PendingKey,
) -> None:
    with st.container(border=True):
        st.markdown("**Pending change**")

        if pending.base_version is None:
            summary = summarize_rota(pending.rota)
            st.markdown(
                f"New rota v{pending.rota.version}: {summary.slots} slots: "
                f"{summary.internal} internal, {summary.external} external"
            )
        elif pending.changes:
            what = "Swap" if pending.kind == PendingChangeKind.swap else "Changes"
            st.caption(f"{what} compared to published v{pending.base_version}")
            previous_shifts = rota_store.shifts(scope_id, week_start, version=pending.base_version)
            rows = build_change_rows(
                pending.changes, pending.shifts, previous_shifts, employees, config
            )
            st.dataframe(
                [row.model_dump() for row in rows],
                hide_index=True,
                column_config={
                    "day": st.column_config.Column("Day"),
                    "venue": st.column_config.Column("Venue"),
                    "time_range": st.column_config.Column("Time"),
                    "role": st.column_config.Column("Role"),
                    "before": st.column_config.Column("Before"),
                    "after": st.column_config.Column("After"),
                },
            )
        else:
            st.info(f"No changes compared to published v{pending.base_version}")

        confirm_disabled = pending.base_version is not None and not pending.changes
        confirm_col, reject_col, _spacer_col = st.columns([1, 1, 6])
        with confirm_col:
            confirm_clicked = st.button(
                "Confirm",
                key="confirm_pending",
                disabled=confirm_disabled,
                help=CONFIRM_PENDING_HELP,
            )
        with reject_col:
            reject_clicked = st.button("Reject", key="reject_pending", help=REJECT_PENDING_HELP)

    if confirm_clicked:
        try:
            inputs = _load_inputs(stem, scope_id, week_start, rota_store)
            rota_store.publish(
                pending.rota,
                config=config,
                employees=inputs.employees,
                absences=inputs.absences,
                events=inputs.events,
                manager_rules=inputs.manager_rules,
            )
        except _ERROR_TYPES as exc:
            st.session_state["errors"].append(str(exc))
            if isinstance(exc, RotaRejectedError):
                for violation in exc.violations:
                    st.session_state["errors"].append(f"{violation.rule_id}: {violation.message}")
            st.rerun()
        else:
            del st.session_state["pending"][key]
            st.rerun()

    if reject_clicked:
        del st.session_state["pending"][key]
        st.rerun()


def _render_rota(config: PlanningConfig, stem: str, scope_id: str, week_start: date) -> None:
    rota_store = RotaStore(_db_path(stem))
    key: PendingKey = (stem, scope_id, week_start)
    pending: PendingChange | None = st.session_state["pending"].get(key)
    employees = _employee_source(stem).list_employees()

    rota: Rota | None
    if pending is not None:
        _render_pending_panel(
            config, stem, scope_id, week_start, rota_store, pending, employees, key
        )
        rota = pending.rota
        shifts = pending.shifts
        solve_status: SolveStatus | None = pending.solve_status
    else:
        rota = rota_store.latest(scope_id, week_start)
        shifts = rota_store.shifts(scope_id, week_start) if rota is not None else []
        solve_status = None

    if rota is None:
        st.info(no_rota_message(week_start.isocalendar().week))
        return

    swap = pending is not None and pending.kind == PendingChangeKind.swap
    st.markdown(f"### {plan_status_label(rota.status, rota.version, solve_status, swap=swap)}")
    st.caption(PLAN_STATUS_CAPTION)

    if pending is None:
        try:
            pdf_data = build_rota_pdf(rota, shifts, employees, config)
        except RotaExportError as exc:
            st.caption(f"No PDF: {exc}")
        else:
            st.download_button(
                "Download PDF",
                data=pdf_data,
                file_name=rota_pdf_filename(stem, rota),
                mime="application/pdf",
                key="download_pdf",
                help=DOWNLOAD_PDF_HELP,
            )

    st.caption(GRID_CAPTION)
    tabs = st.tabs([venue.name for venue in config.venues])
    for tab, venue in zip(tabs, config.venues, strict=True):
        with tab:
            rows = build_venue_grid(rota, shifts, employees, config, venue.id)
            if rows:
                st.markdown(_render_grid_html(rows, rota.week_start), unsafe_allow_html=True)
            else:
                st.info("No shifts in this venue.")

    _render_warnings(build_warnings(rota, shifts, employees, config), config)


def _render_manager_rules(config: PlanningConfig, stem: str, scope_id: str) -> None:
    views = manager_rule_views(
        ManagerRuleStore(_db_path(stem)).list_entries(),
        _employee_source(stem).list_employees(),
        config,
        scope_id,
    )
    with st.expander(f"Manager rules ({len(views)})"):
        st.caption(MANAGER_RULES_CAPTION)
        if not views:
            st.caption("No manager rules for this planning scope.")
        for view in views:
            st.markdown(f"**#{view.number}** · {view.pseudonym} · {view.summary}")
            st.caption(f'"{view.text}" · {view.created_on.strftime("%d.%m.%Y")}')


def _limits_caption(settings: AgentSettings) -> str:
    path = scripted_model_path()
    model_part = f"scripted ({path.name})" if path is not None else settings.chat_model
    return (
        f"Agent limits: {settings.max_tool_calls_per_turn} tool calls and "
        f"{settings.max_model_calls_per_turn} model calls per message · "
        f"{settings.model_max_retries} model retries · model timeout "
        f"{settings.model_timeout_s:g} s · solver time limit "
        f"{settings.solver_time_limit_s:g} s · model {model_part}"
    )


def _guard_caption(settings: AgentSettings) -> str:
    scripted = scripted_model_path() is not None
    label = MarkerClassifier.label if scripted else GUARD_MODEL_LABEL
    check_label = MarkerChecker.label if scripted else f"LLM check {settings.input_check_model}"
    return (
        f"Input screening: {label} · a message with an attack score of "
        f"{settings.input_guard_threshold:.2f} or more is blocked"
        f" · second stage: {check_label}"
    )


@st.cache_resource(show_spinner="Loading the input screening model...")
def _input_classifier(scripted: bool) -> InputClassifier:
    # One classifier per process; the argument keeps the scripted stand-in and the
    # real model apart. A failed load raises and is not cached (NFR-6).
    return build_input_classifier()


def _thread_id(stem: str, scope_id: str) -> str:
    generation = st.session_state["chat_generations"].get((stem, scope_id), 0)
    return f"{stem}:{scope_id}:{generation}"


def _chat_context(
    config: PlanningConfig,
    stem: str,
    scope_id: str,
    settings: AgentSettings,
    created: list[PendingChange],
) -> AgentContext:
    db_path = _db_path(stem)
    rota_store = RotaStore(db_path)
    # Snapshot in the main thread: the tools run in a worker thread without access
    # to Streamlit's session state (see _finish_turn).
    stored = {
        week: change
        for (key_stem, key_scope, week), change in st.session_state["pending"].items()
        if (key_stem, key_scope) == (stem, scope_id)
    }
    return AgentContext(
        config=config,
        scope_id=scope_id,
        rota_store=rota_store,
        event_store=EventStore(db_path),
        absence_store=AbsenceStore(db_path),
        rule_store=ManagerRuleStore(db_path),
        load_inputs=lambda week: _load_inputs(stem, scope_id, week, rota_store),
        on_pending=created.append,
        settings=settings,
        today=date.today(),
        pending_for=pending_lookup(stored, created),
    )


def _finish_turn(error: str | None, created: list[PendingChange], stem: str, scope_id: str) -> None:
    # The agent runs tools in a worker thread without access to Streamlit's
    # session state (verified against langchain 1.5.2): touching st.session_state
    # inside on_pending raises KeyError. So we only touch it here, after the run
    # has returned, using the `created` list collected locally during the run.
    if error is not None:
        st.session_state["errors"].append(error)
    for change in created:
        pending_key: PendingKey = (stem, scope_id, change.rota.week_start)
        st.session_state["pending"][pending_key] = change
    if created:
        st.session_state["jump_to_week"] = created[-1].rota.week_start
    st.rerun()


def _render_pending_notices(stem: str, scope_id: str, week_start: date) -> None:
    """Point to open proposals of this config and scope from the chat column (UX-11, D-49)."""
    weeks = sorted(
        week
        for (key_stem, key_scope, week) in st.session_state["pending"]
        if key_stem == stem and key_scope == scope_id
    )
    for week in weeks:
        st.warning(pending_notice(week.isocalendar().week, shown=week == week_start))


def _render_chat(
    config: PlanningConfig,
    stem: str,
    scope_id: str,
    week_start: date,
    settings: AgentSettings,
) -> None:
    st.markdown("### Chat")
    st.caption(CHAT_CAPTION)
    thread_id = _thread_id(stem, scope_id)

    agent = st.session_state.get("agent")
    messages: list = []
    confirmations: list[OpenConfirmation] = []
    if agent is not None:
        state = agent.get_state({"configurable": {"thread_id": thread_id}})
        messages = state.values.get("messages", [])
        confirmations = open_confirmations(agent, thread_id)
    items = build_chat_items(messages)

    with st.container(height=560):
        if not items:
            st.caption('Ask the assistant to plan a week, e.g. "Plan week 50."')
        for item in items:
            if item.kind in (ChatItemKind.user, ChatItemKind.assistant):
                st.chat_message(item.kind.value).markdown(item.text)
            elif item.kind == ChatItemKind.tool_call:
                st.caption(f"Tool: {item.text}")
            else:
                st.error(item.text)
        _render_pending_notices(stem, scope_id, week_start)

    if confirmations:
        with st.container(border=True):
            st.markdown("**Confirm change**")
            for confirmation in confirmations:
                st.markdown(confirmation.confirmation.text)
            if any(
                confirmation.confirmation.kind == InputChangeKind.add_event
                for confirmation in confirmations
            ):
                st.caption(EVENT_TIMES_CAPTION)
            confirm_col, reject_col = st.columns(2)
            with confirm_col:
                confirm_clicked = st.button("Confirm", key="confirm_input", help=CONFIRM_INPUT_HELP)
            with reject_col:
                reject_clicked = st.button("Reject", key="reject_input", help=REJECT_INPUT_HELP)

        if confirm_clicked or reject_clicked:
            created: list[PendingChange] = []
            context = _chat_context(config, stem, scope_id, settings, created)
            with st.spinner("Thinking..."):
                error = resume_chat_turn(
                    agent, confirm_clicked, thread_id=thread_id, context=context
                )
            _finish_turn(error, created, stem, scope_id)

    if st.button("New chat", key="new_chat", disabled=not items, help=NEW_CHAT_HELP):
        current = st.session_state["chat_generations"].get((stem, scope_id), 0)
        st.session_state["chat_generations"][(stem, scope_id)] = current + 1
        st.rerun()

    prompt = st.chat_input(
        "Message the planning assistant", key="chat_input", disabled=bool(confirmations)
    )
    if prompt:
        created = []
        context = _chat_context(config, stem, scope_id, settings, created)

        if agent is None:
            try:
                model = build_model(settings)
                classifier = _input_classifier(scripted_model_path() is not None)
                checker = build_input_checker(settings)
                agent = build_agent(model, settings, classifier=classifier, checker=checker)
            except AgentConfigError as exc:
                st.session_state["errors"].append(str(exc))
                st.rerun()
            st.session_state["agent"] = agent

        with st.spinner("Thinking..."):
            error = run_chat_turn(agent, prompt, thread_id=thread_id, context=context)

        _finish_turn(error, created, stem, scope_id)


def main() -> None:
    configure_logging()
    st.set_page_config(page_title="Shift Planner", layout="wide")
    st.session_state.setdefault("errors", [])
    st.session_state.setdefault("pending", {})
    st.session_state.setdefault("chat_generations", {})
    st.session_state.setdefault("week", _default_week())
    jump_to_week = st.session_state.pop("jump_to_week", None)
    if jump_to_week is not None:
        st.session_state["week"] = jump_to_week

    config: PlanningConfig | None = None
    scope_id: str | None = None
    settings: AgentSettings | None = None
    week_start = _week_start_of(st.session_state["week"])
    plan_clicked = False
    replan_clicked = False

    with st.sidebar:
        with st.expander(HOW_TO_USE_TITLE):
            st.markdown(HOW_TO_USE)

        stem = st.selectbox(
            "Config", _configs(), key="config", format_func=config_label, help=CONFIG_HELP
        )

        try:
            config = load_config(CONFIG_DIR / f"{stem}.yaml")
        except ConfigError as exc:
            st.error(str(exc))

        if config is not None:
            scope_name_to_id = {scope.name: scope.id for scope in config.planning_scopes}
            chosen_scope_name = st.selectbox(
                "Scope", list(scope_name_to_id), key="scope", help=SCOPE_HELP
            )
            scope_id = scope_name_to_id[chosen_scope_name]

        chosen_week = st.date_input("Week", key="week", help=WEEK_HELP)
        if isinstance(chosen_week, date):
            week_start = _week_start_of(chosen_week)
        week_end = week_start + timedelta(days=6)
        st.caption(
            f"Week {week_start.isocalendar().week} · "
            f"{week_start.strftime('%d.%m.')}–{week_end.strftime('%d.%m.%Y')}"
        )

        if config is not None and scope_id is not None:
            try:
                _render_manager_rules(config, stem, scope_id)
            except _ERROR_TYPES as exc:
                st.error(str(exc))

        with st.expander("Developer"):
            st.caption(DEVELOPER_CAPTION)
            try:
                settings = load_agent_settings()
            except AgentConfigError as exc:
                st.error(str(exc))
            else:
                st.caption(_limits_caption(settings))
                st.caption(_guard_caption(settings))

            published_versions: list[int] = []
            if scope_id is not None:
                published_versions = RotaStore(_db_path(stem)).versions(scope_id, week_start)
            plan_clicked = st.button(
                "Plan week (solver only, no agent)",
                key="plan_week",
                disabled=bool(published_versions),
                help=PLAN_WEEK_HELP,
            )
            replan_clicked = st.button(
                "Replan week (solver only, no agent)",
                key="replan_week",
                disabled=not published_versions,
                help=REPLAN_WEEK_HELP,
            )

    if plan_clicked and config is not None and scope_id is not None and settings is not None:
        try:
            _propose_week(config, stem, scope_id, week_start, settings)
        except _ERROR_TYPES as exc:
            st.session_state["errors"].append(str(exc))

    if replan_clicked and config is not None and scope_id is not None and settings is not None:
        try:
            _propose_week(config, stem, scope_id, week_start, settings)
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
        if config is not None and scope_id is not None and settings is not None:
            _render_chat(config, stem, scope_id, week_start, settings)


if __name__ == "__main__":
    main()
