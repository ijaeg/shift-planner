"""Working-time hard-rule checks HR-7 to HR-9 (FR-8, spec §5.1).

Plain Python; must not import anything from shift_planner.solver (AGENTS.md
rule 2, verified by tests/test_invariants.py). All limits come from
config.labour_law (LabourLawProfile); no hard-coded values here.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import date, datetime, timedelta

from shift_planner.checker.violations import Violation
from shift_planner.domain.models import LabourLawProfile
from shift_planner.domain.planning import Rota, ShiftInstance
from shift_planner.domain.staff import ContractType, Employee


def _format_minutes(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    return f"{hours} h {mins:02d} min"


def _format_eur(amount: float) -> str:
    return f"{amount:.2f} EUR"


def working_minutes(shift: ShiftInstance, labour_law: LabourLawProfile) -> int:
    """Shift duration minus the statutory minimum break that lies inside it (A-12).

    The break is the smallest candidate in [0] + configured break_min values
    (ascending) for which the break required by the resulting working time is
    already covered by that candidate (spec HR-8, D-18).
    """
    duration_min = round((shift.ends_at - shift.starts_at).total_seconds() / 60)
    candidates = sorted({0, *(rule.break_min for rule in labour_law.breaks)})
    for break_min in candidates:
        worked = duration_min - break_min
        required = max(
            (rule.break_min for rule in labour_law.breaks if worked > rule.worked_more_than_min),
            default=0,
        )
        if required <= break_min:
            return worked
    raise AssertionError("unreachable: the largest configured break covers its own requirement")


def _distinct_shifts_by_employee(
    rota: Rota, shifts_by_id: dict[str, ShiftInstance]
) -> dict[str, list[ShiftInstance]]:
    shift_ids_by_employee: dict[str, set[str]] = defaultdict(set)
    for assignment in rota.assignments:
        if assignment.employee_id is None or assignment.shift_id not in shifts_by_id:
            continue
        shift_ids_by_employee[assignment.employee_id].add(assignment.shift_id)

    return {
        employee_id: sorted(
            (shifts_by_id[shift_id] for shift_id in shift_ids),
            key=lambda shift: (shift.starts_at, shift.id),
        )
        for employee_id, shift_ids in shift_ids_by_employee.items()
    }


def _work_days(shifts: list[ShiftInstance]) -> list[list[ShiftInstance]]:
    by_date: dict[date, list[ShiftInstance]] = defaultdict(list)
    for shift in shifts:
        by_date[shift.on_date].append(shift)
    return [by_date[day] for day in sorted(by_date)]


def check_hr7(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    labour_law: LabourLawProfile,
) -> list[Violation]:
    violations: list[Violation] = []

    for employee_id, shifts in _distinct_shifts_by_employee(rota, shifts_by_id).items():
        for day_parts in _work_days(shifts):
            if len(day_parts) < 2:
                continue

            latest_end = day_parts[0].ends_at
            for part in day_parts[1:]:
                gap_min = round((part.starts_at - latest_end).total_seconds() / 60)
                if gap_min >= 0 and gap_min > labour_law.split_break_max_min:
                    violations.append(
                        Violation(
                            rule_id="HR-7",
                            message=(
                                f"employee {employee_id!r} split-shift gap "
                                f"{_format_minutes(gap_min)}, maximum "
                                f"{_format_minutes(labour_law.split_break_max_min)}"
                            ),
                            shift_id=part.id,
                            employee_id=employee_id,
                        )
                    )
                latest_end = max(latest_end, part.ends_at)

            if labour_law.split_span_includes_break:
                span_min = round(
                    (day_parts[-1].ends_at - day_parts[0].starts_at).total_seconds() / 60
                )
            else:
                span_min = sum(working_minutes(part, labour_law) for part in day_parts)

            if span_min > labour_law.split_span_max_min:
                violations.append(
                    Violation(
                        rule_id="HR-7",
                        message=(
                            f"employee {employee_id!r} split-shift working time "
                            f"{_format_minutes(span_min)}, maximum "
                            f"{_format_minutes(labour_law.split_span_max_min)}"
                        ),
                        shift_id=day_parts[-1].id,
                        employee_id=employee_id,
                    )
                )
    return violations


def _check_rest(
    employee_id: str,
    shifts: list[ShiftInstance],
    labour_law: LabourLawProfile,
    previous_work_end: datetime | None,
) -> list[Violation]:
    violations: list[Violation] = []
    work_days = _work_days(shifts)

    floor = labour_law.shortened_rest.rest_min if labour_law.shortened_rest else labour_law.rest_min

    rests: list[tuple[int, ShiftInstance]] = []

    first_start = work_days[0][0].starts_at
    if previous_work_end is not None and previous_work_end < first_start:
        rest_minutes = round((first_start - previous_work_end).total_seconds() / 60)
        if rest_minutes >= 0:
            rests.append((rest_minutes, work_days[0][0]))

    for earlier, later in zip(work_days, work_days[1:], strict=False):
        latest_end = max(part.ends_at for part in earlier)
        next_start = later[0].starts_at
        rest_minutes = round((next_start - latest_end).total_seconds() / 60)
        if rest_minutes >= 0:
            rests.append((rest_minutes, later[0]))

    shortened: list[tuple[int, ShiftInstance]] = []
    compensating = 0
    for rest_minutes, shift_after in rests:
        if rest_minutes < floor:
            violations.append(
                Violation(
                    rule_id="HR-8",
                    message=(
                        f"employee {employee_id!r} rest {_format_minutes(rest_minutes)}, "
                        f"requires at least {_format_minutes(floor)}"
                    ),
                    shift_id=shift_after.id,
                    employee_id=employee_id,
                )
            )
            continue
        if labour_law.shortened_rest is not None:
            if rest_minutes < labour_law.rest_min:
                shortened.append((rest_minutes, shift_after))
            if rest_minutes >= labour_law.shortened_rest.compensation_rest_min:
                compensating += 1

    if labour_law.shortened_rest is not None:
        excess = len(shortened) - compensating
        if excess > 0:
            compensation_min = labour_law.shortened_rest.compensation_rest_min
            for rest_minutes, shift_after in shortened[-excess:]:
                violations.append(
                    Violation(
                        rule_id="HR-8",
                        message=(
                            f"employee {employee_id!r} shortened rest "
                            f"{_format_minutes(rest_minutes)} requires a compensating rest of "
                            f"at least {_format_minutes(compensation_min)} in the same week"
                        ),
                        shift_id=shift_after.id,
                        employee_id=employee_id,
                    )
                )
    return violations


def check_hr8(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    labour_law: LabourLawProfile,
    previous_work_end: Mapping[str, datetime] | None = None,
) -> list[Violation]:
    violations: list[Violation] = []
    shifts_by_employee = _distinct_shifts_by_employee(rota, shifts_by_id)

    for employee_id, shifts in shifts_by_employee.items():
        for shift in shifts:
            window_end = shift.starts_at + timedelta(hours=24)
            total = sum(
                working_minutes(other, labour_law)
                for other in shifts
                if shift.starts_at <= other.starts_at < window_end
            )
            if total > labour_law.daily_max_min:
                violations.append(
                    Violation(
                        rule_id="HR-8",
                        message=(
                            f"employee {employee_id!r} daily working time "
                            f"{_format_minutes(total)}, maximum "
                            f"{_format_minutes(labour_law.daily_max_min)}"
                        ),
                        shift_id=shift.id,
                        employee_id=employee_id,
                    )
                )

        violations.extend(
            _check_rest(
                employee_id,
                shifts,
                labour_law,
                previous_work_end.get(employee_id) if previous_work_end is not None else None,
            )
        )
    return violations


def check_hr9(
    rota: Rota,
    shifts_by_id: dict[str, ShiftInstance],
    employees_by_id: dict[str, Employee],
    labour_law: LabourLawProfile,
) -> list[Violation]:
    violations: list[Violation] = []
    cap_cents_min = labour_law.mini_job_monthly_cap_eur * 100 * 12 * 60

    for employee_id, shifts in _distinct_shifts_by_employee(rota, shifts_by_id).items():
        employee = employees_by_id.get(employee_id)
        if employee is None or employee.contract_type != ContractType.mini_job:
            continue
        assert employee.hourly_wage_eur is not None
        wage_cents = round(employee.hourly_wage_eur * 100)
        minutes = sum(working_minutes(shift, labour_law) for shift in shifts)

        if minutes * wage_cents * 52 > cap_cents_min:
            earnings_eur = minutes * wage_cents / 6000
            cap_share_eur = labour_law.mini_job_monthly_cap_eur * 12 / 52
            violations.append(
                Violation(
                    rule_id="HR-9",
                    message=(
                        f"employee {employee_id!r} mini-job earnings {_format_eur(earnings_eur)} "
                        f"per week, maximum {_format_eur(cap_share_eur)}"
                    ),
                    shift_id=None,
                    employee_id=employee_id,
                )
            )
    return violations
