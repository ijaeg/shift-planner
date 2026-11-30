"""Explanations of a rota from planning data, the solver's eligibility filter and the
independent checker (S-3, S-4, AC-3.1, AC-3.2, AC-4.1, AC-4.4, D-37).

No model guesses: every reason is a checker violation. To find out why a person is
not on a shift, the person is put on the shift for a trial (in an external slot if
there is one, otherwise in place of an assigned person) and the checker runs on the
trial rota; the violations that the trial adds for that person are the reasons, with
the actual and required values of the checker's messages. A trial without new
violations means the rules allow the person on the shift and the solver chose
differently by its soft goals (SG-1 to SG-5).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict

from shift_planner.checker import Violation, check_rota
from shift_planner.checker.working_time import working_minutes
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus, ShiftInstance
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, ContractType, Employee, WishKind
from shift_planner.solver.model import build_model, weekly_target_minutes
from shift_planner.solver.solve import _is_unpopular_shift

EXTERNAL_LABEL = "External – book"
_DAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class ShiftLine(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shift_id: str
    day: str
    venue: str
    time_range: str
    role: str


class RuleReason(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str
    message: str


class PersonCheck(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    pseudonym: str
    allowed: bool
    reasons: list[RuleReason]


class ShiftExplanation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shift: ShiftLine
    headcount: int
    assigned: list[str]
    external_slots: int
    others: list[PersonCheck]


class WishCheck(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    on_date: date
    met: bool
    shifts: list[ShiftLine]
    alternatives: list[str]


class EmployeeExplanation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    pseudonym: str
    contract_type: ContractType
    shifts: list[ShiftLine]
    planned_min: int
    target_min: int | None
    difference_min: int | None
    allowed_open_shifts: list[ShiftLine]
    blocked_shifts_by_rule: dict[str, int]
    day_off_wishes: list[WishCheck]
    weekend_evening_shifts: int | None
    group_min: int | None
    group_max: int | None


class ConflictDetail(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str
    employee_id: str
    pseudonym: str
    shift: ShiftLine | None
    message: str


def shift_line(shift: ShiftInstance, config: PlanningConfig) -> ShiftLine:
    venue_names = {venue.id: venue.name for venue in config.venues}
    return ShiftLine(
        shift_id=shift.id,
        day=f"{_DAY_ABBR[shift.on_date.weekday()]} {shift.on_date.strftime('%d.%m.')}",
        venue=venue_names[shift.venue_id],
        time_range=(
            f"{shift.starts_at.time().strftime('%H:%M')}–{shift.ends_at.time().strftime('%H:%M')}"
        ),
        role=shift.role.replace("_", " "),
    )


def _rule_order(rule_id: str) -> tuple[str, int]:
    prefix, _, number = rule_id.rpartition("-")
    return (prefix, int(number))


class RotaExplainer:
    """Explains one rota of one planning scope against the current planning data."""

    def __init__(
        self,
        rota: Rota,
        *,
        config: PlanningConfig,
        employees: list[Employee],
        absences: list[Absence],
        events: list[Event],
        previous_work_end: Mapping[str, datetime] | None = None,
        manager_rules: list[ManagerRule] | None = None,
    ) -> None:
        self.rota = rota
        self.config = config
        self.absences = absences
        self.events = events
        self.previous_work_end = previous_work_end
        self.manager_rules = manager_rules or []
        scope = next(s for s in config.planning_scopes if s.id == rota.scope_id)
        self.employees = employees
        self.scope_employees = [e for e in employees if e.area in scope.areas]
        self.employees_by_id = {e.id: e for e in employees}
        self.shifts = build_shift_instances(config, rota.scope_id, rota.week_start, events)
        self.shifts_by_id = {s.id: s for s in self.shifts}
        self.baseline = set(self._check(rota))

    def _check(self, rota: Rota) -> list[Violation]:
        return check_rota(
            rota,
            config=self.config,
            employees=self.employees,
            absences=self.absences,
            events=self.events,
            previous_work_end=self.previous_work_end,
            manager_rules=self.manager_rules,
        )

    def _pseudonym(self, employee_id: str | None) -> str:
        if employee_id is None:
            return EXTERNAL_LABEL
        return self.employees_by_id[employee_id].pseudonym

    def _shift(self, shift_id: str) -> ShiftInstance:
        shift = self.shifts_by_id.get(shift_id)
        if shift is None:
            iso_year, iso_week, _ = self.rota.week_start.isocalendar()
            raise PlanningDataError(f"unknown shift id {shift_id!r} in week {iso_week}/{iso_year}")
        return shift

    def _employee(self, employee_id: str) -> Employee:
        employee = next((e for e in self.scope_employees if e.id == employee_id), None)
        if employee is None:
            raise PlanningDataError(
                f"unknown employee id {employee_id!r} in planning scope {self.rota.scope_id!r}"
            )
        return employee

    def assigned_ids(self, shift_id: str) -> list[str | None]:
        return [a.employee_id for a in self.rota.assignments if a.shift_id == shift_id]

    def reasons(
        self, shift_id: str, employee_id: str, *, replace: str | None = None
    ) -> list[RuleReason]:
        """Rules the trial assignment of employee_id to shift_id breaks: in place of
        `replace` if given, otherwise in an external slot, otherwise in place of the
        first assigned person."""
        assignments = list(self.rota.assignments)
        indices = [i for i, a in enumerate(assignments) if a.shift_id == shift_id]
        if replace is not None:
            candidates = [i for i in indices if assignments[i].employee_id == replace]
        else:
            candidates = [i for i in indices if assignments[i].employee_id is None] or indices
        if not candidates:
            raise PlanningDataError(f"shift {shift_id!r} has no slot in the rota")
        assignments[candidates[0]] = Assignment(shift_id=shift_id, employee_id=employee_id)
        trial = self.rota.model_copy(update={"assignments": assignments})

        reasons: list[RuleReason] = []
        for violation in self._check(trial):
            if violation in self.baseline:
                continue
            own = violation.employee_id == employee_id
            slot = violation.employee_id is None and violation.shift_id == shift_id
            if not (own or slot):
                continue
            reason = RuleReason(rule_id=violation.rule_id, message=violation.message)
            if reason not in reasons:
                reasons.append(reason)
        return reasons

    def explain_shift(self, shift_id: str) -> ShiftExplanation:
        """Who works a shift, and for every qualified person of its area who does not,
        whether the rules allow them on it and, if not, which rules rule them out."""
        shift = self._shift(shift_id)
        assigned = self.assigned_ids(shift_id)
        others = [
            employee
            for employee in self.scope_employees
            if employee.area == shift.area
            and shift.role in employee.qualifications
            and employee.id not in assigned
        ]
        checks: list[PersonCheck] = []
        for employee in others:
            reasons = self.reasons(shift_id, employee.id)
            checks.append(
                PersonCheck(
                    employee_id=employee.id,
                    pseudonym=employee.pseudonym,
                    allowed=not reasons,
                    reasons=reasons,
                )
            )
        return ShiftExplanation(
            shift=shift_line(shift, self.config),
            headcount=shift.headcount,
            assigned=[self._pseudonym(e) for e in assigned if e is not None],
            external_slots=sum(1 for e in assigned if e is None),
            others=checks,
        )

    def explain_employee(self, employee_id: str) -> EmployeeExplanation:
        """A person's week: shifts, working time against the SG-1 target, the shifts of
        their area and roles they do not work with the rules that rule them out, their
        day-off wishes (AC-3.2) and their weekend and evening shifts against the spread
        of comparable staff (SG-3)."""
        employee = self._employee(employee_id)
        own = sorted(
            {
                self.shifts_by_id[a.shift_id]
                for a in self.rota.assignments
                if a.employee_id == employee_id and a.shift_id in self.shifts_by_id
            },
            key=lambda s: (s.starts_at, s.id),
        )
        own_ids = {s.id for s in own}
        planned = sum(working_minutes(s, self.config.labour_law) for s in own)
        target = weekly_target_minutes(employee, self.absences, self.rota.week_start)

        allowed_open: list[ShiftLine] = []
        blocked: dict[str, int] = defaultdict(int)
        for shift in self.shifts:
            if shift.id in own_ids or shift.area != employee.area:
                continue
            if shift.role not in employee.qualifications:
                continue
            reasons = self.reasons(shift.id, employee_id)
            if not reasons:
                allowed_open.append(shift_line(shift, self.config))
            else:
                first = min((r.rule_id for r in reasons), key=_rule_order)
                blocked[first] += 1

        wishes: list[WishCheck] = []
        week_end = self.rota.week_start + timedelta(days=6)
        for wish in sorted(employee.wishes, key=lambda w: w.on_date):
            if wish.kind != WishKind.day_off:
                continue
            if not (self.rota.week_start <= wish.on_date <= week_end):
                continue
            day_shifts = [s for s in own if s.on_date == wish.on_date]
            alternatives: list[str] = []
            for shift in day_shifts:
                for other in self.scope_employees:
                    if other.id == employee_id or other.area != shift.area:
                        continue
                    if shift.role not in other.qualifications:
                        continue
                    if other.id in self.assigned_ids(shift.id):
                        continue
                    if other.pseudonym in alternatives:
                        continue
                    if not self.reasons(shift.id, other.id, replace=employee_id):
                        alternatives.append(other.pseudonym)
            wishes.append(
                WishCheck(
                    on_date=wish.on_date,
                    met=not day_shifts,
                    shifts=[shift_line(s, self.config) for s in day_shifts],
                    alternatives=alternatives,
                )
            )

        count, group_min, group_max = self._weekend_evening_spread(employee)
        return EmployeeExplanation(
            employee_id=employee.id,
            pseudonym=employee.pseudonym,
            contract_type=employee.contract_type,
            shifts=[shift_line(s, self.config) for s in own],
            planned_min=planned,
            target_min=target,
            difference_min=None if target is None else planned - target,
            allowed_open_shifts=allowed_open,
            blocked_shifts_by_rule=dict(sorted(blocked.items(), key=lambda i: _rule_order(i[0]))),
            day_off_wishes=wishes,
            weekend_evening_shifts=count,
            group_min=group_min,
            group_max=group_max,
        )

    def _weekend_evening_spread(
        self, employee: Employee
    ) -> tuple[int | None, int | None, int | None]:
        """SG-3: the person's weekend and evening shifts and the smallest and largest
        count among comparable staff (same area and contract type) who are eligible
        for at least one such shift; all None if the person is not eligible."""
        built = build_model(
            self.config,
            self.rota.scope_id,
            self.rota.week_start,
            employees=self.employees,
            absences=self.absences,
            events=self.events,
            manager_rules=self.manager_rules,
        )
        counts: dict[str, int] = {}
        for member in self.scope_employees:
            if (member.area, member.contract_type) != (employee.area, employee.contract_type):
                continue
            eligible = built.eligible_shifts_by_employee.get(member.id, [])
            if not any(_is_unpopular_shift(s) for s in eligible):
                continue
            counts[member.id] = len(
                {
                    a.shift_id
                    for a in self.rota.assignments
                    if a.employee_id == member.id
                    and a.shift_id in self.shifts_by_id
                    and _is_unpopular_shift(self.shifts_by_id[a.shift_id])
                }
            )
        if employee.id not in counts:
            return None, None, None
        return counts[employee.id], min(counts.values()), max(counts.values())


def conflict_details(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    conflict_assignments: list[Assignment],
    *,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    manager_rules: list[ManagerRule] | None = None,
) -> list[ConflictDetail]:
    """AC-4.4: the checker's violations of the people in an infeasibility core, with
    actual and required values. The checker runs on a rota with only the conflicting
    assignments and every other slot external."""
    shifts = build_shift_instances(config, scope_id, week_start, events)
    shifts_by_id = {shift.id: shift for shift in shifts}
    employees_by_id = {employee.id: employee for employee in employees}
    assignments: list[Assignment] = []
    for shift in shifts:
        fixed = [
            a.employee_id
            for a in conflict_assignments
            if a.shift_id == shift.id and a.employee_id is not None
        ][: shift.headcount]
        assignments.extend(Assignment(shift_id=shift.id, employee_id=e) for e in fixed)
        assignments.extend(
            Assignment(shift_id=shift.id, employee_id=None)
            for _ in range(shift.headcount - len(fixed))
        )
    rota = Rota(
        scope_id=scope_id,
        week_start=week_start,
        assignments=assignments,
        status=RotaStatus.proposed,
        version=1,
    )
    conflict_ids = {a.employee_id for a in conflict_assignments if a.employee_id is not None}
    details: list[ConflictDetail] = []
    for violation in check_rota(
        rota,
        config=config,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        manager_rules=manager_rules,
    ):
        if violation.employee_id not in conflict_ids:
            continue
        violation_shift = shifts_by_id.get(violation.shift_id or "")
        details.append(
            ConflictDetail(
                rule_id=violation.rule_id,
                employee_id=violation.employee_id,
                pseudonym=employees_by_id[violation.employee_id].pseudonym,
                shift=None if violation_shift is None else shift_line(violation_shift, config),
                message=violation.message,
            )
        )
    return details


__all__ = [
    "EXTERNAL_LABEL",
    "ConflictDetail",
    "EmployeeExplanation",
    "PersonCheck",
    "RotaExplainer",
    "RuleReason",
    "ShiftExplanation",
    "ShiftLine",
    "WishCheck",
    "conflict_details",
    "shift_line",
]
