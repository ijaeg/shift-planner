from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from shift_planner.agent import AgentContext, propose_week
from shift_planner.agent import proposals as proposals_module
from shift_planner.agent.proposals import ProposalResult
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Assignment
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Absence, AbsenceKind
from shift_planner.memory import ManagerRuleStore
from shift_planner.solver.replan import ReplanResult
from shift_planner.solver.solve import SolveResult, SolveStatus
from shift_planner.store import AbsenceStore
from shift_planner.ui.grid import summarize_rota

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday
SCOPE_ID = "service"
BISTRO_MON = "bistro:bistro_station:2026-12-07"

ONLY_RESTAURANT = ManagerRule(
    kind=ManagerRuleKind.only_venues,
    employee_id="service-04",
    venue_ids=["restaurant"],
    text="works only in the restaurant",
    created_on=date(2026, 11, 30),
)


def _store_only_restaurant(context: AgentContext, db_path: Path) -> None:
    ManagerRuleStore(db_path).add_rule(
        ONLY_RESTAURANT,
        config=context.config,
        employees=context.load_inputs(WEEK_START).employees,
    )


def _infeasible() -> SolveResult:
    return SolveResult(
        status=SolveStatus.infeasible,
        rota=None,
        stage_values={},
        runtime_s=0.0,
        conflict_rule_ids=["HR-3"],
        conflict_assignments=[],
    )


def _propose(context: AgentContext) -> ProposalResult:
    inputs = context.load_inputs(WEEK_START)
    return propose_week(
        context.config,
        context.scope_id,
        WEEK_START,
        inputs=inputs,
        rota_store=context.rota_store,
        time_limit_s=context.settings.solver_time_limit_s,
        num_workers=context.settings.solver_num_workers,
        random_seed=context.settings.solver_random_seed,
    )


def test_first_proposal(make_context: Callable[..., AgentContext]) -> None:
    context = make_context(SCOPE_ID)
    result = _propose(context)

    assert result.pending is not None
    assert result.pending.rota.version == 1
    assert result.pending.base_version is None
    assert result.pending.changes == []
    assert len(result.pending.shifts) == 31
    summary = summarize_rota(result.pending.rota)
    assert (summary.slots, summary.internal, summary.external) == (49, 43, 6)
    assert context.rota_store.versions(SCOPE_ID, WEEK_START) == []


