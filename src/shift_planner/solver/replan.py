"""Re-planning from a published rota with fixed assignments (FR-22, D-21).

Must not import anything from shift_planner.checker (AGENTS.md rule 2),
verified by tests/test_invariants.py.

Re-planning never duplicates the solver's eligibility logic: the invalid
pairs of the published rota are read from build_model's
fixed_assignment_conflicts (FR-7, D-20), and the actual re-solve goes
through solve_week with fixed_assignments and locked_shift_ids (D-21), so
every hard rule is checked in exactly one place.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus, ShiftInstance
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, Employee
from shift_planner.solver.model import build_model
from shift_planner.solver.solve import SolveResult, solve_week


class ShiftChange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shift_id: str
    removed: list[str | None]
    added: list[str | None]


class ReplanResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    solve_result: SolveResult
    affected_shift_ids: list[str]
    changes: list[ShiftChange]
    affected_employee_ids: list[str]


def _ordered_diff(
    old: Counter[str | None],
    new: Counter[str | None],
    employee_order: Mapping[str, int],
    unknown_rank: int,
) -> tuple[list[str | None], list[str | None]]:
    """Multiset difference old -> new, ordered by `employee_order`, None last."""
    keys: list[str | None] = []
    seen: set[str | None] = set()
    for key in (*old, *new):
        if key not in seen:
            seen.add(key)
            keys.append(key)

    def rank(key: str | None) -> int:
        return unknown_rank + 1 if key is None else employee_order.get(key, unknown_rank)

    keys.sort(key=rank)

    removed: list[str | None] = []
    added: list[str | None] = []
    for key in keys:
        removed.extend([key] * max(0, old.get(key, 0) - new.get(key, 0)))
        added.extend([key] * max(0, new.get(key, 0) - old.get(key, 0)))
    return removed, added


@dataclass(frozen=True)
class PublishedBase:
    """What re-planning and the substitute search keep from a published rota (FR-22, D-21).

    shifts: the week's current shift instances; invalid_shift_ids: shifts with a published
    assignment that HR-2, HR-3, HR-4, HR-6 or HR-10 now rules out; overfull_shift_ids:
    shifts with more published assignments than their current headcount; kept: the
    published internal assignments on current shifts that are still valid and not on an
    overfull shift. The caller checks that the rota is published.
    """

    shifts: list[ShiftInstance]
    invalid_shift_ids: set[str]
    overfull_shift_ids: set[str]
    kept: list[Assignment]


def published_base(
    config: PlanningConfig,
    published: Rota,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    manager_rules: list[ManagerRule] | None = None,
) -> PublishedBase:
    shifts = build_shift_instances(config, published.scope_id, published.week_start, events)
    shifts_by_id = {shift.id: shift for shift in shifts}

    internal_current = [
        assignment
        for assignment in published.assignments
        if assignment.employee_id is not None and assignment.shift_id in shifts_by_id
    ]

    # Structural check only (D-21): no eligibility logic duplicated here,
    # build_model's own validation and fixed_assignment_conflicts decide which
    # published pairs are now invalid (or raise for an unknown employee).
    structural = build_model(
        config,
        published.scope_id,
        published.week_start,
        employees=employees,
        absences=absences,
        events=events,
        fixed_assignments=internal_current,
        manager_rules=manager_rules,
    )
    invalid_pairs = {
        (assignment.shift_id, assignment.employee_id)
        for assignment, _ in structural.fixed_assignment_conflicts
    }
    invalid_shift_ids = {
        assignment.shift_id for assignment, _ in structural.fixed_assignment_conflicts
    }

    published_counts = Counter(assignment.shift_id for assignment in published.assignments)
    overfull_shift_ids = {
        shift_id
        for shift_id, count in published_counts.items()
        if shift_id in shifts_by_id and count > shifts_by_id[shift_id].headcount
    }

    kept = [
        assignment
        for assignment in internal_current
        if (assignment.shift_id, assignment.employee_id) not in invalid_pairs
        and assignment.shift_id not in overfull_shift_ids
    ]
    return PublishedBase(
        shifts=shifts,
        invalid_shift_ids=invalid_shift_ids,
        overfull_shift_ids=overfull_shift_ids,
        kept=kept,
    )


def replan_week(
    config: PlanningConfig,
    published: Rota,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    accepted_assignments: list[Assignment] | None = None,
    release_shift_ids: list[str] | None = None,
    manager_rules: list[ManagerRule] | None = None,
    time_limit_s: float = 30.0,
    num_workers: int = 8,
    random_seed: int = 0,
) -> ReplanResult:
    if published.status != RotaStatus.published:
        raise PlanningDataError(
            f"replan_week requires a published rota, got status {published.status!r}"
        )

    scope_id = published.scope_id
    week_start = published.week_start
    accepted = accepted_assignments or []
    release_ids = release_shift_ids or []

    base = published_base(
        config,
        published,
        employees=employees,
        absences=absences,
        events=events,
        manager_rules=manager_rules,
    )
    current_shifts = base.shifts
    current_shift_ids = {shift.id for shift in current_shifts}

    unknown_release = [shift_id for shift_id in release_ids if shift_id not in current_shift_ids]
    if unknown_release:
        raise PlanningDataError(
            "\n".join(
                f"release_shift_ids: unknown shift id {shift_id!r}" for shift_id in unknown_release
            )
        )
    release_id_set = set(release_ids)

    published_by_shift: dict[str, list[Assignment]] = {}
    for assignment in published.assignments:
        published_by_shift.setdefault(assignment.shift_id, []).append(assignment)

    accepted_shift_ids = {assignment.shift_id for assignment in accepted}

    affected_shift_ids: list[str] = []
    for shift in current_shifts:
        published_assignments = published_by_shift.get(shift.id)
        is_new = published_assignments is None
        headcount_differs = (
            published_assignments is not None and len(published_assignments) != shift.headcount
        )
        if (
            is_new
            or headcount_differs
            or shift.id in base.invalid_shift_ids
            or shift.id in accepted_shift_ids
            or shift.id in release_id_set
        ):
            affected_shift_ids.append(shift.id)
    affected_shift_id_set = set(affected_shift_ids)

    fixed = [
        assignment for assignment in base.kept if assignment.shift_id not in release_id_set
    ] + accepted

    locked = {shift.id for shift in current_shifts if shift.id not in affected_shift_id_set}

    solve_result = solve_week(
        config,
        scope_id,
        week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        fixed_assignments=fixed,
        locked_shift_ids=locked,
        manager_rules=manager_rules,
        time_limit_s=time_limit_s,
        num_workers=num_workers,
        random_seed=random_seed,
    )

    if solve_result.rota is not None:
        rota = solve_result.rota.model_copy(
            update={"status": RotaStatus.proposed, "version": published.version + 1}
        )
        solve_result = solve_result.model_copy(update={"rota": rota})

    changes: list[ShiftChange] = []
    affected_employee_ids: list[str] = []

    if solve_result.rota is not None:
        employee_order = {employee.id: index for index, employee in enumerate(employees)}
        unknown_rank = len(employees)

        new_by_shift: dict[str, list[Assignment]] = {}
        for assignment in solve_result.rota.assignments:
            new_by_shift.setdefault(assignment.shift_id, []).append(assignment)

        seen_employee_ids: set[str] = set()

        def _record(shift_id: str) -> None:
            old_counter = Counter(a.employee_id for a in published_by_shift.get(shift_id, []))
            new_counter = Counter(a.employee_id for a in new_by_shift.get(shift_id, []))
            if old_counter == new_counter:
                return
            removed, added = _ordered_diff(old_counter, new_counter, employee_order, unknown_rank)
            changes.append(ShiftChange(shift_id=shift_id, removed=removed, added=added))
            for employee_id in (*removed, *added):
                if employee_id is not None:
                    seen_employee_ids.add(employee_id)

        for shift in current_shifts:
            _record(shift.id)

        removed_shift_ids = [
            shift_id for shift_id in published_by_shift if shift_id not in current_shift_ids
        ]
        for shift_id in removed_shift_ids:
            _record(shift_id)

        affected_employee_ids = sorted(
            seen_employee_ids, key=lambda eid: employee_order.get(eid, unknown_rank)
        )

    return ReplanResult(
        solve_result=solve_result,
        affected_shift_ids=affected_shift_ids,
        changes=changes,
        affected_employee_ids=affected_employee_ids,
    )
