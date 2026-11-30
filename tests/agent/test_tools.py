from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from shift_planner.agent import AgentContext, ScriptedModel, build_agent, propose_week
from shift_planner.agent import tools as tools_module
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.agent.pending import PendingChange
from shift_planner.agent.proposals import ProposalResult
from shift_planner.data.sources import DataSourceError
from shift_planner.domain.staff import Absence, AbsenceKind
from shift_planner.solver.solve import SolveResult, SolveStatus
from shift_planner.store import AbsenceStore, RotaStoreError

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday


def _run_tool(context: AgentContext, name: str, args: dict) -> tuple[ToolMessage, list]:
    model = ScriptedModel([[{"name": name, "args": args}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    result = agent.invoke(
        {"messages": [HumanMessage("go")]},
        config={"configurable": {"thread_id": "t"}},
        context=context,
    )
    messages = result["messages"]
    tool_messages = [m for m in messages if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    return tool_messages[0], messages


# --- get_planning_data ----------------------------------------------------------


def test_get_planning_data_service(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    message, _ = _run_tool(context, "get_planning_data", {"iso_year": 2026, "iso_week": 50})

    data = json.loads(message.content)
    assert data["scope"] == {"id": "service", "name": "Service", "areas": ["service"]}
    assert data["week"] == {
        "iso_year": 2026,
        "iso_week": 50,
        "start": "2026-12-07",
        "end": "2026-12-13",
    }
    assert [venue["id"] for venue in data["venues"]] == ["restaurant", "bistro", "event_venue"]
    assert len(data["employees"]) == 14
    assert all(employee["area"] == "service" for employee in data["employees"])
    assert all("hourly_wage_eur" not in employee for employee in data["employees"])

    assert {
        employee["id"]: employee["day_off_wishes"]
        for employee in data["employees"]
        if employee["day_off_wishes"]
    } == {"service-11": ["2026-12-10"]}

    assert data["absences"] == [
        {
            "employee_id": "service-03",
            "start_date": "2026-12-12",
            "end_date": "2026-12-14",
            "kind": "unavailable",
        }
    ]
    assert data["events"] == []
    assert data["published_versions"] == []


def test_get_planning_data_kitchen(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("kitchen")
    message, _ = _run_tool(context, "get_planning_data", {"iso_year": 2026, "iso_week": 50})

    data = json.loads(message.content)
    assert data["scope"] == {
        "id": "kitchen",
        "name": "Kitchen",
        "areas": ["kitchen", "dishwashing"],
    }
    assert len(data["employees"]) == 8
    assert len(data["absences"]) == 3


def test_get_planning_data_published_versions(make_context: Callable[..., AgentContext]) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)
    _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})
    inputs = context.load_inputs(WEEK_START)
    context.rota_store.publish(
        pending_list[0].rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    message, _ = _run_tool(context, "get_planning_data", {"iso_year": 2026, "iso_week": 50})
    data = json.loads(message.content)
    assert data["published_versions"] == [1]


# --- solve_week ------------------------------------------------------------------


def test_solve_week_service(make_context: Callable[..., AgentContext]) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)
    message, _ = _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})

    data = json.loads(message.content)
    assert data["status"] == "optimal"
    assert data["version"] == 1
    assert data["base_version"] is None
    assert (data["slots"], data["internal"], data["external"]) == (49, 43, 6)
    assert sum(entry["count"] for entry in data["warnings"]["external"]) == 6
    assert data["warnings"]["unmet_wishes"] == []
    assert data["warnings"]["mini_job"] == []
    assert data["changes"] == []
    assert data["note"] == tools_module.PROPOSAL_NOTE

    assert len(pending_list) == 1
    assert pending_list[0].rota.version == 1
    assert context.rota_store.versions("service", WEEK_START) == []


def test_solve_week_kitchen_unmet_wishes(make_context: Callable[..., AgentContext]) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("kitchen", on_pending=pending_list.append)
    message, _ = _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})

    data = json.loads(message.content)
    assert (data["slots"], data["internal"], data["external"]) == (49, 43, 6)
    assert [(wish["pseudonym"], wish["on_date"]) for wish in data["warnings"]["unmet_wishes"]] == [
        ("Max H.", "2026-12-11")
    ]


def test_solve_week_replan_after_absence(
    make_context: Callable[..., AgentContext], db_path: Path
) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)
    _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})

    inputs = context.load_inputs(WEEK_START)
    context.rota_store.publish(
        pending_list[0].rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    AbsenceStore(db_path).add_absence(
        Absence(
            employee_id="service-04",
            start_date=date(2026, 12, 11),
            end_date=date(2026, 12, 11),
            kind=AbsenceKind.unavailable,
        ),
        employees=inputs.employees,
    )

    message, _ = _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})
    data = json.loads(message.content)

    assert data["status"] == "optimal"
    assert data["version"] == 2
    assert data["base_version"] == 1
    assert (data["slots"], data["internal"], data["external"]) == (49, 42, 7)
    assert data["changes"] == [
        {
            "shift_id": "restaurant:lunch_station_2:2026-12-11",
            "day": "Fri 11.12.",
            "venue": "Demo Restaurant",
            "time_range": "11:30–15:00",
            "role": "station",
            "before": "Noah V.",
            "after": "Hanna N.",
        },
        {
            "shift_id": "restaurant:evening_station_fri_sat:2026-12-11",
            "day": "Fri 11.12.",
            "venue": "Demo Restaurant",
            "time_range": "17:30–23:00",
            "role": "station",
            "before": "Noah V.",
            "after": "External – book",
        },
    ]


