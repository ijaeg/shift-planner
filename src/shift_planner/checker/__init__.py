"""Independent rule checker; must not import solver code (FR-8, NFR-10)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from shift_planner.checker.manager_rules import check_hr10
from shift_planner.checker.structural import (
    check_hr1,
    check_hr2,
    check_hr3,
    check_hr4,
    check_hr5,
    check_hr6,
    check_hr11,
)
from shift_planner.checker.violations import Violation
from shift_planner.checker.working_time import check_hr7, check_hr8, check_hr9
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.planning import Event, Rota
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, Employee


def _rule_sort_key(rule_id: str) -> tuple[str, int]:
    """Sort "HR-2" before "HR-11": split off the trailing number and compare it
    numerically, not as a string."""
    prefix, _, number = rule_id.rpartition("-")
    return (prefix, int(number))


def check_rota(
    rota: Rota,
    *,
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    manager_rules: list[ManagerRule] | None = None,
) -> list[Violation]:
    shifts = build_shift_instances(config, rota.scope_id, rota.week_start, events)
    shifts_by_id = {shift.id: shift for shift in shifts}
    employees_by_id = {employee.id: employee for employee in employees}

    violations: list[Violation] = [
        *check_hr1(rota, shifts_by_id),
        *check_hr2(rota, shifts_by_id, employees_by_id),
        *check_hr3(rota, shifts_by_id, employees_by_id, absences),
        *check_hr4(rota, shifts_by_id, employees_by_id),
        *check_hr5(rota, shifts_by_id, employees_by_id),
        *check_hr6(rota, shifts_by_id, employees_by_id, config),
        *check_hr7(rota, shifts_by_id, config.labour_law),
        *check_hr8(rota, shifts_by_id, config.labour_law, previous_work_end),
        *check_hr9(rota, shifts_by_id, employees_by_id, config.labour_law),
        *check_hr10(rota, shifts_by_id, manager_rules or []),
        *check_hr11(rota, shifts_by_id),
    ]

    return sorted(
        violations,
        key=lambda violation: (
            *_rule_sort_key(violation.rule_id),
            violation.shift_id or "",
            violation.employee_id or "",
        ),
    )


__all__ = [
    "Violation",
    "check_rota",
]
