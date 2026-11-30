"""Staged CP-SAT solve: SG-1 to SG-5, the FR-7 infeasibility core, locked
shifts for re-planning and the stored manager rules (D-9, D-19, D-20, D-21,
D-35)."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from datetime import time as time_of_day
from enum import StrEnum
from typing import Any

from langsmith import traceable
from ortools.sat.python import cp_model
from pydantic import BaseModel, ConfigDict, Field

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.models import Area
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus, ShiftInstance
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, ContractType, Employee, WishKind
from shift_planner.solver.model import (
    MINUTES_PER_WEEK,
    BuiltModel,
    build_model,
    sum_or_zero,
    weekly_target_minutes,
    working_minutes,
)


class SolveStatus(StrEnum):
    optimal = "optimal"
    feasible = "feasible"
    infeasible = "infeasible"
    unknown = "unknown"


class SolveResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: SolveStatus
    rota: Rota | None
    stage_values: dict[str, int]
    runtime_s: float
    conflict_rule_ids: list[str] = Field(default_factory=list)
    conflict_assignments: list[Assignment] = Field(default_factory=list)


logger = logging.getLogger(__name__)

_OK_STATUSES = (cp_model.OPTIMAL, cp_model.FEASIBLE)
_STAGE_NAMES = ("sg1", "sg2_external", "sg2_mini_job", "sg3", "sg4", "sg5")

_SG3_EVENING_THRESHOLD = time_of_day(20, 0)  # SG-3: a shift is unpopular if it ends after 20:00


def _is_unpopular_shift(shift: ShiftInstance) -> bool:
    """SG-3: a weekend shift, or one ending after 20:00 (including past midnight)."""
    if shift.on_date.weekday() >= 5:
        return True
    if shift.ends_at.date() > shift.on_date:
        return True
    return shift.ends_at.time() > _SG3_EVENING_THRESHOLD


def _shifts_overlap(a: ShiftInstance, b: ShiftInstance) -> bool:
    return a.starts_at < b.ends_at and b.starts_at < a.ends_at


def _sorted_rule_ids(rule_ids: set[str]) -> list[str]:
    return sorted(rule_ids, key=lambda r: int(r.split("-")[1]))


def _build_rota(
    built: BuiltModel,
    values: Mapping[cp_model.IntVar, int],
    scope_id: str,
    week_start: date,
) -> Rota:
    assignments: list[Assignment] = []
    for shift in built.shifts:
        assigned_employee_ids = sorted(
            employee.id
            for employee in built.employees
            if (employee.id, shift.id) in built.x and values[built.x[(employee.id, shift.id)]] == 1
        )
        for employee_id in assigned_employee_ids:
            assignments.append(Assignment(shift_id=shift.id, employee_id=employee_id))
        for _ in range(values[built.ext[shift.id]]):
            assignments.append(Assignment(shift_id=shift.id, employee_id=None))

    return Rota(
        scope_id=scope_id,
        week_start=week_start,
        assignments=assignments,
        status=RotaStatus.proposed,
        version=1,
    )


def _infeasibility_core(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None,
    fixed_assignments: list[Assignment] | None,
    locked_shift_ids: set[str] | None,
    manager_rules: list[ManagerRule] | None,
    time_limit_s: float,
    random_seed: int,
) -> tuple[list[str], list[Assignment]]:
    """FR-7 phase 2: a pure feasibility model with one assumption literal per
    rule group and per fixed assignment, mapped back from the CP-SAT core.

    Only reached once phase 1 (sg1) is infeasible with structurally valid
    fixed assignments (D-20); num_workers = 1 because CP-SAT computes
    assumption cores single-threaded only. Locked shifts (FR-22, D-21) are
    passed through unchanged so phase 2 sees the same locks as phase 1.
    """
    built = build_model(
        config,
        scope_id,
        week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        fixed_assignments=fixed_assignments,
        locked_shift_ids=locked_shift_ids,
        manager_rules=manager_rules,
        assumption_mode=True,
    )
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(0.0, time_limit_s)
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = random_seed
    status = solver.solve(built.model)

    if status != cp_model.INFEASIBLE:
        return [], []

    core_indices = set(solver.sufficient_assumptions_for_infeasibility())
    rule_ids = {
        name for name, literal in built.rule_literals.items() if literal.index in core_indices
    }
    conflict_assignments = [
        assignment for assignment, literal in built.fixed_literals if literal.index in core_indices
    ]
    return _sorted_rule_ids(rule_ids), conflict_assignments


def _solve_week(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    fixed_assignments: list[Assignment] | None = None,
    locked_shift_ids: set[str] | None = None,
    manager_rules: list[ManagerRule] | None = None,
    time_limit_s: float = 30.0,
    num_workers: int = 8,
    random_seed: int = 0,
) -> SolveResult:
    start_time = time.monotonic()
    built = build_model(
        config,
        scope_id,
        week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        fixed_assignments=fixed_assignments,
        locked_shift_ids=locked_shift_ids,
        manager_rules=manager_rules,
    )

    if built.fixed_assignment_conflicts:
        conflict_rule_ids = _sorted_rule_ids({rule for _, rule in built.fixed_assignment_conflicts})
        conflict_assignments = [a for a, _ in built.fixed_assignment_conflicts]
        return SolveResult(
            status=SolveStatus.infeasible,
            rota=None,
            stage_values={},
            runtime_s=time.monotonic() - start_time,
            conflict_rule_ids=conflict_rule_ids,
            conflict_assignments=conflict_assignments,
        )

    model = built.model
    labour_law = config.labour_law

    permanent = [
        e
        for e in built.employees
        if e.contract_type in (ContractType.full_time, ContractType.part_time)
    ]
    mini_jobbers = [e for e in built.employees if e.contract_type == ContractType.mini_job]

    minus_terms = []
    plus_terms = []
    for employee in permanent:
        target = weekly_target_minutes(employee, absences, week_start)
        assert target is not None
        eligible = built.eligible_shifts_by_employee.get(employee.id, [])
        worked_terms = [
            working_minutes(s, labour_law) * built.x[(employee.id, s.id)] for s in eligible
        ]
        worked_expr = sum_or_zero(model, worked_terms)

        minus_var = model.new_int_var(0, target, f"minus[{employee.id}]")
        plus_var = model.new_int_var(0, max(0, MINUTES_PER_WEEK - target), f"plus[{employee.id}]")
        model.add(minus_var >= target - worked_expr)
        model.add(plus_var >= worked_expr - target)
        minus_terms.append(10 * minus_var)
        plus_terms.append(plus_var)

    sg1_expr = sum_or_zero(model, minus_terms + plus_terms)

    sg2_external_terms = [
        working_minutes(shift, labour_law) * built.ext[shift.id] for shift in built.shifts
    ]
    sg2_external_expr = sum_or_zero(model, sg2_external_terms)

    sg2_mini_job_terms = [
        working_minutes(s, labour_law) * built.x[(employee.id, s.id)]
        for employee in mini_jobbers
        for s in built.eligible_shifts_by_employee.get(employee.id, [])
    ]
    sg2_mini_job_expr = sum_or_zero(model, sg2_mini_job_terms)

    # SG-3: fair spread of unpopular (weekend/evening) shifts per (area, contract_type) group.
    sg3_groups: dict[tuple[Area, ContractType], list[Employee]] = defaultdict(list)
    sg3_unpopular_by_employee: dict[str, list[ShiftInstance]] = {}
    for employee in built.employees:
        unpopular = [
            s
            for s in built.eligible_shifts_by_employee.get(employee.id, [])
            if _is_unpopular_shift(s)
        ]
        if not unpopular:
            continue
        sg3_unpopular_by_employee[employee.id] = unpopular
        sg3_groups[(employee.area, employee.contract_type)].append(employee)

    sg3_terms = []
    for group_index, members in enumerate(sg3_groups.values()):
        counts = [
            sum_or_zero(
                model,
                [built.x[(employee.id, s.id)] for s in sg3_unpopular_by_employee[employee.id]],
            )
            for employee in members
        ]
        max_count = max(len(sg3_unpopular_by_employee[employee.id]) for employee in members)
        upper = model.new_int_var(0, max_count, f"sg3_upper[{group_index}]")
        lower = model.new_int_var(0, max_count, f"sg3_lower[{group_index}]")
        for count in counts:
            model.add(upper >= count)
            model.add(lower <= count)
        sg3_terms.append(upper - lower)
    sg3_expr = sum_or_zero(model, sg3_terms)

    # SG-4: unmet day-off wishes in the week.
    week_end = week_start + timedelta(days=6)
    sg4_terms = []
    for employee in built.employees:
        eligible_by_date: dict[date, list[ShiftInstance]] = defaultdict(list)
        for s in built.eligible_shifts_by_employee.get(employee.id, []):
            eligible_by_date[s.on_date].append(s)
        for wish in employee.wishes:
            if wish.kind != WishKind.day_off or not (week_start <= wish.on_date <= week_end):
                continue
            day_shifts = eligible_by_date.get(wish.on_date, [])
            if not day_shifts:
                continue
            not_met = model.new_bool_var(f"sg4_not_met[{employee.id},{wish.on_date}]")
            for s in day_shifts:
                model.add(not_met >= built.x[(employee.id, s.id)])
            sg4_terms.append(not_met)
    sg4_expr = sum_or_zero(model, sg4_terms)

    # SG-5: minutes a split shift's later part ends after the earliest-ending overlapping shift.
    shifts_by_venue_area_date: dict[tuple[str, Area, date], list[ShiftInstance]] = defaultdict(list)
    for s in built.shifts:
        shifts_by_venue_area_date[(s.venue_id, s.area, s.on_date)].append(s)

    sg5_terms = []
    for employee in built.employees:
        by_date: dict[date, list[ShiftInstance]] = defaultdict(list)
        for s in built.eligible_shifts_by_employee.get(employee.id, []):
            by_date[s.on_date].append(s)
        for day_shifts in by_date.values():
            for i, s1 in enumerate(day_shifts):
                for s2 in day_shifts[i + 1 :]:
                    earlier, later = (s1, s2) if s1.starts_at <= s2.starts_at else (s2, s1)
                    if later.starts_at < earlier.ends_at:
                        continue
                    candidates = shifts_by_venue_area_date[
                        (later.venue_id, later.area, later.on_date)
                    ]
                    reference_end = min(t.ends_at for t in candidates if _shifts_overlap(t, later))
                    penalty_min = round((later.ends_at - reference_end).total_seconds() / 60)
                    if penalty_min == 0:
                        continue
                    y = model.new_bool_var(f"sg5[{employee.id},{earlier.id},{later.id}]")
                    model.add(
                        y
                        >= built.x[(employee.id, earlier.id)] + built.x[(employee.id, later.id)] - 1
                    )
                    sg5_terms.append(penalty_min * y)
    sg5_expr = sum_or_zero(model, sg5_terms)

    stage_exprs = {
        "sg1": sg1_expr,
        "sg2_external": sg2_external_expr,
        "sg2_mini_job": sg2_mini_job_expr,
        "sg3": sg3_expr,
        "sg4": sg4_expr,
        "sg5": sg5_expr,
    }

    all_vars = list(built.x.values()) + list(built.ext.values())
    stage_values: dict[str, int] = {}
    best_values: dict[cp_model.IntVar, int] | None = None
    all_optimal = True

    for index, name in enumerate(_STAGE_NAMES):
        expr = stage_exprs[name]
        remaining_budget = max(0.0, time_limit_s - (time.monotonic() - start_time))
        stage_time_limit = remaining_budget / (len(_STAGE_NAMES) - index)

        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = stage_time_limit
        solver.parameters.num_search_workers = num_workers
        solver.parameters.random_seed = random_seed

        model.minimize(expr)
        model.clear_hints()
        if best_values is not None:
            for var, value in best_values.items():
                model.add_hint(var, value)

        status = solver.solve(model)

        if status == cp_model.INFEASIBLE:
            if name == "sg1":
                remaining_budget = max(0.0, time_limit_s - (time.monotonic() - start_time))
                conflict_rule_ids, conflict_assignments = _infeasibility_core(
                    config,
                    scope_id,
                    week_start,
                    employees=employees,
                    absences=absences,
                    events=events,
                    previous_work_end=previous_work_end,
                    fixed_assignments=fixed_assignments,
                    locked_shift_ids=locked_shift_ids,
                    manager_rules=manager_rules,
                    time_limit_s=remaining_budget,
                    random_seed=random_seed,
                )
                return SolveResult(
                    status=SolveStatus.infeasible,
                    rota=None,
                    stage_values={},
                    runtime_s=time.monotonic() - start_time,
                    conflict_rule_ids=conflict_rule_ids,
                    conflict_assignments=conflict_assignments,
                )
            break

        if status not in _OK_STATUSES:
            if name == "sg1":
                return SolveResult(
                    status=SolveStatus.unknown,
                    rota=None,
                    stage_values={},
                    runtime_s=time.monotonic() - start_time,
                )
            break

        stage_values[name] = round(solver.value(expr))
        best_values = {var: solver.value(var) for var in all_vars}
        if status != cp_model.OPTIMAL:
            all_optimal = False
        if index < len(_STAGE_NAMES) - 1:
            model.add(expr <= stage_values[name])

    assert best_values is not None

    final_status = (
        SolveStatus.optimal
        if all_optimal and len(stage_values) == len(_STAGE_NAMES)
        else SolveStatus.feasible
    )
    rota = _build_rota(built, best_values, scope_id, week_start)

    return SolveResult(
        status=final_status,
        rota=rota,
        stage_values=stage_values,
        runtime_s=time.monotonic() - start_time,
    )


def _trace_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    fixed_assignments = inputs.get("fixed_assignments")
    locked_shift_ids = inputs.get("locked_shift_ids")
    manager_rules = inputs.get("manager_rules")
    return {
        "scope_id": inputs["scope_id"],
        "week_start": inputs["week_start"].isoformat(),
        "employees": len(inputs["employees"]),
        "absences": len(inputs["absences"]),
        "events": len(inputs["events"]),
        "fixed_assignments": len(fixed_assignments) if fixed_assignments is not None else 0,
        "locked_shift_ids": len(locked_shift_ids) if locked_shift_ids is not None else 0,
        "manager_rules": len(manager_rules) if manager_rules is not None else 0,
        "time_limit_s": inputs["time_limit_s"],
        "num_workers": inputs["num_workers"],
        "random_seed": inputs["random_seed"],
    }


def _trace_outputs(output: Any) -> dict[str, Any]:
    rota = output.rota
    return {
        "status": output.status.value,
        "runtime_s": round(output.runtime_s, 3),
        "stage_values": output.stage_values,
        "conflict_rule_ids": output.conflict_rule_ids,
        "assignments": len(rota.assignments) if rota is not None else 0,
    }


def _log_solve_result(
    scope_id: str,
    week_start: date,
    fixed_assignments: list[Assignment] | None,
    result: SolveResult,
) -> None:
    iso_year, iso_week, _ = week_start.isocalendar()
    week = f"{iso_year}-W{iso_week:02d}"
    objective = (
        ",".join(f"{name}:{value}" for name, value in result.stage_values.items())
        if result.stage_values
        else "-"
    )
    fixed = len(fixed_assignments) if fixed_assignments is not None else 0
    conflicts = ",".join(result.conflict_rule_ids) if result.conflict_rule_ids else "-"
    logger.info(
        "solve_week scope=%s week=%s status=%s runtime_s=%.3f objective=%s fixed=%d conflicts=%s",
        scope_id,
        week,
        result.status.value,
        result.runtime_s,
        objective,
        fixed,
        conflicts,
    )


@traceable(
    run_type="chain",
    name="cp_sat_solve",
    process_inputs=_trace_inputs,
    process_outputs=_trace_outputs,
)
def solve_week(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    fixed_assignments: list[Assignment] | None = None,
    locked_shift_ids: set[str] | None = None,
    manager_rules: list[ManagerRule] | None = None,
    time_limit_s: float = 30.0,
    num_workers: int = 8,
    random_seed: int = 0,
) -> SolveResult:
    result = _solve_week(
        config=config,
        scope_id=scope_id,
        week_start=week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        fixed_assignments=fixed_assignments,
        locked_shift_ids=locked_shift_ids,
        manager_rules=manager_rules,
        time_limit_s=time_limit_s,
        num_workers=num_workers,
        random_seed=random_seed,
    )
    _log_solve_result(scope_id, week_start, fixed_assignments, result)
    return result
