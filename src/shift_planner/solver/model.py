"""CP-SAT model: hard rules HR-1 to HR-9 and HR-11 (FR-6, D-19).

Own implementation of working time, eligibility and weekly targets; must
not import anything from shift_planner.checker (AGENTS.md rule 2, FR-20),
verified by tests/test_invariants.py. All limits come from
config.labour_law (LabourLawProfile); no hard-coded values here.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from fractions import Fraction

from ortools.sat.python import cp_model

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.models import LabourLawProfile, Weekday
from shift_planner.domain.planning import Event, ShiftInstance
from shift_planner.domain.staff import Absence, ContractType, Employee

_WEEKDAYS_BY_INDEX = list(Weekday)
MINUTES_PER_WEEK = 7 * 24 * 60


def working_minutes(shift: ShiftInstance, labour_law: LabourLawProfile) -> int:
    """Shift duration minus the statutory minimum break that lies inside it (A-12, D-18).

    Own implementation (FR-20): same definition as
    shift_planner.checker.working_time.working_minutes, computed separately.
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


def weekly_target_minutes(
    employee: Employee, absences: list[Absence], week_start: date
) -> int | None:
    """SG-1 weekly target: monthly contract hours pro-rated for the week.

    None for mini-jobbers (SG-1 does not apply to them, D-19). Exact
    arithmetic (Fraction) before the single rounding step.
    """
    if employee.contract_type == ContractType.mini_job:
        return None
    assert employee.contract_hours_per_month is not None

    week_dates = [week_start + timedelta(days=i) for i in range(7)]
    employee_absences = [a for a in absences if a.employee_id == employee.id]
    absence_days = sum(
        1 for day in week_dates if any(a.start_date <= day <= a.end_date for a in employee_absences)
    )

    base = Fraction(employee.contract_hours_per_month) * 60 * 12 / 52
    prorated = base * Fraction(7 - absence_days, 7)
    target = round(prorated) - employee.hour_balance_min
    return max(0, target)


def _weekday(on_date: date) -> Weekday:
    return _WEEKDAYS_BY_INDEX[on_date.weekday()]


@dataclass(frozen=True)
class BuiltModel:
    model: cp_model.CpModel
    shifts: list[ShiftInstance]
    employees: list[Employee]
    x: dict[tuple[str, str], cp_model.IntVar]
    ext: dict[str, cp_model.IntVar]
    eligible_shifts_by_employee: dict[str, list[ShiftInstance]]


def sum_or_zero(model: cp_model.CpModel, terms: list) -> cp_model.LinearExprT:
    if not terms:
        return model.new_constant(0)
    return sum(terms)


