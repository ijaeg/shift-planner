"""CP-SAT model: hard rules HR-1 to HR-11 (FR-6, D-19, D-35).

Own implementation of working time, eligibility and weekly targets; must
not import anything from shift_planner.checker (AGENTS.md rule 2, FR-20),
verified by tests/test_invariants.py. All limits come from
config.labour_law (LabourLawProfile); no hard-coded values here.

Fixed assignments (solver input, FR-7, D-20) pin one employee to one slot
of a shift. A fixed pair with no assignment variable is reported with the
hard rule that rules it out (HR-2, HR-3, HR-4, HR-6 or HR-10) instead of
being solved. In assumption mode (FR-7 phase 2), every constraint of a
modelled rule group (HR-1, HR-5, HR-7, HR-8, HR-9, HR-10, HR-11) also
carries that group's assumption literal, and every fixed pair carries its
own literal, so a CP-SAT infeasibility core can be mapped back to rule
groups and fixed assignments.

Manager rules (HR-10, S-5, D-35): only_venues and not_on_weekdays filter
eligibility like HR-2 and HR-3, so a fixed pair they rule out is reported
instead of being solved. no_split_shift allows at most one shift starting
on the same date and is the only HR-10 constraint, guarded by the HR-10
literal. Several rules of one person combine (venues intersect, weekdays
add up); rules for employees outside the scope are ignored.

Locked shifts (re-planning input, FR-22, D-21) forbid every assignment
variable of that shift except the fixed pairs on it; the external
placeholder is left free so HR-1 alone keeps the model feasible. These
constraints carry no assumption literal: on their own they can never cause
infeasibility.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from fractions import Fraction

from ortools.sat.python import cp_model

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.models import Area, LabourLawProfile, Weekday
from shift_planner.domain.planning import Assignment, Event, ShiftInstance
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Absence, ContractType, Employee

_WEEKDAYS_BY_INDEX = list(Weekday)
MINUTES_PER_WEEK = 7 * 24 * 60

RULE_GROUPS = ("HR-1", "HR-5", "HR-7", "HR-8", "HR-9", "HR-10", "HR-11")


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
class _EmployeeRules:
    """The manager rules of one person, combined (HR-10, D-35)."""

    venues: frozenset[str] | None
    weekdays: frozenset[Weekday]
    no_split_shift: bool

    def allows(self, shift: ShiftInstance) -> bool:
        if self.venues is not None and shift.venue_id not in self.venues:
            return False
        return _weekday(shift.on_date) not in self.weekdays


_NO_RULES = _EmployeeRules(None, frozenset(), False)


def _rules_by_employee(manager_rules: list[ManagerRule]) -> dict[str, _EmployeeRules]:
    """Venues intersect over all only_venues rules, weekdays add up (D-35)."""
    result: dict[str, _EmployeeRules] = {}
    for rule in manager_rules:
        current = result.get(rule.employee_id, _NO_RULES)
        venues = current.venues
        weekdays = current.weekdays
        no_split_shift = current.no_split_shift
        if rule.kind == ManagerRuleKind.only_venues:
            rule_venues = frozenset(rule.venue_ids)
            venues = rule_venues if venues is None else venues & rule_venues
        elif rule.kind == ManagerRuleKind.not_on_weekdays:
            weekdays = weekdays | frozenset(rule.weekdays)
        else:
            no_split_shift = True
        result[rule.employee_id] = _EmployeeRules(venues, weekdays, no_split_shift)
    return result


def _fixed_assignment_rule(
    employee: Employee,
    shift: ShiftInstance,
    employee_absences: list[Absence],
    lead_role: str,
    excluded_roles: set[str],
    employee_rules: _EmployeeRules,
) -> str:
    """The hard rule that rules out a fixed pair with no assignment variable.

    Mirrors the eligibility filter order in build_model exactly (step 3,
    FR-7): area, qualification, venue, weekday, absence, lead exclusion,
    manager rules.
    """
    if employee.area != shift.area:
        if employee.area == Area.service and shift.area == Area.dishwashing:
            return "HR-4"
        return "HR-2"
    if shift.role not in employee.qualifications:
        return "HR-2"
    if shift.venue_id not in employee.allowed_venues:
        return "HR-2"
    if _weekday(shift.on_date) not in employee.available_weekdays:
        return "HR-3"
    if any(a.start_date <= shift.on_date <= a.end_date for a in employee_absences):
        return "HR-3"
    if lead_role in employee.qualifications and shift.role in excluded_roles:
        return "HR-6"
    if not employee_rules.allows(shift):
        return "HR-10"
    raise AssertionError(f"fixed pair ({employee.id!r}, {shift.id!r}) has no ruling-out rule")


def _validate_locked_shift_ids(locked_shift_ids: set[str], shifts: list[ShiftInstance]) -> None:
    shift_ids = {s.id for s in shifts}
    unknown = sorted(locked_shift_ids - shift_ids)
    if unknown:
        raise PlanningDataError(
            "\n".join(
                f"locked shift id {shift_id!r} is not a shift of this week/scope"
                for shift_id in unknown
            )
        )


def _validate_fixed_assignments(
    fixed_assignments: list[Assignment],
    shifts: list[ShiftInstance],
    employees: list[Employee],
) -> None:
    shift_ids = {s.id for s in shifts}
    employee_ids = {e.id for e in employees}
    seen: set[tuple[str, str | None]] = set()
    problems: list[str] = []
    for assignment in fixed_assignments:
        if assignment.shift_id not in shift_ids:
            problems.append(f"fixed assignment: unknown shift id {assignment.shift_id!r}")
        if assignment.employee_id is None:
            problems.append("fixed assignment: employee_id must not be None")
        elif assignment.employee_id not in employee_ids:
            problems.append(f"fixed assignment: unknown employee id {assignment.employee_id!r}")
        pair = (assignment.shift_id, assignment.employee_id)
        if pair in seen:
            problems.append(f"fixed assignment: duplicate pair {pair!r}")
        seen.add(pair)
    if problems:
        raise PlanningDataError("\n".join(problems))


@dataclass(frozen=True)
class BuiltModel:
    model: cp_model.CpModel
    shifts: list[ShiftInstance]
    employees: list[Employee]
    x: dict[tuple[str, str], cp_model.IntVar]
    ext: dict[str, cp_model.IntVar]
    eligible_shifts_by_employee: dict[str, list[ShiftInstance]]
    fixed_assignment_conflicts: list[tuple[Assignment, str]]
    rule_literals: dict[str, cp_model.IntVar]
    fixed_literals: list[tuple[Assignment, cp_model.IntVar]]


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
    fixed_assignments: list[Assignment] | None = None,
    locked_shift_ids: set[str] | None = None,
    manager_rules: list[ManagerRule] | None = None,
    assumption_mode: bool = False,
) -> BuiltModel:
    scope = next(s for s in config.planning_scopes if s.id == scope_id)
    shifts = build_shift_instances(config, scope_id, week_start, events)
    labour_law = config.labour_law
    fixed = fixed_assignments or []
    _validate_fixed_assignments(fixed, shifts, employees)
    locked = locked_shift_ids or set()
    _validate_locked_shift_ids(locked, shifts)
    rules_by_employee = _rules_by_employee(manager_rules or [])

    scoped_employees = [e for e in employees if e.area in scope.areas]
    employees_by_id = {e.id: e for e in employees}
    shifts_by_id = {s.id: s for s in shifts}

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
        employee_rules = rules_by_employee.get(employee.id, _NO_RULES)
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
            if not employee_rules.allows(shift):
                continue
            var = model.new_bool_var(f"x[{employee.id},{shift.id}]")
            x[(employee.id, shift.id)] = var
            eligible_shifts_by_employee[employee.id].append(shift)

    # Locked shifts (re-planning input, FR-22, D-21): forbid every assignment
    # that is not a fixed pair, without an assumption literal (HR-1 alone
    # never fails because the external placeholder is left free).
    fixed_pairs = {(assignment.employee_id, assignment.shift_id) for assignment in fixed}
    for shift_id in locked:
        for employee in scoped_employees:
            key = (employee.id, shift_id)
            if key in x and key not in fixed_pairs:
                model.add(x[key] == 0)

    ext: dict[str, cp_model.IntVar] = {
        shift.id: model.new_int_var(0, shift.headcount, f"ext[{shift.id}]") for shift in shifts
    }

    rule_literals: dict[str, cp_model.IntVar] = {}
    if assumption_mode:
        rule_literals = {name: model.new_bool_var(f"rule[{name}]") for name in RULE_GROUPS}

    def _guard(ct: cp_model.Constraint, rule_id: str) -> cp_model.Constraint:
        literal = rule_literals.get(rule_id)
        if literal is not None:
            ct.only_enforce_if(literal)
        return ct

    # Fixed assignments (FR-7, D-20): structural conflicts (step 3) rule out
    # solving entirely; otherwise x == 1, guarded by its own literal in
    # assumption mode.
    fixed_assignment_conflicts: list[tuple[Assignment, str]] = []
    for assignment in fixed:
        if (assignment.employee_id, assignment.shift_id) in x:
            continue
        assert assignment.employee_id is not None
        employee = employees_by_id[assignment.employee_id]
        shift = shifts_by_id[assignment.shift_id]
        rule = _fixed_assignment_rule(
            employee,
            shift,
            absences_by_employee.get(employee.id, []),
            lead_role,
            excluded_roles,
            rules_by_employee.get(employee.id, _NO_RULES),
        )
        fixed_assignment_conflicts.append((assignment, rule))

    fixed_literals: list[tuple[Assignment, cp_model.IntVar]] = []
    if not fixed_assignment_conflicts:
        for assignment in fixed:
            assert assignment.employee_id is not None
            key = (assignment.employee_id, assignment.shift_id)
            ct = model.add(x[key] == 1)
            if assumption_mode:
                literal = model.new_bool_var(
                    f"fixed[{assignment.employee_id},{assignment.shift_id}]"
                )
                ct.only_enforce_if(literal)
                fixed_literals.append((assignment, literal))

    # HR-1: demand per shift exactly covered by employees plus external.
    for shift in shifts:
        assigned = [x[(e.id, shift.id)] for e in scoped_employees if (e.id, shift.id) in x]
        _guard(model.add(sum(assigned) + ext[shift.id] == shift.headcount), "HR-1")

    # HR-5: a required qualification is held by at least one assignee (or external, D-16).
    for shift in shifts:
        if shift.requires_qualification is None:
            continue
        holders = [
            x[(e.id, shift.id)]
            for e in scoped_employees
            if (e.id, shift.id) in x and shift.requires_qualification in e.qualifications
        ]
        _guard(model.add(sum(holders) + ext[shift.id] >= 1), "HR-5")

    for employee in scoped_employees:
        eligible = eligible_shifts_by_employee.get(employee.id, [])

        # HR-11: at most one shift per person and overlapping time slot.
        for i, s1 in enumerate(eligible):
            for s2 in eligible[i + 1 :]:
                if s1.starts_at < s2.ends_at and s2.starts_at < s1.ends_at:
                    _guard(
                        model.add(x[(employee.id, s1.id)] + x[(employee.id, s2.id)] <= 1),
                        "HR-11",
                    )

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
                        _guard(
                            model.add(
                                x[(employee.id, earlier.id)] + x[(employee.id, later.id)] <= 1
                            ),
                            "HR-7",
                        )
                    if labour_law.split_span_includes_break:
                        span_min = round((later.ends_at - earlier.starts_at).total_seconds() / 60)
                        if span_min > labour_law.split_span_max_min:
                            _guard(
                                model.add(
                                    x[(employee.id, earlier.id)] + x[(employee.id, later.id)] <= 1
                                ),
                                "HR-7",
                            )

            if not labour_law.split_span_includes_break and len(day_shifts) >= 2:
                multi = model.new_bool_var(f"multi[{employee.id},{day_shifts[0].on_date}]")
                day_vars = [x[(employee.id, s.id)] for s in day_shifts]
                model.add(sum(day_vars) <= 1).only_enforce_if(multi.Not())
                model.add(sum(day_vars) >= 2).only_enforce_if(multi)
                span_ct = model.add(
                    sum(working_minutes(s, labour_law) * x[(employee.id, s.id)] for s in day_shifts)
                    <= labour_law.split_span_max_min
                )
                span_ct.only_enforce_if(multi)
                _guard(span_ct, "HR-7")

        # HR-10 no_split_shift: at most one shift starting on the same date.
        if rules_by_employee.get(employee.id, _NO_RULES).no_split_shift:
            for day_shifts in by_date.values():
                if len(day_shifts) < 2:
                    continue
                _guard(
                    model.add(sum(x[(employee.id, s.id)] for s in day_shifts) <= 1),
                    "HR-10",
                )

        # HR-8 daily maximum: rolling 24h window from each eligible shift's start.
        for shift in eligible:
            window_end = shift.starts_at + timedelta(hours=24)
            window_terms = [
                working_minutes(t, labour_law) * x[(employee.id, t.id)]
                for t in eligible
                if shift.starts_at <= t.starts_at < window_end
            ]
            window_ct = model.add(sum(window_terms) <= labour_law.daily_max_min)
            window_ct.only_enforce_if(x[(employee.id, shift.id)])
            _guard(window_ct, "HR-8")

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
                    _guard(
                        model.add(x[(employee.id, earlier.id)] + x[(employee.id, later.id)] <= 1),
                        "HR-8",
                    )

        prev_end = previous_work_end.get(employee.id) if previous_work_end is not None else None
        if prev_end is not None:
            for shift in eligible:
                gap_min = round((shift.starts_at - prev_end).total_seconds() / 60)
                if 0 <= gap_min < labour_law.rest_min:
                    _guard(model.add(x[(employee.id, shift.id)] == 0), "HR-8")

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
        _guard(model.add(sum_or_zero(model, terms) <= cap_cents_min), "HR-9")

    if assumption_mode:
        assumptions = list(rule_literals.values()) + [literal for _, literal in fixed_literals]
        model.add_assumptions(assumptions)

    return BuiltModel(
        model=model,
        shifts=shifts,
        employees=scoped_employees,
        x=x,
        ext=ext,
        eligible_shifts_by_employee=dict(eligible_shifts_by_employee),
        fixed_assignment_conflicts=fixed_assignment_conflicts,
        rule_literals=rule_literals,
        fixed_literals=fixed_literals,
    )
