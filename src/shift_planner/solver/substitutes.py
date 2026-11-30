"""Substitute candidates for an open slot of a published rota (S-2, AC-2.2, D-13, D-32).

Must not import anything from shift_planner.checker (AGENTS.md rule 2), verified by
tests/test_invariants.py.

A candidate is rule-compliant if the solver finds the week feasible with the published
assignments that are still valid fixed, every other shift locked and the candidate on
the open slot. This is the same model re-planning uses after the manager reports the
acceptance (FR-22, AC-2.4), so every listed candidate can be accepted. The solver plans
stricter than the checker (it never uses the shortened rest, D-19).
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum

from ortools.sat.python import cp_model
from pydantic import BaseModel, ConfigDict

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Event, Rota, RotaStatus
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, ContractType, Employee
from shift_planner.solver.model import build_model, weekly_target_minutes, working_minutes
from shift_planner.solver.replan import published_base


class SubstituteGroup(StrEnum):
    permanent = "permanent"
    mini_job = "mini_job"
    external = "external"


class SubstituteCandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str | None
    group: SubstituteGroup
    rank_minutes: int | None
    reason: str


class SubstituteResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shift_id: str
    open_slots: int
    candidates: list[SubstituteCandidate]
    runtime_s: float


EXTERNAL_REASON = "external staff (agency), last resort"


def format_minutes(minutes: int) -> str:
    """Minutes as "H:MM h", e.g. 270 -> "4:30 h"; minutes must not be negative."""
    return f"{minutes // 60}:{minutes % 60:02d} h"


def _permanent_reason(employee: Employee, missing_min: int) -> str:
    contract = "full-time" if employee.contract_type == ContractType.full_time else "part-time"
    if missing_min > 0:
        return f"{contract}, {format_minutes(missing_min)} below weekly target"
    if missing_min < 0:
        return f"{contract}, {format_minutes(-missing_min)} above weekly target"
    return f"{contract}, on weekly target"


def find_substitutes(
    config: PlanningConfig,
    published: Rota,
    shift_id: str,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    manager_rules: list[ManagerRule] | None = None,
    time_limit_s: float = 10.0,
    random_seed: int = 0,
) -> SubstituteResult:
    start_time = time.monotonic()
    if published.status != RotaStatus.published:
        raise PlanningDataError(
            f"find_substitutes requires a published rota, got status {published.status!r}"
        )

    base = published_base(
        config,
        published,
        employees=employees,
        absences=absences,
        events=events,
        manager_rules=manager_rules,
    )
    shifts_by_id = {shift.id: shift for shift in base.shifts}
    if shift_id not in shifts_by_id:
        raise PlanningDataError(f"unknown shift id {shift_id!r} for this week and scope")
    target_shift = shifts_by_id[shift_id]

    kept_on_target = {
        assignment.employee_id for assignment in base.kept if assignment.shift_id == shift_id
    }
    open_slots = target_shift.headcount - len(kept_on_target)
    if open_slots <= 0:
        raise PlanningDataError(f"shift {shift_id!r} has no open slot")

    locked = {shift.id for shift in base.shifts if shift.id != shift_id}
    built = build_model(
        config,
        published.scope_id,
        published.week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        fixed_assignments=base.kept,
        locked_shift_ids=locked,
        manager_rules=manager_rules,
    )

    labour_law = config.labour_law
    planned_min: dict[str, int] = {}
    for assignment in base.kept:
        assert assignment.employee_id is not None
        planned_min[assignment.employee_id] = planned_min.get(
            assignment.employee_id, 0
        ) + working_minutes(shifts_by_id[assignment.shift_id], labour_law)
    weekly_cap_cents_min = labour_law.mini_job_monthly_cap_eur * 100 * 12 * 60

    permanent: list[tuple[int, int, SubstituteCandidate]] = []
    mini_jobbers: list[tuple[int, int, SubstituteCandidate]] = []
    for order, employee in enumerate(built.employees):
        key = (employee.id, shift_id)
        if key not in built.x or employee.id in kept_on_target:
            continue

        built.model.clear_assumptions()
        built.model.add_assumptions([built.x[key]])
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = time_limit_s
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = random_seed
        status = solver.solve(built.model)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            continue

        planned = planned_min.get(employee.id, 0)
        if employee.contract_type == ContractType.mini_job:
            assert employee.hourly_wage_eur is not None
            wage_cents = round(employee.hourly_wage_eur * 100)
            # HR-9 in whole cents x minutes x 52, as in build_model: minutes left under the cap.
            left_min = max(
                0, (weekly_cap_cents_min - planned * wage_cents * 52) // (wage_cents * 52)
            )
            mini_jobbers.append(
                (
                    -left_min,
                    order,
                    SubstituteCandidate(
                        employee_id=employee.id,
                        group=SubstituteGroup.mini_job,
                        rank_minutes=left_min,
                        reason=f"mini-job, {format_minutes(left_min)} left under the weekly cap",
                    ),
                )
            )
        else:
            target = weekly_target_minutes(employee, absences, published.week_start)
            assert target is not None
            missing_min = target - planned
            permanent.append(
                (
                    -missing_min,
                    order,
                    SubstituteCandidate(
                        employee_id=employee.id,
                        group=SubstituteGroup.permanent,
                        rank_minutes=missing_min,
                        reason=_permanent_reason(employee, missing_min),
                    ),
                )
            )
    built.model.clear_assumptions()

    candidates = [candidate for _, _, candidate in sorted(permanent, key=lambda t: (t[0], t[1]))]
    candidates += [
        candidate for _, _, candidate in sorted(mini_jobbers, key=lambda t: (t[0], t[1]))
    ]
    candidates.append(
        SubstituteCandidate(
            employee_id=None,
            group=SubstituteGroup.external,
            rank_minutes=None,
            reason=EXTERNAL_REASON,
        )
    )
    return SubstituteResult(
        shift_id=shift_id,
        open_slots=open_slots,
        candidates=candidates,
        runtime_s=time.monotonic() - start_time,
    )


__all__ = [
    "EXTERNAL_REASON",
    "SubstituteCandidate",
    "SubstituteGroup",
    "SubstituteResult",
    "find_substitutes",
    "format_minutes",
]
