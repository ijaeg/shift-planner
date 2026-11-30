from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, timedelta

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.types import Command

from shift_planner.agent import AgentContext, AgentSettings, ScriptedModel, build_agent
from shift_planner.agent import tools as tools_module
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.agent.pending import PendingChange
from shift_planner.agent.proposals import propose_week
from shift_planner.domain.planning import Event

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday

WEDDING_ARGS = {
    "iso_year": 2026,
    "iso_week": 50,
    "weekday": "sat",
    "venue_id": "event_venue",
    "start": "18:00",
    "end": "02:00",
    "guests": 120,
    "kind": "wedding",
}
WEDDING_TEXT = "Add event: Demo Event Hall, Sat 12.12.2026, 18:00–02:00, 120 guests (wedding)"

NOAH_ARGS = {
    "iso_year": 2026,
    "iso_week": 50,
    "employee_id": "service-04",
    "from_weekday": "fri",
    "to_weekday": "fri",
    "kind": "unavailable",
}
NOAH_TEXT = "Add absence: Noah V., Fri 11.12.2026, unavailable"


def _pause(context: AgentContext, name: str, args: dict, thread: str = "t") -> tuple:
    model = ScriptedModel([[{"name": name, "args": args}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    config = {"configurable": {"thread_id": thread}}
    agent.invoke({"messages": [HumanMessage("go")]}, config=config, context=context)
    return agent, config


def _resume(agent, config: dict, context: AgentContext, value: object) -> dict:
    state = agent.get_state(config)
    resume = {item.id: value for item in state.interrupts}
    return agent.invoke(Command(resume=resume), config=config, context=context)


def _run_single_turn(context: AgentContext, name: str, args: dict) -> ToolMessage:
    model = ScriptedModel([[{"name": name, "args": args}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    result = agent.invoke(
        {"messages": [HumanMessage("go")]},
        config={"configurable": {"thread_id": "single"}},
        context=context,
    )
    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    return tool_messages[0]


# --- add_event: pause, confirm, reject -------------------------------------------


def test_add_event_pauses_with_confirmation(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    agent, config = _pause(context, "add_event", WEDDING_ARGS)

    state = agent.get_state(config)
    assert [item.value for item in state.interrupts] == [
        {"kind": "add_event", "text": WEDDING_TEXT}
    ]
    assert [m for m in state.values["messages"] if isinstance(m, ToolMessage)] == []
    assert context.event_store.list_events(WEEK_START, WEEK_START + timedelta(days=6)) == []


def test_add_event_confirmed_is_stored(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    agent, config = _pause(context, "add_event", WEDDING_ARGS)

    result = _resume(agent, config, context, True)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    data = json.loads(tool_messages[0].content)
    assert data == {
        "status": "stored",
        "change": WEDDING_TEXT,
        "event_id": "event_venue-2026-12-12-1",
        "absence_number": None,
        "iso_year": 2026,
        "iso_week": 50,
        "note": tools_module.STORED_NOTE,
    }
    assert context.event_store.list_events(WEEK_START, WEEK_START + timedelta(days=6)) == [
        Event(
            id="event_venue-2026-12-12-1",
            venue_id="event_venue",
            on_date=date(2026, 12, 12),
            start="18:00",
            end="02:00",
            guests=120,
            kind="wedding",
        )
    ]
    assert agent.get_state(config).interrupts == ()
    assert result["messages"][-1].content == "done"


def test_add_event_rejected_stores_nothing(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    agent, config = _pause(context, "add_event", WEDDING_ARGS)

    result = _resume(agent, config, context, False)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    data = json.loads(tool_messages[0].content)
    assert data == {
        "status": "rejected",
        "change": WEDDING_TEXT,
        "event_id": None,
        "absence_number": None,
        "iso_year": 2026,
        "iso_week": 50,
        "note": tools_module.REJECTED_NOTE,
    }
    assert context.event_store.list_events(WEEK_START, WEEK_START + timedelta(days=6)) == []


def test_add_event_second_id_is_next_free(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    context.event_store.add_event(
        Event(
            id="event_venue-2026-12-12-1",
            venue_id="event_venue",
            on_date=date(2026, 12, 12),
            start="12:00",
            end="16:00",
            guests=30,
            kind="test",
        ),
        config=context.config,
    )

    agent, config = _pause(context, "add_event", WEDDING_ARGS)
    result = _resume(agent, config, context, True)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    data = json.loads(tool_messages[0].content)
    assert data["event_id"] == "event_venue-2026-12-12-2"


@pytest.mark.parametrize(
    ("overrides", "expected_message"),
    [
        ({"venue_id": "garden"}, "event 'garden-2026-12-12-1': unknown venue id 'garden'"),
        (
            {"end": "03:00"},
            "event 'event_venue-2026-12-12-1': crosses midnight and ends at 03:00:00, "
            "after latest_end 02:00:00",
        ),
        (
            {"end": "18:00"},
            "Value error, event 'event_venue-2026-12-12-1': end must not equal start",
        ),
        (
            {"iso_year": 2027, "iso_week": 53},
            "ISO week 53 does not exist in 2027",
        ),
    ],
)
def test_add_event_invalid_returns_error_without_pausing(
    make_context: Callable[..., AgentContext], overrides: dict, expected_message: str
) -> None:
    context = make_context("service")
    args = {**WEDDING_ARGS, **overrides}

    message = _run_single_turn(context, "add_event", args)

    assert json.loads(message.content) == {"error": expected_message}
    assert context.event_store.list_events(date(2020, 1, 1), date(2030, 1, 1)) == []


# --- add_absence: pause, confirm, reject -----------------------------------------


def test_add_absence_pauses_with_confirmation(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    agent, config = _pause(context, "add_absence", NOAH_ARGS)

    state = agent.get_state(config)
    assert [item.value for item in state.interrupts] == [{"kind": "add_absence", "text": NOAH_TEXT}]


def test_add_absence_confirmed_is_stored(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    agent, config = _pause(context, "add_absence", NOAH_ARGS)

    result = _resume(agent, config, context, True)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    data = json.loads(tool_messages[0].content)
    assert data == {
        "status": "stored",
        "change": NOAH_TEXT,
        "event_id": None,
        "absence_number": 1,
        "iso_year": 2026,
        "iso_week": 50,
        "note": tools_module.STORED_NOTE,
    }
    entries = context.absence_store.list_entries(WEEK_START, WEEK_START + timedelta(days=6))
    assert len(entries) == 1
    assert entries[0].number == 1
    assert entries[0].absence.employee_id == "service-04"
    assert entries[0].absence.start_date == date(2026, 12, 11)
    assert entries[0].absence.end_date == date(2026, 12, 11)
    assert entries[0].absence.kind == "unavailable"


def test_add_absence_range_text(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    args = {**NOAH_ARGS, "from_weekday": "mon", "to_weekday": "wed", "kind": "holiday"}
    agent, config = _pause(context, "add_absence", args)

    state = agent.get_state(config)
    assert [item.value for item in state.interrupts] == [
        {
            "kind": "add_absence",
            "text": "Add absence: Noah V., Mon 07.12.2026–Wed 09.12.2026, holiday",
        }
    ]


def test_add_absence_rejected_stores_nothing(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    agent, config = _pause(context, "add_absence", NOAH_ARGS)

    result = _resume(agent, config, context, False)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    data = json.loads(tool_messages[0].content)
    assert data == {
        "status": "rejected",
        "change": NOAH_TEXT,
        "event_id": None,
        "absence_number": None,
        "iso_year": 2026,
        "iso_week": 50,
        "note": tools_module.REJECTED_NOTE,
    }
    assert context.absence_store.list_entries(WEEK_START, WEEK_START + timedelta(days=6)) == []


@pytest.mark.parametrize(
    ("overrides", "expected_message"),
    [
        (
            {"from_weekday": "sat", "to_weekday": "fri"},
            "to_weekday fri is before from_weekday sat",
        ),
        (
            {"employee_id": "kitchen-05"},
            "unknown employee id 'kitchen-05' in planning scope 'service'",
        ),
        (
            {"employee_id": "service-99"},
            "unknown employee id 'service-99' in planning scope 'service'",
        ),
    ],
)
def test_add_absence_invalid_returns_error_without_pausing(
    make_context: Callable[..., AgentContext], overrides: dict, expected_message: str
) -> None:
    context = make_context("service")
    args = {**NOAH_ARGS, **overrides}

    message = _run_single_turn(context, "add_absence", args)

    assert json.loads(message.content) == {"error": expected_message}
    assert context.absence_store.list_entries(date(2020, 1, 1), date(2030, 1, 1)) == []


def test_add_absence_invalid_kind_is_argument_validation_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    args = {**NOAH_ARGS, "kind": "sick"}
    model = ScriptedModel([[{"name": "add_absence", "args": args}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    config = {"configurable": {"thread_id": "invalid-kind"}}

    result = agent.invoke({"messages": [HumanMessage("go")]}, config=config, context=context)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert tool_messages[0].status == "error"
    assert agent.get_state(config).interrupts == ()


# --- S-1: event, then solve_week (D-28) ------------------------------------------


def test_s1_add_event_then_solve_week(make_context: Callable[..., AgentContext]) -> None:
    pending_list: list[PendingChange] = []
    settings = AgentSettings(solver_num_workers=8, solver_time_limit_s=30.0)
    context = make_context("service", on_pending=pending_list.append, settings=settings)

    model = ScriptedModel(
        [
            [{"name": "add_event", "args": WEDDING_ARGS}],
            [{"name": "solve_week", "args": {"iso_year": 2026, "iso_week": 50}}],
            "final",
        ]
    )
    agent = build_agent(model, settings, classifier=MarkerClassifier())
    config = {"configurable": {"thread_id": "s1"}}
    agent.invoke({"messages": [HumanMessage("go")]}, config=config, context=context)

    result = _resume(agent, config, context, True)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 2
    solve_data = json.loads(tool_messages[-1].content)
    assert solve_data["status"] == "optimal"
    assert solve_data["version"] == 1
    assert (solve_data["slots"], solve_data["internal"], solve_data["external"]) == (54, 44, 10)
    assert result["messages"][-1].content == "final"

    assert len(pending_list) == 1
    shift_ids = {shift.id for shift in pending_list[0].shifts}
    assert "event_venue-2026-12-12-1:service" in shift_ids
    assert "event_venue-2026-12-12-1:lead" in shift_ids


# --- S-2: absence, then solve_week re-plans (D-28) -------------------------------


def test_s2_add_absence_then_solve_week_replans(
    make_context: Callable[..., AgentContext], fast_settings: AgentSettings
) -> None:
    context = make_context("service", settings=fast_settings)
    inputs = context.load_inputs(WEEK_START)
    first = propose_week(
        context.config,
        context.scope_id,
        WEEK_START,
        inputs=inputs,
        rota_store=context.rota_store,
        time_limit_s=fast_settings.solver_time_limit_s,
        num_workers=fast_settings.solver_num_workers,
        random_seed=fast_settings.solver_random_seed,
    )
    assert first.pending is not None
    context.rota_store.publish(
        first.pending.rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    model = ScriptedModel(
        [
            [{"name": "add_absence", "args": NOAH_ARGS}],
            [{"name": "solve_week", "args": {"iso_year": 2026, "iso_week": 50}}],
            "final",
        ]
    )
    agent = build_agent(model, fast_settings, classifier=MarkerClassifier())
    config = {"configurable": {"thread_id": "s2"}}
    agent.invoke({"messages": [HumanMessage("go")]}, config=config, context=context)

    result = _resume(agent, config, context, True)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    solve_data = json.loads(tool_messages[-1].content)
    assert solve_data["version"] == 2
    assert solve_data["base_version"] == 1
    assert (solve_data["internal"], solve_data["external"]) == (42, 7)
    changes_by_shift = {
        change["shift_id"]: (change["before"], change["after"]) for change in solve_data["changes"]
    }
    assert changes_by_shift == {
        "restaurant:lunch_station_2:2026-12-11": ("Noah V.", "Hanna N."),
        "restaurant:evening_station_fri_sat:2026-12-11": ("Noah V.", "External – book"),
    }
