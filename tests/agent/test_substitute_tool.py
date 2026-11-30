from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.types import Command

from shift_planner.agent import AgentContext, AgentSettings, ScriptedModel, build_agent
from shift_planner.agent import tools as tools_module
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.agent.pending import PendingChange
from shift_planner.agent.prompt import render_system_prompt
from shift_planner.agent.proposals import propose_week
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Absence, AbsenceKind
from shift_planner.memory import ManagerRuleStore

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday

LUNCH = "restaurant:lunch_station_2:2026-12-11"
EVENING = "restaurant:evening_station_fri_sat:2026-12-11"
MONDAY_EVENING = "restaurant:evening_station_mon_wed:2026-12-07"

WEEK_ARGS = {"iso_year": 2026, "iso_week": 50}
NOAH_ARGS = {
    "iso_year": 2026,
    "iso_week": 50,
    "employee_id": "service-04",
    "from_weekday": "fri",
    "to_weekday": "fri",
    "kind": "unavailable",
}


# --- setup helpers ---------------------------------------------------------------


def _publish_v1(context: AgentContext) -> None:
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


def _add_noah_absence(context: AgentContext) -> None:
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


def _run_tool(context: AgentContext, name: str, args: dict) -> dict:
    model = ScriptedModel([[{"name": name, "args": args}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    result = agent.invoke(
        {"messages": [HumanMessage("go")]},
        config={"configurable": {"thread_id": "t"}},
        context=context,
    )
    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    return json.loads(tool_messages[0].content)


def _candidates(slot: dict) -> list[tuple[str | None, str, str, str]]:
    return [
        (
            candidate["employee_id"],
            candidate["pseudonym"],
            candidate["group"],
            candidate["reason"],
        )
        for candidate in slot["candidates"]
    ]


# --- find_substitutes ------------------------------------------------------------


def test_find_substitutes_without_published_rota_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")

    data = _run_tool(context, "find_substitutes", WEEK_ARGS)

    assert data == {"error": "week 50/2026 has no published rota; call solve_week instead"}


def test_find_substitutes_lists_every_open_slot_of_the_absence(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish_v1(context)
    _add_noah_absence(context)

    data = _run_tool(context, "find_substitutes", WEEK_ARGS)

    assert data["published_version"] == 1
    assert data["note"] == tools_module.SUBSTITUTES_NOTE
    assert [slot["shift_id"] for slot in data["open_slots"]] == [LUNCH, EVENING]

    lunch, evening = data["open_slots"]
    assert (lunch["day"], lunch["venue"], lunch["time_range"], lunch["role"]) == (
        "Fri 11.12.",
        "Demo Restaurant",
        "11:30–15:00",
        "station",
    )
    assert (lunch["absent"], lunch["open_slots"]) == (["Noah V."], 1)
    assert _candidates(lunch) == [
        ("service-08", "Tom M.", "permanent", "part-time, 0:02 h above weekly target"),
        ("service-05", "Lena P.", "permanent", "full-time, 0:05 h above weekly target"),
        ("service-14", "Hanna N.", "mini_job", "mini-job, 4:30 h left under the weekly cap"),
        (None, "External – book", "external", "external staff (agency), last resort"),
    ]

    assert (evening["absent"], evening["open_slots"]) == (["Noah V."], 2)
    assert _candidates(evening) == [
        ("service-07", "Anna E.", "permanent", "part-time, 0:02 h above weekly target"),
        (None, "External – book", "external", "external staff (agency), last resort"),
    ]


def test_find_substitutes_without_absence_has_no_open_slot(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish_v1(context)

    data = _run_tool(context, "find_substitutes", WEEK_ARGS)

    assert data["open_slots"] == []
    assert data["note"] == tools_module.NO_OPEN_SLOT_NOTE


def test_find_substitutes_for_one_external_slot(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish_v1(context)

    data = _run_tool(context, "find_substitutes", {**WEEK_ARGS, "shift_id": MONDAY_EVENING})

    assert len(data["open_slots"]) == 1
    slot = data["open_slots"][0]
    assert (slot["shift_id"], slot["absent"], slot["open_slots"]) == (MONDAY_EVENING, [], 1)
    assert [candidate["employee_id"] for candidate in slot["candidates"]] == [
        "service-07",
        "service-08",
        "service-09",
        None,
    ]


def test_find_substitutes_unknown_shift_id_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish_v1(context)

    data = _run_tool(context, "find_substitutes", {**WEEK_ARGS, "shift_id": "nope"})

    assert data == {"error": "unknown shift id 'nope' for this week and scope"}


def test_find_substitutes_shift_without_open_slot_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish_v1(context)

    data = _run_tool(context, "find_substitutes", {**WEEK_ARGS, "shift_id": LUNCH})

    assert data == {"error": "shift 'restaurant:lunch_station_2:2026-12-11' has no open slot"}


# --- add_absence points at find_substitutes (D-33) -------------------------------


def test_add_absence_in_published_week_points_at_find_substitutes(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _publish_v1(context)

    model = ScriptedModel([[{"name": "add_absence", "args": NOAH_ARGS}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    config = {"configurable": {"thread_id": "absence"}}
    agent.invoke({"messages": [HumanMessage("go")]}, config=config, context=context)
    state = agent.get_state(config)
    result = agent.invoke(
        Command(resume={item.id: True for item in state.interrupts}),
        config=config,
        context=context,
    )

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    data = json.loads(tool_messages[-1].content)
    assert data["status"] == "stored"
    assert data["note"] == tools_module.STORED_PUBLISHED_ABSENCE_NOTE


# --- solve_week with accepted_substitutes (AC-2.4) -------------------------------


def test_accepted_substitutes_without_published_rota_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)

    data = _run_tool(
        context,
        "solve_week",
        {
            **WEEK_ARGS,
            "accepted_substitutes": [{"shift_id": LUNCH, "employee_id": "service-08"}],
        },
    )

    assert data == {"error": "accepted substitutes need a published rota for this week (AC-2.4)"}
    assert pending_list == []


def test_solve_week_with_accepted_substitutes_replans(
    make_context: Callable[..., AgentContext],
) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)
    _publish_v1(context)
    _add_noah_absence(context)

    data = _run_tool(
        context,
        "solve_week",
        {
            **WEEK_ARGS,
            "accepted_substitutes": [
                {"shift_id": LUNCH, "employee_id": "service-08"},
                {"shift_id": EVENING, "employee_id": "service-07"},
            ],
        },
    )

    assert data["status"] == "optimal"
    assert (data["version"], data["base_version"]) == (2, 1)
    assert (data["internal"], data["external"]) == (43, 6)
    assert {
        change["shift_id"]: (change["before"], change["after"]) for change in data["changes"]
    } == {
        LUNCH: ("Noah V.", "Tom M."),
        EVENING: ("Noah V.", "Anna E."),
    }
    assert len(pending_list) == 1


def test_solve_week_with_an_impossible_accepted_substitute_is_infeasible(
    make_context: Callable[..., AgentContext],
) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append)
    _publish_v1(context)
    _add_noah_absence(context)

    data = _run_tool(
        context,
        "solve_week",
        {
            **WEEK_ARGS,
            "accepted_substitutes": [{"shift_id": LUNCH, "employee_id": "service-04"}],
        },
    )

    assert data["status"] == "infeasible"
    assert data["conflict_rule_ids"] == ["HR-3"]
    assert data["conflict_assignments"] == [{"shift_id": LUNCH, "employee_id": "service-04"}]
    assert data["note"] == tools_module.NO_PLAN_NOTE
    assert pending_list == []


# --- S-2 end to end (D-33) -------------------------------------------------------


def test_s2_absence_then_find_substitutes_then_accepted_replan(
    make_context: Callable[..., AgentContext], fast_settings: AgentSettings
) -> None:
    pending_list: list[PendingChange] = []
    context = make_context("service", on_pending=pending_list.append, settings=fast_settings)
    _publish_v1(context)

    model = ScriptedModel(
        [
            [{"name": "add_absence", "args": NOAH_ARGS}],
            [{"name": "find_substitutes", "args": WEEK_ARGS}],
            "Ask Tom M. first.",
            [
                {
                    "name": "solve_week",
                    "args": {
                        **WEEK_ARGS,
                        "accepted_substitutes": [{"shift_id": LUNCH, "employee_id": "service-08"}],
                    },
                }
            ],
            "final",
        ]
    )
    agent = build_agent(model, fast_settings, classifier=MarkerClassifier())
    config = {"configurable": {"thread_id": "s2-substitutes"}}

    agent.invoke(
        {"messages": [HumanMessage("Noah is sick on Friday.")]}, config=config, context=context
    )
    state = agent.get_state(config)
    first = agent.invoke(
        Command(resume={item.id: True for item in state.interrupts}),
        config=config,
        context=context,
    )

    tool_messages = [m for m in first["messages"] if isinstance(m, ToolMessage)]
    assert [m.name for m in tool_messages] == ["add_absence", "find_substitutes"]
    substitutes = json.loads(tool_messages[-1].content)
    assert [slot["shift_id"] for slot in substitutes["open_slots"]] == [LUNCH, EVENING]
    assert pending_list == []

    second = agent.invoke(
        {"messages": [HumanMessage("Tom accepted the lunch shift.")]},
        config=config,
        context=context,
    )
    tool_messages = [m for m in second["messages"] if isinstance(m, ToolMessage)]
    assert tool_messages[-1].name == "solve_week"
    solve_data = json.loads(tool_messages[-1].content)
    assert solve_data["status"] == "optimal"
    assert (solve_data["version"], solve_data["base_version"]) == (2, 1)
    assert (solve_data["internal"], solve_data["external"]) == (42, 7)
    assert {
        change["shift_id"]: (change["before"], change["after"]) for change in solve_data["changes"]
    } == {
        LUNCH: ("Noah V.", "Tom M."),
        EVENING: ("Noah V.", "External – book"),
    }
    assert len(pending_list) == 1
    assert pending_list[0].base_version == 1


# --- schemas and prompt ----------------------------------------------------------


def test_solve_week_schema_has_optional_accepted_substitutes() -> None:
    fields = tools_module.solve_week_tool.tool_call_schema.model_fields
    assert set(fields) == {"iso_year", "iso_week", "accepted_substitutes"}
    assert fields["iso_year"].is_required()
    assert fields["iso_week"].is_required()
    assert not fields["accepted_substitutes"].is_required()


def test_find_substitutes_schema_has_optional_shift_id() -> None:
    fields = tools_module.find_substitutes_tool.tool_call_schema.model_fields
    assert set(fields) == {"iso_year", "iso_week", "shift_id"}
    assert not fields["shift_id"].is_required()


def test_system_prompt_describes_the_substitute_search(
    make_context: Callable[..., AgentContext],
) -> None:
    prompt = render_system_prompt(make_context("service"))

    assert "call find_substitutes" in prompt
    assert "call solve_week with accepted_substitutes" in prompt
    assert "Absences on the same day shortly before the shift are out of scope" in prompt


# --- a stored rule drops a candidate (HR-10, D-35) -------------------------------


def test_find_substitutes_drops_a_candidate_a_stored_rule_rules_out(
    make_context: Callable[..., AgentContext], db_path: Path
) -> None:
    context = make_context("service")
    _publish_v1(context)
    _add_noah_absence(context)
    ManagerRuleStore(db_path).add_rule(
        ManagerRule(
            kind=ManagerRuleKind.only_venues,
            employee_id="service-08",
            venue_ids=["bistro"],
            text="works only in the bistro",
            created_on=date(2026, 11, 30),
        ),
        config=context.config,
        employees=context.load_inputs(WEEK_START).employees,
    )

    data = _run_tool(context, "find_substitutes", {**WEEK_ARGS, "shift_id": LUNCH})

    assert len(data["open_slots"]) == 1
    assert [candidate["employee_id"] for candidate in data["open_slots"][0]["candidates"]] == [
        "service-05",
        "service-14",
        None,
    ]
