"""Structural hard-rule checks HR-1 to HR-6 and HR-11 (FR-8, spec §5.1).

Plain Python; must not import anything from shift_planner.solver (AGENTS.md
rule 2, verified by tests/test_invariants.py).
"""

from __future__ import annotations

from shift_planner.checker.violations import Violation
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.models import Area, Weekday
from shift_planner.domain.planning import Assignment, Rota, ShiftInstance
from shift_planner.domain.staff import Absence, Employee

_WEEKDAYS_BY_INDEX = list(Weekday)


def _group_by_shift(rota: Rota) -> dict[str, list[Assignment]]:
    grouped: dict[str, list[Assignment]] = {}
    for assignment in rota.assignments:
        grouped.setdefault(assignment.shift_id, []).append(assignment)
    return grouped


def check_hr1(rota: Rota, shifts_by_id: dict[str, ShiftInstance]) -> list[Violation]:
    violations: list[Violation] = []
    assignments_by_shift = _group_by_shift(rota)

    for shift_id, assignments in assignments_by_shift.items():
        if shift_id in shifts_by_id:
            continue
        for assignment in assignments:
            violations.append(
                Violation(
                    rule_id="HR-1",
                    message=f"shift {shift_id!r} is not part of the demand",
                    shift_id=shift_id,
                    employee_id=assignment.employee_id,
                )
            )

    for shift in shifts_by_id.values():
        actual = len(assignments_by_shift.get(shift.id, []))
        if actual != shift.headcount:
            violations.append(
                Violation(
                    rule_id="HR-1",
                    message=(
                        f"shift {shift.id!r} has {actual} assignment(s), requires {shift.headcount}"
                    ),
                    shift_id=shift.id,
                )
            )
    return violations


def check_hr2(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    employees_by_id: dict[str, Employee],
) -> list[Violation]:
    violations: list[Violation] = []
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        employee = employees_by_id.get(assignment.employee_id)
        if employee is None:
            violations.append(
                Violation(
                    rule_id="HR-2",
                    message=f"employee id {assignment.employee_id!r} is unknown",
                    shift_id=assignment.shift_id,
                    employee_id=assignment.employee_id,
                )
            )
            continue
        shift = shifts_by_id.get(assignment.shift_id)
        if shift is None:
            continue

        if shift.role not in employee.qualifications:
            violations.append(
                Violation(
                    rule_id="HR-2",
                    message=(
                        f"employee {employee.id!r} is not qualified for role "
                        f"{shift.role!r} of shift {shift.id!r}"
                    ),
                    shift_id=shift.id,
                    employee_id=employee.id,
                )
            )
        if shift.venue_id not in employee.allowed_venues:
            violations.append(
                Violation(
                    rule_id="HR-2",
                    message=(
                        f"employee {employee.id!r} is not allowed at venue "
                        f"{shift.venue_id!r} of shift {shift.id!r}"
                    ),
                    shift_id=shift.id,
                    employee_id=employee.id,
                )
            )
        is_hr4_case = employee.area == Area.service and shift.area == Area.dishwashing
        if employee.area != shift.area and not is_hr4_case:
            violations.append(
                Violation(
                    rule_id="HR-2",
                    message=(
                        f"employee {employee.id!r} has area {employee.area.value!r}, "
                        f"shift {shift.id!r} has area {shift.area.value!r}"
                    ),
                    shift_id=shift.id,
                    employee_id=employee.id,
                )
            )
    return violations


def check_hr3(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    employees_by_id: dict[str, Employee],
    absences: list[Absence],
) -> list[Violation]:
    violations: list[Violation] = []
    absences_by_employee: dict[str, list[Absence]] = {}
    for absence in absences:
        absences_by_employee.setdefault(absence.employee_id, []).append(absence)

    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        employee = employees_by_id.get(assignment.employee_id)
        shift = shifts_by_id.get(assignment.shift_id)
        if employee is None or shift is None:
            continue

        for absence in absences_by_employee.get(employee.id, []):
            if absence.start_date <= shift.on_date <= absence.end_date:
                violations.append(
                    Violation(
                        rule_id="HR-3",
                        message=(
                            f"employee {employee.id!r} has absence {absence.kind.value!r} "
                            f"covering {shift.on_date}, assigned to shift {shift.id!r}"
                        ),
                        shift_id=shift.id,
                        employee_id=employee.id,
                    )
                )
                break

        weekday = _WEEKDAYS_BY_INDEX[shift.on_date.weekday()]
        if weekday not in employee.available_weekdays:
            violations.append(
                Violation(
                    rule_id="HR-3",
                    message=(
                        f"employee {employee.id!r} is not available on {weekday.value!r}, "
                        f"assigned to shift {shift.id!r}"
                    ),
                    shift_id=shift.id,
                    employee_id=employee.id,
                )
            )
    return violations


