"""Staged CP-SAT solve: SG-1, SG-2 external, SG-2 mini-job (FR-6, D-9, D-19)."""

from __future__ import annotations

import time
from collections.abc import Mapping
from datetime import date, datetime
from enum import StrEnum

from ortools.sat.python import cp_model
from pydantic import BaseModel, ConfigDict

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus
from shift_planner.domain.staff import Absence, ContractType, Employee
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


_OK_STATUSES = (cp_model.OPTIMAL, cp_model.FEASIBLE)
_STAGE_NAMES = ("sg1", "sg2_external", "sg2_mini_job")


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


def solve_week(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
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

    stage_exprs = {
        "sg1": sg1_expr,
        "sg2_external": sg2_external_expr,
        "sg2_mini_job": sg2_mini_job_expr,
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
                return SolveResult(
                    status=SolveStatus.infeasible,
                    rota=None,
                    stage_values={},
                    runtime_s=time.monotonic() - start_time,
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