def build_model(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
) -> BuiltModel:
    scope = next(s for s in config.planning_scopes if s.id == scope_id)
    shifts = build_shift_instances(config, scope_id, week_start, events)
    labour_law = config.labour_law

    scoped_employees = [e for e in employees if e.area in scope.areas]

    absences_by_employee: dict[str, list[Absence]] = defaultdict(list)
    for absence in absences:
        absences_by_employee[absence.employee_id].append(absence)

    lead_role = config.event_staffing.lead_role
    excluded_roles = set(config.event_staffing.lead_excluded_roles)

    model = cp_model.CpModel()
    x: dict[tuple[str, str], cp_model.IntVar] = {}
    eligible_shifts_by_employee: dict[str, list[ShiftInstance]] = defaultdict(list)

    for employee in scoped_employees:
        employee_absences = absences_by_employee.get(employee.id, [])
        for shift in shifts:
            if shift.area != employee.area:
                continue
            if shift.role not in employee.qualifications:
                continue
            if shift.venue_id not in employee.allowed_venues:
                continue
            if _weekday(shift.on_date) not in employee.available_weekdays:
                continue
            if any(a.start_date <= shift.on_date <= a.end_date for a in employee_absences):
                continue
            if lead_role in employee.qualifications and shift.role in excluded_roles:
                continue
            var = model.new_bool_var(f"x[{employee.id},{shift.id}]")
            x[(employee.id, shift.id)] = var
            eligible_shifts_by_employee[employee.id].append(shift)

    ext: dict[str, cp_model.IntVar] = {
        shift.id: model.new_int_var(0, shift.headcount, f"ext[{shift.id}]") for shift in shifts
    }

    # HR-1: demand per shift exactly covered by employees plus external.
    for shift in shifts:
        assigned = [x[(e.id, shift.id)] for e in scoped_employees if (e.id, shift.id) in x]
        model.add(sum(assigned) + ext[shift.id] == shift.headcount)

    # HR-5: a required qualification is held by at least one assignee (or external, D-16).
    for shift in shifts:
        if shift.requires_qualification is None:
            continue
        holders = [
            x[(e.id, shift.id)]
            for e in scoped_employees
            if (e.id, shift.id) in x and shift.requires_qualification in e.qualifications
        ]
        model.add(sum(holders) + ext[shift.id] >= 1)

    for employee in scoped_employees:
        eligible = eligible_shifts_by_employee.get(employee.id, [])

        # HR-11: at most one shift per person and overlapping time slot.
        for i, s1 in enumerate(eligible):
            for s2 in eligible[i + 1 :]:
                if s1.starts_at < s2.ends_at and s2.starts_at < s1.ends_at:
                    model.add(x[(employee.id, s1.id)] + x[(employee.id, s2.id)] <= 1)

        # HR-7: split-shift gap and span limits, same on_date pairs.
        by_date: dict[date, list[ShiftInstance]] = defaultdict(list)
        for shift in eligible:
            by_date[shift.on_date].append(shift)
        for day_shifts in by_date.values():
            for i, s1 in enumerate(day_shifts):
                for s2 in day_shifts[i + 1 :]:
                    earlier, later = (s1, s2) if s1.starts_at <= s2.starts_at else (s2, s1)
                    gap_min = round((later.starts_at - earlier.ends_at).total_seconds() / 60)
                    if gap_min > labour_law.split_break_max_min:
                        model.add(x[(employee.id, earlier.id)] + x[(employee.id, later.id)] <= 1)
                    if labour_law.split_span_includes_break:
                        span_min = round((later.ends_at - earlier.starts_at).total_seconds() / 60)
                        if span_min > labour_law.split_span_max_min:
                            model.add(
                                x[(employee.id, earlier.id)] + x[(employee.id, later.id)] <= 1
                            )

            if not labour_law.split_span_includes_break and len(day_shifts) >= 2:
                multi = model.new_bool_var(f"multi[{employee.id},{day_shifts[0].on_date}]")
                day_vars = [x[(employee.id, s.id)] for s in day_shifts]
                model.add(sum(day_vars) <= 1).only_enforce_if(multi.Not())
                model.add(sum(day_vars) >= 2).only_enforce_if(multi)
                model.add(
                    sum(working_minutes(s, labour_law) * x[(employee.id, s.id)] for s in day_shifts)
                    <= labour_law.split_span_max_min
                ).only_enforce_if(multi)

        # HR-8 daily maximum: rolling 24h window from each eligible shift's start.
        for shift in eligible:
            window_end = shift.starts_at + timedelta(hours=24)
            window_terms = [
                working_minutes(t, labour_law) * x[(employee.id, t.id)]
                for t in eligible
                if shift.starts_at <= t.starts_at < window_end
            ]
            model.add(sum(window_terms) <= labour_law.daily_max_min).only_enforce_if(
                x[(employee.id, shift.id)]
            )

        # HR-8 rest: full rest_min only, never shortened_rest (D-19).
        for i, s1 in enumerate(eligible):
            for s2 in eligible[i + 1 :]:
                if s1.on_date == s2.on_date:
                    continue
                earlier, later = (s1, s2) if s1.starts_at <= s2.starts_at else (s2, s1)
                if later.starts_at < earlier.ends_at:
                    continue
                gap_min = round((later.starts_at - earlier.ends_at).total_seconds() / 60)
                if gap_min < labour_law.rest_min:
                    model.add(x[(employee.id, earlier.id)] + x[(employee.id, later.id)] <= 1)

        prev_end = previous_work_end.get(employee.id) if previous_work_end is not None else None
        if prev_end is not None:
            for shift in eligible:
                gap_min = round((shift.starts_at - prev_end).total_seconds() / 60)
                if 0 <= gap_min < labour_law.rest_min:
                    model.add(x[(employee.id, shift.id)] == 0)

    # HR-9: mini-job weekly earnings as the weekly share of the annual cap.
    cap_cents_min = labour_law.mini_job_monthly_cap_eur * 100 * 12 * 60
    for employee in scoped_employees:
        if employee.contract_type != ContractType.mini_job:
            continue
        assert employee.hourly_wage_eur is not None
        wage_cents = round(employee.hourly_wage_eur * 100)
        eligible = eligible_shifts_by_employee.get(employee.id, [])
        terms = [
            working_minutes(s, labour_law) * wage_cents * 52 * x[(employee.id, s.id)]
            for s in eligible
        ]
        model.add(sum_or_zero(model, terms) <= cap_cents_min)

    return BuiltModel(
        model=model,
        shifts=shifts,
        employees=scoped_employees,
        x=x,
        ext=ext,
        eligible_shifts_by_employee=dict(eligible_shifts_by_employee),
    )
