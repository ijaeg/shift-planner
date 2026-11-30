"""check_rota, explain_assignment, the conflict details of solve_week and the read
access to open proposals (FR-2, S-3, S-4, AC-4.4, D-37), including the fixed test
case of spec §10 through the agent's tools."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from langchain_core.messages import HumanMessage, ToolMessage

from shift_planner.agent import AgentContext, AgentSettings, ScriptedModel, build_agent
from shift_planner.agent import explain_tools as explain_module
from shift_planner.agent import tools as tools_module
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.agent.pending import PendingChange, PendingChangeKind, pending_lookup
from shift_planner.agent.prompt import render_system_prompt
from shift_planner.agent.proposals import propose_week
from shift_planner.agent.rule_tools import save_manager_rule_tool
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.week_inputs import WeekInputs
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus
from shift_planner.domain.staff import Absence, AbsenceKind, Employee
from shift_planner.memory import ManagerRuleStore
from shift_planner.solver.solve import SolveStatus
from shift_planner.store import AbsenceStore, EventStore, RotaStore

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday
WEEK_ARGS = {"iso_year": 2026, "iso_week": 50}
LUNCH = "restaurant:lunch_station_2:2026-12-11"
EVENT_LEAD = "ev1:lead"
FRIDAY_RUNNER = "venue2:runner_fri:2026-12-11"
REST_8_OF_11 = "employee 'lead1' rest 8 h 00 min, requires at least 11 h 00 min"


def _run_tool(context: AgentContext, name: str, args: dict) -> dict:
    model = ScriptedModel([[{"name": name, "args": args}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    result = agent.invoke(
        {"messages": [HumanMessage("go")]},
        config={"configurable": {"thread_id": "t"}},
        context=context,
    )
    [message] = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    return json.loads(str(message.content))


def _proposal(context: AgentContext) -> PendingChange:
    inputs = context.load_inputs(WEEK_START)
    result = propose_week(
        context.config,
        context.scope_id,
        WEEK_START,
        inputs=inputs,
        rota_store=context.rota_store,
        time_limit_s=context.settings.solver_time_limit_s,
        num_workers=context.settings.solver_num_workers,
        random_seed=context.settings.solver_random_seed,
    )
    assert result.pending is not None
    return result.pending


def _publish(context: AgentContext, rota: Rota) -> None:
    inputs = context.load_inputs(WEEK_START)
    context.rota_store.publish(
        rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
        manager_rules=inputs.manager_rules,
    )


def _with_proposal(context: AgentContext, pending: PendingChange) -> AgentContext:
    return replace(context, pending_for=pending_lookup({WEEK_START: pending}, []))


# --- pending_lookup ------------------------------------------------------------------


def _pending(version: int) -> PendingChange:
    rota = Rota(
        scope_id="service",
        week_start=WEEK_START,
        assignments=[],
        status=RotaStatus.proposed,
        version=version,
    )
    return PendingChange(
        kind=PendingChangeKind.rota_proposal,
        rota=rota,
        solve_status=SolveStatus.optimal,
        shifts=[],
        base_version=None,
        changes=[],
    )


def test_pending_lookup_prefers_the_latest_proposal_of_the_running_turn() -> None:
    stored = _pending(1)
    created: list[PendingChange] = []
    lookup = pending_lookup({WEEK_START: stored}, created)

    assert lookup(WEEK_START) is stored
    assert lookup(date(2026, 12, 14)) is None

    first, second = _pending(2), _pending(3)
    created.extend([first, second])
    assert lookup(WEEK_START) is second


# --- check_rota --------------------------------------------------------------------


def test_check_rota_without_rota_is_an_error(make_context: Callable[..., AgentContext]) -> None:
    data = _run_tool(make_context("service"), "check_rota", WEEK_ARGS)
    assert data == {
        "error": "week 50/2026 has no proposal and no published rota; call solve_week first"
    }


def test_check_rota_checks_the_open_proposal(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    pending = _proposal(context)

    data = _run_tool(_with_proposal(context, pending), "check_rota", WEEK_ARGS)

    assert (data["source"], data["version"]) == ("proposal", 1)
    assert data["violations"] == []
    assert data["note"] == explain_module.CHECK_OK_NOTE
    assert set(data["warnings"]) == {"external", "unmet_wishes", "mini_job"}


def test_check_rota_finds_a_new_absence_in_the_published_rota(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish(context, _proposal(context).rota)
    inputs = context.load_inputs(WEEK_START)
    context.absence_store.add_absence(
        Absence(
            employee_id="service-04",
            start_date=date(2026, 12, 11),
            end_date=date(2026, 12, 11),
            kind=AbsenceKind.unavailable,
        ),
        employees=inputs.employees,
    )

    data = _run_tool(context, "check_rota", WEEK_ARGS)

    assert (data["source"], data["version"]) == ("published", 1)
    assert data["note"] == explain_module.CHECK_VIOLATIONS_NOTE
    assert {v["rule_id"] for v in data["violations"]} == {"HR-3"}
    assert {v["pseudonym"] for v in data["violations"]} == {"Noah V."}
    lunch = next(v for v in data["violations"] if v["shift"]["shift_id"] == LUNCH)
    assert lunch["shift"] == {
        "shift_id": LUNCH,
        "day": "Fri 11.12.",
        "venue": "Demo Restaurant",
        "time_range": "11:30–15:00",
        "role": "station",
    }
    assert lunch["message"] == (
        f"employee 'service-04' has absence 'unavailable' covering 2026-12-11, "
        f"assigned to shift {LUNCH!r}"
    )


# --- explain_assignment ----------------------------------------------------------


def test_explain_assignment_needs_an_employee_or_a_shift(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    data = _run_tool(_with_proposal(context, _proposal(context)), "explain_assignment", WEEK_ARGS)
    assert data == {"error": "pass employee_id, shift_id or both"}


def test_explain_assignment_person_in_the_published_rota(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish(context, _proposal(context).rota)

    data = _run_tool(context, "explain_assignment", {**WEEK_ARGS, "employee_id": "service-04"})

    assert (data["source"], data["version"], data["shift"]) == ("published", 1, None)
    assert data["note"] == explain_module.EXPLAIN_NOTE
    employee = data["employee"]
    assert (employee["employee_id"], employee["pseudonym"]) == ("service-04", "Noah V.")
    assert LUNCH in [line["shift_id"] for line in employee["shifts"]]
    assert employee["difference_min"] == employee["planned_min"] - employee["target_min"]


def test_explain_assignment_unknown_shift(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    data = _run_tool(
        _with_proposal(context, _proposal(context)),
        "explain_assignment",
        {**WEEK_ARGS, "shift_id": "nope"},
    )
    assert data == {"error": "unknown shift id 'nope' in week 50/2026"}


# --- solve_week: conflict details (AC-4.4) ---------------------------------------


def test_solve_week_infeasible_lists_conflict_details(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish(context, _proposal(context).rota)
    inputs = context.load_inputs(WEEK_START)
    context.absence_store.add_absence(
        Absence(
            employee_id="service-04",
            start_date=date(2026, 12, 11),
            end_date=date(2026, 12, 11),
            kind=AbsenceKind.unavailable,
        ),
        employees=inputs.employees,
    )

    data = _run_tool(
        context,
        "solve_week",
        {**WEEK_ARGS, "accepted_substitutes": [{"shift_id": LUNCH, "employee_id": "service-04"}]},
    )

    assert data["status"] == "infeasible"
    assert data["conflict_rule_ids"] == ["HR-3"]
    [detail] = data["conflict_details"]
    assert (detail["rule_id"], detail["employee_id"], detail["pseudonym"]) == (
        "HR-3",
        "service-04",
        "Noah V.",
    )
    assert detail["shift"]["shift_id"] == LUNCH
    assert "absence 'unavailable' covering 2026-12-11" in detail["message"]


# --- fixed test case spec §10 / AC-4.4 through the tools --------------------------


def _ac44_context(
    tmp_path: Path, config: PlanningConfig, event: Event, lead: Employee
) -> AgentContext:
    db_path = tmp_path / "ac44.db"
    rota_store = RotaStore(db_path)

    def load_inputs(week_start: date) -> WeekInputs:
        previous: dict[str, datetime] = rota_store.previous_work_end("service", week_start)
        return WeekInputs(
            scope_id="service",
            week_start=week_start,
            employees=[lead],
            absences=[],
            events=[event],
            previous_work_end=previous,
        )

    return AgentContext(
        config=config,
        scope_id="service",
        rota_store=rota_store,
        event_store=EventStore(db_path),
        absence_store=AbsenceStore(db_path),
        rule_store=ManagerRuleStore(db_path),
        load_inputs=load_inputs,
        on_pending=lambda pending: None,
        settings=AgentSettings(solver_num_workers=1, solver_time_limit_s=10.0),
        today=date(2026, 11, 30),
    )


def test_fixed_case_explain_assignment_names_rest_actual_and_required(
    tmp_path: Path, ac44_config: PlanningConfig, ac44_event: Event, ac44_lead: Employee
) -> None:
    context = _ac44_context(tmp_path, ac44_config, ac44_event, ac44_lead)
    solved = _proposal(context)
    rota = solved.rota.model_copy(
        update={
            "assignments": [
                Assignment(
                    shift_id=a.shift_id,
                    employee_id="lead1" if a.shift_id == EVENT_LEAD else None,
                )
                for a in solved.rota.assignments
            ]
        }
    )
    pending = solved.model_copy(update={"rota": rota})

    data = _run_tool(
        _with_proposal(context, pending),
        "explain_assignment",
        {**WEEK_ARGS, "shift_id": FRIDAY_RUNNER},
    )

    shift = data["shift"]
    assert (shift["assigned"], shift["external_slots"]) == ([], 1)
    [check] = shift["others"]
    assert (check["pseudonym"], check["allowed"]) == ("Lead One", False)
    assert {"rule_id": "HR-8", "message": REST_8_OF_11} in check["reasons"]


def test_fixed_case_solve_week_reports_no_rota_with_conflict_details(
    tmp_path: Path, ac44_config: PlanningConfig, ac44_event: Event, ac44_lead: Employee
) -> None:
    context = _ac44_context(tmp_path, ac44_config, ac44_event, ac44_lead)
    solved = _proposal(context).rota
    published = solved.model_copy(
        update={
            "assignments": [
                Assignment(
                    shift_id=a.shift_id,
                    employee_id="lead1" if a.shift_id == FRIDAY_RUNNER else None,
                )
                for a in solved.assignments
            ]
        }
    )
    _publish(context, published)
    created: list[PendingChange] = []
    context = replace(context, on_pending=created.append)

    data = _run_tool(
        context,
        "solve_week",
        {**WEEK_ARGS, "accepted_substitutes": [{"shift_id": EVENT_LEAD, "employee_id": "lead1"}]},
    )

    assert (data["status"], data["version"]) == ("infeasible", None)
    assert data["conflict_rule_ids"] == ["HR-8"]
    assert {"shift_id": EVENT_LEAD, "employee_id": "lead1"} in data["conflict_assignments"]
    rest = [d for d in data["conflict_details"] if d["message"] == REST_8_OF_11]
    assert [(d["pseudonym"], d["shift"]["shift_id"]) for d in rest] == [("Lead One", FRIDAY_RUNNER)]
    assert data["note"] == tools_module.NO_PLAN_NOTE
    assert created == []
    assert context.rota_store.versions("service", WEEK_START) == [1]


# --- manager rule text word for word (FR-10) -----------------------------------------


def test_rule_text_is_asked_for_word_for_word(make_context: Callable[..., AgentContext]) -> None:
    schema = save_manager_rule_tool.tool_call_schema.model_json_schema()
    assert schema["properties"]["text"]["description"] == (
        "The manager's instruction word for word from the manager's message; never "
        "rephrase or shorten it"
    )
    prompt = render_system_prompt(make_context("service"))
    assert "word for word from the manager's message; never rephrase or shorten it" in prompt