def test_solve_week_replan_without_changes(make_context: Callable[..., AgentContext]) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)
    _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})

    inputs = context.load_inputs(WEEK_START)
    context.rota_store.publish(
        pending_list[0].rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    message, _ = _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})
    data = json.loads(message.content)
    assert (data["version"], data["base_version"], data["changes"]) == (2, 1, [])


def test_solve_week_no_plan(
    monkeypatch: pytest.MonkeyPatch, make_context: Callable[..., AgentContext]
) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)

    infeasible = SolveResult(
        status=SolveStatus.infeasible,
        rota=None,
        stage_values={},
        runtime_s=0.0,
        conflict_rule_ids=["HR-3"],
        conflict_assignments=[],
    )
    monkeypatch.setattr(
        tools_module,
        "propose_week",
        lambda *args, **kwargs: ProposalResult(pending=None, solve_result=infeasible),
    )

    message, _ = _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})
    data = json.loads(message.content)

    assert data["status"] == "infeasible"
    assert data["version"] is None
    assert data["warnings"] is None
    assert data["conflict_rule_ids"] == ["HR-3"]
    assert data["note"] == tools_module.NO_PLAN_NOTE
    assert pending_list == []


def test_solve_week_report_build_failure_does_not_call_on_pending(
    monkeypatch: pytest.MonkeyPatch, make_context: Callable[..., AgentContext], db_path: Path
) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)

    inputs = context.load_inputs(WEEK_START)
    first = propose_week(
        context.config,
        context.scope_id,
        WEEK_START,
        inputs=inputs,
        rota_store=context.rota_store,
        time_limit_s=context.settings.solver_time_limit_s,
        num_workers=context.settings.solver_num_workers,
        random_seed=context.settings.solver_random_seed,
    )
    assert first.pending is not None
    context.rota_store.publish(
        first.pending.rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    AbsenceStore(db_path).add_absence(
        Absence(
            employee_id="service-04",
            start_date=date(2026, 12, 11),
            end_date=date(2026, 12, 11),
            kind=AbsenceKind.unavailable,
        ),
        employees=inputs.employees,
    )

    def _fail_shifts(*args: object, **kwargs: object) -> list[object]:
        raise RotaStoreError("snapshot missing")

    monkeypatch.setattr(context.rota_store, "shifts", _fail_shifts)

    message, _ = _run_tool(context, "solve_week", {"iso_year": 2026, "iso_week": 50})
    data = json.loads(message.content)

    assert data == {"error": "snapshot missing"}
    assert pending_list == []


# --- errors ------------------------------------------------------------------------


@pytest.mark.parametrize("tool_name", ["get_planning_data", "solve_week", "find_substitutes"])
def test_nonexistent_iso_week_returns_tool_error(
    make_context: Callable[..., AgentContext], tool_name: str
) -> None:
    context = make_context("service")
    message, _ = _run_tool(context, tool_name, {"iso_year": 2027, "iso_week": 53})

    data = json.loads(message.content)
    assert data == {"error": "ISO week 53 does not exist in 2027"}


def test_invalid_iso_week_argument_is_a_validation_error(
    make_context: Callable[..., AgentContext],
) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)
    message, _ = _run_tool(context, "get_planning_data", {"iso_year": 2026, "iso_week": 54})

    assert message.status == "error"
    assert "iso_week" in message.content
    assert "less than or equal to 53" in message.content
    assert pending_list == []


@pytest.mark.parametrize("tool_name", ["get_planning_data", "solve_week", "find_substitutes"])
def test_data_source_error_becomes_tool_error(
    make_context: Callable[..., AgentContext], tool_name: str
) -> None:
    context = make_context("service")

    def _failing_load_inputs(week_start: date) -> None:
        raise DataSourceError("employees file unreadable")

    context = AgentContext(
        config=context.config,
        scope_id=context.scope_id,
        rota_store=context.rota_store,
        event_store=context.event_store,
        absence_store=context.absence_store,
        rule_store=context.rule_store,
        load_inputs=_failing_load_inputs,  # type: ignore[arg-type]
        on_pending=context.on_pending,
        settings=context.settings,
        today=context.today,
    )
    message, _ = _run_tool(context, tool_name, {"iso_year": 2026, "iso_week": 50})

    data = json.loads(message.content)
    assert data == {"error": "employees file unreadable"}


def test_unexpected_exception_propagates_out_of_agent_invoke(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")

    def _failing_load_inputs(week_start: date) -> None:
        raise RuntimeError("boom")

    context = AgentContext(
        config=context.config,
        scope_id=context.scope_id,
        rota_store=context.rota_store,
        event_store=context.event_store,
        absence_store=context.absence_store,
        rule_store=context.rule_store,
        load_inputs=_failing_load_inputs,  # type: ignore[arg-type]
        on_pending=context.on_pending,
        settings=context.settings,
        today=context.today,
    )

    model = ScriptedModel(
        [[{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}]]
    )
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    with pytest.raises(RuntimeError, match="boom"):
        agent.invoke(
            {"messages": [HumanMessage("go")]},
            config={"configurable": {"thread_id": "t"}},
            context=context,
        )


def test_get_planning_data_schema_exposes_exactly_iso_year_and_iso_week() -> None:
    tool = tools_module.get_planning_data_tool
    assert set(tool.tool_call_schema.model_fields) == {"iso_year", "iso_week"}
    fields = tool.tool_call_schema.model_fields
    assert fields["iso_year"].is_required()
    assert fields["iso_week"].is_required()
    assert tool.args["iso_week"]["minimum"] == 1
    assert tool.args["iso_week"]["maximum"] == 53