def test_replan_without_changes_after_publish(make_context: Callable[..., AgentContext]) -> None:
    context = make_context(SCOPE_ID)
    first = _propose(context)
    inputs = context.load_inputs(WEEK_START)
    context.rota_store.publish(
        first.pending.rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    second = _propose(context)
    assert second.pending.rota.version == 2
    assert second.pending.base_version == 1
    assert second.pending.changes == []


def test_replan_after_absence_has_expected_changes(
    make_context: Callable[..., AgentContext], db_path: Path
) -> None:
    context = make_context(SCOPE_ID)
    first = _propose(context)
    inputs = context.load_inputs(WEEK_START)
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

    second = _propose(context)
    assert second.pending.rota.version == 2
    assert second.pending.base_version == 1
    summary = summarize_rota(second.pending.rota)
    assert (summary.slots, summary.internal, summary.external) == (49, 42, 7)
    assert [
        (change.shift_id, change.removed, change.added) for change in second.pending.changes
    ] == [
        ("restaurant:lunch_station_2:2026-12-11", ["service-04"], ["service-14"]),
        ("restaurant:evening_station_fri_sat:2026-12-11", ["service-04"], [None]),
    ]


def test_no_plan_on_first_solve(
    monkeypatch: pytest.MonkeyPatch, make_context: Callable[..., AgentContext]
) -> None:
    context = make_context(SCOPE_ID)
    monkeypatch.setattr(proposals_module, "solve_week", lambda *args, **kwargs: _infeasible())

    result = _propose(context)
    assert result.pending is None
    assert result.solve_result.status == SolveStatus.infeasible
    assert result.solve_result.conflict_rule_ids == ["HR-3"]


def test_no_plan_on_replan(
    monkeypatch: pytest.MonkeyPatch, make_context: Callable[..., AgentContext]
) -> None:
    context = make_context(SCOPE_ID)
    first = _propose(context)
    inputs = context.load_inputs(WEEK_START)
    context.rota_store.publish(
        first.pending.rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    monkeypatch.setattr(
        proposals_module,
        "replan_week",
        lambda *args, **kwargs: ReplanResult(
            solve_result=_infeasible(),
            affected_shift_ids=[],
            changes=[],
            affected_employee_ids=[],
        ),
    )

    result = _propose(context)
    assert result.pending is None
    assert result.solve_result.conflict_rule_ids == ["HR-3"]


def test_replan_with_accepted_substitute(
    make_context: Callable[..., AgentContext], db_path: Path
) -> None:
    context = make_context(SCOPE_ID)
    first = _propose(context)
    inputs = context.load_inputs(WEEK_START)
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

    second = propose_week(
        context.config,
        context.scope_id,
        WEEK_START,
        inputs=context.load_inputs(WEEK_START),
        rota_store=context.rota_store,
        time_limit_s=context.settings.solver_time_limit_s,
        num_workers=context.settings.solver_num_workers,
        random_seed=context.settings.solver_random_seed,
        accepted_assignments=[
            Assignment(shift_id="restaurant:lunch_station_2:2026-12-11", employee_id="service-08")
        ],
    )

    assert second.pending is not None
    assert second.pending.rota.version == 2
    summary = summarize_rota(second.pending.rota)
    assert (summary.slots, summary.internal, summary.external) == (49, 42, 7)
    assert [
        (change.shift_id, change.removed, change.added) for change in second.pending.changes
    ] == [
        ("restaurant:lunch_station_2:2026-12-11", ["service-04"], ["service-08"]),
        ("restaurant:evening_station_fri_sat:2026-12-11", ["service-04"], [None]),
    ]


def test_accepted_substitute_without_published_rota_raises(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context(SCOPE_ID)
    with pytest.raises(PlanningDataError):
        propose_week(
            context.config,
            context.scope_id,
            WEEK_START,
            inputs=context.load_inputs(WEEK_START),
            rota_store=context.rota_store,
            time_limit_s=context.settings.solver_time_limit_s,
            num_workers=context.settings.solver_num_workers,
            random_seed=context.settings.solver_random_seed,
            accepted_assignments=[
                Assignment(
                    shift_id="restaurant:lunch_station_2:2026-12-11", employee_id="service-08"
                )
            ],
        )


# --- stored manager rules reach the proposal (HR-10, FR-10, D-35) ----------------


def test_first_proposal_respects_a_stored_rule(
    make_context: Callable[..., AgentContext], db_path: Path
) -> None:
    context = make_context(SCOPE_ID)
    _store_only_restaurant(context, db_path)

    result = _propose(context)

    assert result.pending is not None
    shift_ids = [
        assignment.shift_id
        for assignment in result.pending.rota.assignments
        if assignment.employee_id == "service-04"
    ]
    assert shift_ids
    assert all(shift_id.startswith("restaurant:") for shift_id in shift_ids)
    summary = summarize_rota(result.pending.rota)
    assert (summary.slots, summary.internal, summary.external) == (49, 43, 6)


def test_a_rule_stored_after_publishing_drives_the_replan(
    make_context: Callable[..., AgentContext], db_path: Path
) -> None:
    context = make_context(SCOPE_ID)
    first = _propose(context)
    assert first.pending is not None
    inputs = context.load_inputs(WEEK_START)
    context.rota_store.publish(
        first.pending.rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    _store_only_restaurant(context, db_path)
    second = _propose(context)

    assert second.pending is not None
    assert second.pending.base_version == 1
    assert [
        (change.shift_id, change.removed, change.added) for change in second.pending.changes
    ] == [(BISTRO_MON, ["service-04"], [None])]