def check_hr4(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    employees_by_id: dict[str, Employee],
) -> list[Violation]:
    violations: list[Violation] = []
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        employee = employees_by_id.get(assignment.employee_id)
        shift = shifts_by_id.get(assignment.shift_id)
        if employee is None or shift is None:
            continue
        if employee.area == Area.service and shift.area == Area.dishwashing:
            violations.append(
                Violation(
                    rule_id="HR-4",
                    message=(
                        f"employee {employee.id!r} of area service is assigned to "
                        f"dishwashing shift {shift.id!r}"
                    ),
                    shift_id=shift.id,
                    employee_id=employee.id,
                )
            )
    return violations


def check_hr5(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    employees_by_id: dict[str, Employee],
) -> list[Violation]:
    violations: list[Violation] = []
    assignments_by_shift = _group_by_shift(rota)

    for shift in shifts_by_id.values():
        if shift.requires_qualification is None:
            continue
        holders = assignments_by_shift.get(shift.id, [])
        satisfied = False
        for assignment in holders:
            if assignment.employee_id is None:
                satisfied = True
                break
            employee = employees_by_id.get(assignment.employee_id)
            if employee is not None and shift.requires_qualification in employee.qualifications:
                satisfied = True
                break
        if not satisfied:
            violations.append(
                Violation(
                    rule_id="HR-5",
                    message=(
                        f"shift {shift.id!r} requires qualification "
                        f"{shift.requires_qualification!r}, held by none of its assignments"
                    ),
                    shift_id=shift.id,
                )
            )
    return violations


def check_hr6(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    employees_by_id: dict[str, Employee],
    config: PlanningConfig,
) -> list[Violation]:
    violations: list[Violation] = []
    lead_role = config.event_staffing.lead_role
    excluded_roles = set(config.event_staffing.lead_excluded_roles)

    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        employee = employees_by_id.get(assignment.employee_id)
        shift = shifts_by_id.get(assignment.shift_id)
        if employee is None or shift is None:
            continue
        if lead_role in employee.qualifications and shift.role in excluded_roles:
            violations.append(
                Violation(
                    rule_id="HR-6",
                    message=(
                        f"employee {employee.id!r} is qualified for {lead_role!r} and is "
                        f"assigned to excluded role {shift.role!r} of shift {shift.id!r}"
                    ),
                    shift_id=shift.id,
                    employee_id=employee.id,
                )
            )
    return violations


def check_hr11(rota: Rota, shifts_by_id: dict[str, ShiftInstance]) -> list[Violation]:
    violations: list[Violation] = []
    assignments_by_shift = _group_by_shift(rota)

    for shift_id, assignments in assignments_by_shift.items():
        counts: dict[str, int] = {}
        for assignment in assignments:
            if assignment.employee_id is None:
                continue
            counts[assignment.employee_id] = counts.get(assignment.employee_id, 0) + 1
        for employee_id, count in counts.items():
            if count > 1:
                violations.append(
                    Violation(
                        rule_id="HR-11",
                        message=(
                            f"employee {employee_id!r} is assigned {count} times to shift "
                            f"{shift_id!r}"
                        ),
                        shift_id=shift_id,
                        employee_id=employee_id,
                    )
                )

    shift_ids_by_employee: dict[str, list[str]] = {}
    for assignment in rota.assignments:
        if assignment.employee_id is None or assignment.shift_id not in shifts_by_id:
            continue
        shift_ids_by_employee.setdefault(assignment.employee_id, []).append(assignment.shift_id)

    for employee_id, shift_ids in shift_ids_by_employee.items():
        unique_ids = sorted(set(shift_ids))
        for i, id_a in enumerate(unique_ids):
            shift_a = shifts_by_id[id_a]
            for id_b in unique_ids[i + 1 :]:
                shift_b = shifts_by_id[id_b]
                if shift_a.starts_at < shift_b.ends_at and shift_b.starts_at < shift_a.ends_at:
                    violations.append(
                        Violation(
                            rule_id="HR-11",
                            message=(
                                f"employee {employee_id!r} is assigned to overlapping "
                                f"shifts {id_a!r} and {id_b!r}"
                            ),
                            shift_id=id_b,
                            employee_id=employee_id,
                        )
                    )
    return violations
