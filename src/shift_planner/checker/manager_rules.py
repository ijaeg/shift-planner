"""Manager-rule check HR-10 (FR-8, S-5, spec §5.1, D-35).

Plain Python; must not import anything from shift_planner.solver (AGENTS.md
rule 2, verified by tests/test_invariants.py). Each rule is checked on its own,
so two only_venues rules of one person act as an intersection. A rule for a
person without an assignment in the rota produces no violation.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from shift_planner.checker.violations import Violation
from shift_planner.domain.models import Weekday
from shift_planner.domain.planning import Rota, ShiftInstance
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind

_WEEKDAYS_BY_INDEX = list(Weekday)


def check_hr10(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    manager_rules: list[ManagerRule],
) -> list[Violation]:
    shifts_by_employee: dict[str, list[ShiftInstance]] = defaultdict(list)
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        shift = shifts_by_id.get(assignment.shift_id)
        if shift is None:
            continue
        shifts_by_employee[assignment.employee_id].append(shift)

    violations: list[Violation] = []
    for rule in manager_rules:
        shifts = shifts_by_employee.get(rule.employee_id, [])

        if rule.kind == ManagerRuleKind.only_venues:
            for shift in shifts:
                if shift.venue_id in rule.venue_ids:
                    continue
                violations.append(
                    Violation(
                        rule_id="HR-10",
                        message=(
                            f"employee {rule.employee_id!r} works at venue "
                            f"{shift.venue_id!r} in shift {shift.id!r}; manager rule "
                            f"allows only {rule.venue_ids}"
                        ),
                        shift_id=shift.id,
                        employee_id=rule.employee_id,
                    )
                )
        elif rule.kind == ManagerRuleKind.not_on_weekdays:
            for shift in shifts:
                weekday = _WEEKDAYS_BY_INDEX[shift.on_date.weekday()]
                if weekday not in rule.weekdays:
                    continue
                violations.append(
                    Violation(
                        rule_id="HR-10",
                        message=(
                            f"employee {rule.employee_id!r} works on {weekday.value!r} "
                            f"in shift {shift.id!r}; manager rule excludes this weekday"
                        ),
                        shift_id=shift.id,
                        employee_id=rule.employee_id,
                    )
                )
        else:
            by_date: dict[date, list[ShiftInstance]] = defaultdict(list)
            for shift in shifts:
                by_date[shift.on_date].append(shift)
            for on_date in sorted(by_date):
                day_shifts = by_date[on_date]
                if len(day_shifts) < 2:
                    continue
                latest = max(day_shifts, key=lambda shift: (shift.starts_at, shift.id))
                violations.append(
                    Violation(
                        rule_id="HR-10",
                        message=(
                            f"employee {rule.employee_id!r} has {len(day_shifts)} shifts "
                            f"starting on {on_date}; manager rule forbids split shifts"
                        ),
                        shift_id=latest.id,
                        employee_id=rule.employee_id,
                    )
                )
    return violations


__all__ = ["check_hr10"]
