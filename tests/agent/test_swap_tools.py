"""check_swap and find_swap_partners through the agent (FR-2, FR-3, S-6, AC-6.1-AC-6.4,
D-42, D-43): the published rota of week 50/2026, three-venue config, Service scope."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from shift_planner.agent import AgentContext, ScriptedModel, build_agent
from shift_planner.agent import swap_tools as swap_module
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.agent.pending import PendingChange, PendingChangeKind, pending_lookup
from shift_planner.agent.prompt import render_system_prompt
from shift_planner.agent.proposals import propose_week
from shift_planner.domain.planning import Assignment, Rota, RotaStatus
from shift_planner.solver.replan import ShiftChange

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday
NEXT_WEEK_START = date(2026, 12, 14)
WEEK_ARGS = {"iso_year": 2026, "iso_week": 50}

MON_LUNCH_1 = "restaurant:lunch_station_1:2026-12-07"
MON_EVENING = "restaurant:evening_station_mon_wed:2026-12-07"
FRI_LUNCH_2 = "restaurant:lunch_station_2:2026-12-11"
FRI_LUNCH_3 = "restaurant:lunch_station_3:2026-12-11"
FRI_EVENING = "restaurant:evening_station_fri_sat:2026-12-11"

FELIX_ANNA = {
    **WEEK_ARGS,
    "employee_a": "service-06",
    "days_a": ["mon"],
    "employee_b": "service-07",
    "days_b": ["fri"],
}
FELIX_EMMA = {
    **WEEK_ARGS,
    "employee_a": "service-06",
    "days_a": ["mon"],
    "employee_b": "service-13",
    "days_b": ["mon"],
}


# --- setup helpers ---------------------------------------------------------------


def _first_proposal(context: AgentContext) -> PendingChange:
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


def _published_context(
    make_context: Callable[..., AgentContext], created: list[PendingChange]
) -> AgentContext:
    context = make_context("service", on_pending=created.append)
    _publish(context, _first_proposal(context).rota)
    return context


def _hours(report: dict) -> list[tuple[Any, ...]]:
    return [
        (
            effect["pseudonym"],
            effect["planned_before_min"],
            effect["planned_after_min"],
            effect["target_min"],
            effect["earnings_before_eur"],
            effect["earnings_after_eur"],
            effect["weekly_cap_eur"],
        )
        for effect in report["hour_effects"]
    ]


def _changes(report: dict) -> list[tuple[str, str, str]]:
    return [(change["shift_id"], change["before"], change["after"]) for change in report["changes"]]


# --- check_swap: refused inputs ----------------------------------------------------


def test_check_swap_without_published_rota_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    data = _run_tool(make_context("service"), "check_swap", FELIX_ANNA)
    assert data == {"error": "week 50/2026 has no published rota; a swap needs one"}


def test_check_swap_with_an_open_proposal_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    created: list[PendingChange] = []
    context = _published_context(make_context, created)
    open_proposal = _first_proposal(context)
    context = replace(context, pending_for=pending_lookup({WEEK_START: open_proposal}, []))

    data = _run_tool(context, "check_swap", FELIX_ANNA)

    assert data == {
        "error": "week 50/2026 has an open proposal; the manager confirms or rejects it "
        "in the app first"
    }
    assert created == []


def test_check_swap_unknown_employee_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = _published_context(make_context, [])
    data = _run_tool(context, "check_swap", {**FELIX_ANNA, "employee_b": "kitchen-01"})
    assert data == {"error": "unknown employee id 'kitchen-01' in planning scope 'service'"}


def test_check_swap_day_without_shift_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = _published_context(make_context, [])
    data = _run_tool(context, "check_swap", {**FELIX_ANNA, "days_b": ["mon"]})
    assert data == {"error": "Anna E. (service-07) has no shift on mon in published v1"}


# --- check_swap: allowed and refused swaps -------------------------------------------


def test_check_swap_allowed_becomes_a_swap_proposal_the_store_accepts(
    make_context: Callable[..., AgentContext],
) -> None:
    created: list[PendingChange] = []
    context = _published_context(make_context, created)

    data = _run_tool(context, "check_swap", FELIX_ANNA)

    assert (data["allowed"], data["published_version"], data["proposed_version"]) == (True, 1, 2)
    assert [line["shift_id"] for line in data["given_by_a"]] == [MON_LUNCH_1]
    assert [line["shift_id"] for line in data["given_by_b"]] == [FRI_LUNCH_3]
    assert data["new_violations"] == data["existing_violations"] == []
    assert data["boundary_employees"] == []
    assert _hours(data) == [
        ("Felix S.", 2640, 2520, 2635, None, None, None),
        ("Anna E.", 930, 1050, 928, None, None, None),
    ]
    assert _changes(data) == [
        (MON_LUNCH_1, "Felix S.", "Anna E."),
        (FRI_LUNCH_3, "Anna E.", "Felix S."),
    ]
    assert data["note"] == swap_module.SWAP_ALLOWED_NOTE

    [pending] = created
    assert pending.kind == PendingChangeKind.swap
    assert (pending.solve_status, pending.base_version, pending.rota.version) == (None, 1, 2)
    assert pending.changes == [
        ShiftChange(shift_id=MON_LUNCH_1, removed=["service-06"], added=["service-07"]),
        ShiftChange(shift_id=FRI_LUNCH_3, removed=["service-07"], added=["service-06"]),
    ]
    assert context.rota_store.versions("service", WEEK_START) == [1]

    # AC-6.3: the rota changes only after confirmation, and the store accepts the swap.
    _publish(context, pending.rota)
    assert context.rota_store.versions("service", WEEK_START) == [1, 2]
    latest = context.rota_store.latest("service", WEEK_START)
    assert latest is not None
    assert Assignment(shift_id=MON_LUNCH_1, employee_id="service-07") in latest.assignments


def test_check_swap_refused_names_the_rule_and_proposes_nothing(
    make_context: Callable[..., AgentContext],
) -> None:
    created: list[PendingChange] = []
    context = _published_context(make_context, created)

    data = _run_tool(context, "check_swap", FELIX_EMMA)

    assert (data["allowed"], data["proposed_version"]) == (False, None)
    assert [
        (v["rule_id"], v["employee_id"], v["pseudonym"], v["shift"]["shift_id"], v["message"])
        for v in data["new_violations"]
    ] == [
        (
            "HR-8",
            "service-06",
            "Felix S.",
            MON_EVENING,
            "employee 'service-06' daily working time 11 h 00 min, maximum 10 h 00 min",
        )
    ]
    assert data["existing_violations"] == []
    assert _hours(data) == [
        ("Felix S.", 2640, 2670, 2635, None, None, None),
        ("Emma Z.", 330, 300, None, 76.45, 69.5, 139.15),
    ]
    assert data["note"] == swap_module.SWAP_REFUSED_NOTE
    assert created == []


def test_check_swap_takeover_with_an_empty_side(
    make_context: Callable[..., AgentContext],
) -> None:
    created: list[PendingChange] = []
    context = _published_context(make_context, created)

    data = _run_tool(
        context,
        "check_swap",
        {
            **WEEK_ARGS,
            "employee_a": "service-13",
            "days_a": ["mon"],
            "employee_b": "service-08",
            "days_b": [],
        },
    )

    assert data["allowed"] is True
    assert data["given_by_b"] == []
    assert _changes(data) == [(MON_EVENING, "Emma Z.", "Tom M.")]
    assert _hours(data)[0] == ("Emma Z.", 330, 0, None, 76.45, 0.0, 139.15)
    [pending] = created
    assert pending.changes == [
        ShiftChange(shift_id=MON_EVENING, removed=["service-13"], added=["service-08"])
    ]


def test_check_swap_day_moves_both_parts_of_a_split_shift(
    make_context: Callable[..., AgentContext],
) -> None:
    context = _published_context(make_context, [])

    data = _run_tool(
        context,
        "check_swap",
        {
            **WEEK_ARGS,
            "employee_a": "service-04",
            "days_a": ["fri"],
            "employee_b": "service-07",
            "days_b": ["tue"],
        },
    )

    assert [line["shift_id"] for line in data["given_by_a"]] == [FRI_LUNCH_2, FRI_EVENING]
    assert data["allowed"] is False
    assert [v["rule_id"] for v in data["new_violations"]] == ["HR-7", "HR-8", "HR-11"]


def test_check_swap_passes_the_week_inputs_and_the_following_week(
    make_context: Callable[..., AgentContext], monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _published_context(make_context, [])
    captured: list[dict[str, Any]] = []
    real_check_swap = swap_module.check_swap

    def spy(*args: Any, **kwargs: Any) -> Any:
        captured.append(kwargs)
        return real_check_swap(*args, **kwargs)

    monkeypatch.setattr(swap_module, "check_swap", spy)
    following = Rota(
        scope_id="service",
        week_start=NEXT_WEEK_START,
        assignments=[
            Assignment(shift_id="restaurant:lunch_station_1:2026-12-14", employee_id="service-06"),
            Assignment(shift_id="restaurant:lunch_station_2:2026-12-14", employee_id=None),
        ],
        status=RotaStatus.published,
        version=1,
    )
    real_latest = context.rota_store.latest

    _run_tool(context, "check_swap", FELIX_ANNA)
    monkeypatch.setattr(
        context.rota_store,
        "latest",
        lambda scope_id, week_start: (
            following if week_start == NEXT_WEEK_START else real_latest(scope_id, week_start)
        ),
    )
    data = _run_tool(context, "check_swap", FELIX_ANNA)

    without, with_following = captured
    assert without["following_week_employee_ids"] is None
    assert with_following["following_week_employee_ids"] == {"service-06"}
    inputs = context.load_inputs(WEEK_START)
    assert with_following["manager_rules"] == inputs.manager_rules
    assert with_following["previous_work_end"] is None  # week 49 is not published
    assert data["allowed"] is True


# --- find_swap_partners ------------------------------------------------------------


def test_find_swap_partners_without_published_rota_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    data = _run_tool(
        make_context("service"),
        "find_swap_partners",
        {**WEEK_ARGS, "employee_id": "service-04", "weekday": "fri"},
    )
    assert data == {"error": "week 50/2026 has no published rota; a swap needs one"}


def test_find_swap_partners_lists_partners_per_shift_of_the_day(
    make_context: Callable[..., AgentContext],
) -> None:
    created: list[PendingChange] = []
    context = _published_context(make_context, created)

    data = _run_tool(
        context,
        "find_swap_partners",
        {**WEEK_ARGS, "employee_id": "service-04", "weekday": "fri"},
    )

    assert (data["published_version"], data["employee_id"], data["pseudonym"]) == (
        1,
        "service-04",
        "Noah V.",
    )
    assert [item["shift"]["shift_id"] for item in data["shifts"]] == [FRI_LUNCH_2, FRI_EVENING]
    first = data["shifts"][0]["partners"][0]
    assert (first["employee_id"], first["pseudonym"], first["group"], first["reason"]) == (
        "service-07",
        "Anna E.",
        "permanent",
        "part-time, 0:02 h above weekly target",
    )
    assert first["can_take_over"] is False
    assert [line["shift_id"] for line in first["return_shifts"]] == [FRI_LUNCH_3]
    assert data["note"] == swap_module.PARTNERS_NOTE
    assert created == []


def test_find_swap_partners_day_without_shift_is_an_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = _published_context(make_context, [])
    data = _run_tool(
        context,
        "find_swap_partners",
        {**WEEK_ARGS, "employee_id": "service-07", "weekday": "mon"},
    )
    assert data == {"error": "Anna E. (service-07) has no shift on mon in published v1"}


# --- system prompt -----------------------------------------------------------------


def test_system_prompt_has_the_swap_rules(make_context: Callable[..., AgentContext]) -> None:
    prompt = render_system_prompt(make_context("service"))
    assert "Staff agree swaps among themselves; the manager only enters them." in prompt
    assert "call check_swap with both employee ids and the weekdays" in prompt
    assert "Call find_swap_partners only if someone has no partner" in prompt
    assert "They are offers only: the manager asks the people, and you never contact staff." in (
        prompt
    )
