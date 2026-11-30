"""Greedy baseline planner for evaluation (FR-9, EV-2, D-39).

Fills the slots of each shift in order of shift start, permanent staff
with the most missing hours first, then mini-jobbers, external last
(D-39). The independent checker is the gate for every trial assignment,
so the baseline is legal by construction (NFR-10); only the planning
strategy -- not the legality -- differs from the CP-SAT solver.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime

from shift_planner.checker import check_rota
from shift_planner.checker.working_time import working_minutes
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, ContractType, Employee
from shift_planner.solver import weekly_target_minutes

_PARTIAL_ROTA_RULE_IDS = {"HR-1", "HR-5"}


def plan_greedy(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    manager_rules: list[ManagerRule] | None = None,
) -> Rota:
    scope = next(s for s in config.planning_scopes if s.id == scope_id)
    shifts = build_shift_instances(config, scope_id, week_start, events)

    scoped = [e for e in employees if e.area in scope.areas]
    permanent = [
        e for e in scoped if e.contract_type in (ContractType.full_time, ContractType.part_time)
    ]
    mini_jobbers = [e for e in scoped if e.contract_type == ContractType.mini_job]

    target: dict[str, int] = {}
    for employee in permanent:
        employee_target = weekly_target_minutes(employee, absences, week_start)
        assert employee_target is not None
        target[employee.id] = employee_target

    planned: dict[str, int] = {e.id: 0 for e in scoped}
    assignments: list[Assignment] = []

    for shift in shifts:
        for slot_index in range(shift.headcount):
            required = shift.requires_qualification if slot_index == 0 else None
            order = [
                *sorted(permanent, key=lambda e: -(target[e.id] - planned[e.id])),
                *mini_jobbers,
            ]

            chosen: Employee | None = None
            for candidate in order:
                if any(
                    a.shift_id == shift.id and a.employee_id == candidate.id for a in assignments
                ):
                    continue
                if required is not None and required not in candidate.qualifications:
                    continue

                trial = Rota(
                    scope_id=scope_id,
                    week_start=week_start,
                    assignments=[
                        *assignments,
                        Assignment(shift_id=shift.id, employee_id=candidate.id),
                    ],
                    status=RotaStatus.proposed,
                    version=1,
                )
                violations = check_rota(
                    trial,
                    config=config,
                    employees=employees,
                    absences=absences,
                    events=events,
                    previous_work_end=previous_work_end,
                    manager_rules=manager_rules,
                )
                if all(v.rule_id in _PARTIAL_ROTA_RULE_IDS for v in violations):
                    chosen = candidate
                    break

            if chosen is None:
                assignments.append(Assignment(shift_id=shift.id, employee_id=None))
            else:
                assignments.append(Assignment(shift_id=shift.id, employee_id=chosen.id))
                planned[chosen.id] += working_minutes(shift, config.labour_law)

    return Rota(
        scope_id=scope_id,
        week_start=week_start,
        assignments=assignments,
        status=RotaStatus.proposed,
        version=1,
    )
