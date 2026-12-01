"""Check a staff-agreed swap against a published rota (S-6, AC-6.2, AC-6.4, FR-8, D-42).

No model guesses and no solver: the independent checker decides (AGENTS.md rule 2).
The swap is applied to the latest published rota and the checker runs on the whole
swapped rota with the current planning data. A swap is allowed only if the swapped
rota has no violation and does not break the week boundary of the rota store (D-22),
which is exactly what the store accepts when the manager confirms it (AC-6.3). The
violations the swap adds are its reasons; violations the published rota already had
and that remain are reported separately (re-plan first).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Set
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from shift_planner.checker import Violation, check_rota
from shift_planner.checker.working_time import working_minutes
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus, ShiftInstance
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, ContractType, Employee
from shift_planner.explanation.rota import ShiftLine, shift_line
from shift_planner.solver.model import weekly_target_minutes
from shift_planner.solver.replan import ShiftChange
from shift_planner.solver.substitutes import format_minutes


class SwapViolation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str
    message: str
    employee_id: str | None
    shift: ShiftLine | None


class HourEffect(BaseModel):
    """Effect of the swap on one person's week (AC-6.2): working time before and after,
    for permanent staff against the SG-1 weekly target, for mini-jobbers the earnings
    against the weekly share of the mini-job cap (HR-9)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    pseudonym: str
    contract_type: ContractType
    planned_before_min: int
    planned_after_min: int
    target_min: int | None
    difference_before_min: int | None
    difference_after_min: int | None
    earnings_before_eur: float | None
    earnings_after_eur: float | None
    weekly_cap_eur: float | None


class SwapCheck(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    allowed: bool
    employee_a: str
    employee_b: str
    given_by_a: list[ShiftLine]
    given_by_b: list[ShiftLine]
    new_violations: list[SwapViolation]
    existing_violations: list[SwapViolation]
    boundary_employee_ids: list[str]
    hour_effects: list[HourEffect]
    changes: list[ShiftChange]
    rota: Rota | None


class PartnerGroup(StrEnum):
    permanent = "permanent"
    mini_job = "mini_job"


class SwapPartner(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    pseudonym: str
    group: PartnerGroup
    rank_minutes: int
    reason: str
    can_take_over: bool
    return_shifts: list[ShiftLine]


class SwapPartnerResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    shift: ShiftLine
    partners: list[SwapPartner]


def _latest_ends(
    assignments: list[Assignment], shifts_by_id: Mapping[str, ShiftInstance]
) -> dict[str, datetime]:
    """Per employee the latest end of their shifts, external slots ignored (as D-22)."""
    result: dict[str, datetime] = {}
    for assignment in assignments:
        if assignment.employee_id is None or assignment.shift_id not in shifts_by_id:
            continue
        end = shifts_by_id[assignment.shift_id].ends_at
        current = result.get(assignment.employee_id)
        if current is None or end > current:
            result[assignment.employee_id] = end
    return result


class _SwapContext:
    """The published rota and the current planning data of one week, checked once."""

    def __init__(
        self,
        config: PlanningConfig,
        published: Rota,
        *,
        employees: list[Employee],
        absences: list[Absence],
        events: list[Event],
        previous_work_end: Mapping[str, datetime] | None,
        manager_rules: list[ManagerRule] | None,
        following_week_employee_ids: Set[str] | None,
    ) -> None:
        if published.status != RotaStatus.published:
            raise PlanningDataError(
                f"a swap needs a published rota, got status {published.status!r}"
            )
        self.config = config
        self.published = published
        self.employees = employees
        self.absences = absences
        self.events = events
        self.previous_work_end = previous_work_end
        self.manager_rules = manager_rules or []
        self.following_ids = following_week_employee_ids
        scope = next(s for s in config.planning_scopes if s.id == published.scope_id)
        self.scope_employees = [e for e in employees if e.area in scope.areas]
        self.order = {e.id: i for i, e in enumerate(employees)}
        self.shifts = build_shift_instances(
            config, published.scope_id, published.week_start, events
        )
        self.shifts_by_id = {s.id: s for s in self.shifts}
        self.baseline = self._check(published)
        self.baseline_set = set(self.baseline)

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

    def employee(self, employee_id: str) -> Employee:
        employee = next((e for e in self.scope_employees if e.id == employee_id), None)
        if employee is None:
            raise PlanningDataError(
                f"unknown employee id {employee_id!r} in planning scope {self.published.scope_id!r}"
            )
        return employee

    def shift(self, shift_id: str) -> ShiftInstance:
        shift = self.shifts_by_id.get(shift_id)
        if shift is None:
            iso_year, iso_week, _ = self.published.week_start.isocalendar()
            raise PlanningDataError(f"unknown shift id {shift_id!r} in week {iso_week}/{iso_year}")
        return shift

    def works(self, employee_id: str, shift_id: str) -> bool:
        return any(
            a.shift_id == shift_id and a.employee_id == employee_id
            for a in self.published.assignments
        )

    def own_shifts(self, employee_id: str) -> list[ShiftInstance]:
        ids = {
            a.shift_id
            for a in self.published.assignments
            if a.employee_id == employee_id and a.shift_id in self.shifts_by_id
        }
        return sorted((self.shifts_by_id[i] for i in ids), key=lambda s: (s.starts_at, s.id))

    def _validate_side(self, giver: str, taker: str, shift_ids: list[str]) -> None:
        if len(set(shift_ids)) != len(shift_ids):
            raise PlanningDataError(f"shifts given by {giver!r} contain duplicates")
        for shift_id in shift_ids:
            self.shift(shift_id)
            if not self.works(giver, shift_id):
                raise PlanningDataError(
                    f"employee {giver!r} does not work shift {shift_id!r} in the published rota"
                )
            if self.works(taker, shift_id):
                raise PlanningDataError(f"employee {taker!r} already works shift {shift_id!r}")

    def _violation(self, violation: Violation) -> SwapViolation:
        shift = self.shifts_by_id.get(violation.shift_id or "")
        return SwapViolation(
            rule_id=violation.rule_id,
            message=violation.message,
            employee_id=violation.employee_id,
            shift=None if shift is None else shift_line(shift, self.config),
        )

    def _hour_effect(
        self, employee: Employee, before: list[Assignment], after: list[Assignment]
    ) -> HourEffect:
        labour_law = self.config.labour_law

        def planned(assignments: list[Assignment]) -> int:
            ids = {
                a.shift_id
                for a in assignments
                if a.employee_id == employee.id and a.shift_id in self.shifts_by_id
            }
            return sum(working_minutes(self.shifts_by_id[i], labour_law) for i in ids)

        before_min, after_min = planned(before), planned(after)
        target = weekly_target_minutes(employee, self.absences, self.published.week_start)
        earnings_before = earnings_after = cap = None
        if employee.contract_type == ContractType.mini_job:
            assert employee.hourly_wage_eur is not None
            wage_cents = round(employee.hourly_wage_eur * 100)
            earnings_before = round(before_min * wage_cents / 6000, 2)
            earnings_after = round(after_min * wage_cents / 6000, 2)
            cap = round(labour_law.mini_job_monthly_cap_eur * 12 / 52, 2)
        return HourEffect(
            employee_id=employee.id,
            pseudonym=employee.pseudonym,
            contract_type=employee.contract_type,
            planned_before_min=before_min,
            planned_after_min=after_min,
            target_min=target,
            difference_before_min=None if target is None else before_min - target,
            difference_after_min=None if target is None else after_min - target,
            earnings_before_eur=earnings_before,
            earnings_after_eur=earnings_after,
            weekly_cap_eur=cap,
        )

    def _rank_key(self, employee_id: str | None) -> int:
        """Employee data order, the external placeholder last."""
        if employee_id is None:
            return len(self.order) + 1
        return self.order.get(employee_id, len(self.order))

    def _changes(self, after: list[Assignment]) -> list[ShiftChange]:
        changes: list[ShiftChange] = []
        for shift in self.shifts:
            old = Counter(
                a.employee_id for a in self.published.assignments if a.shift_id == shift.id
            )
            new = Counter(a.employee_id for a in after if a.shift_id == shift.id)
            if old == new:
                continue
            removed = sorted((old - new).elements(), key=self._rank_key)
            added = sorted((new - old).elements(), key=self._rank_key)
            changes.append(ShiftChange(shift_id=shift.id, removed=removed, added=added))
        return changes

    def check(
        self, employee_a: str, shifts_a: list[str], employee_b: str, shifts_b: list[str]
    ) -> SwapCheck:
        person_a = self.employee(employee_a)
        person_b = self.employee(employee_b)
        if employee_a == employee_b:
            raise PlanningDataError("a swap needs two different employees")
        if not shifts_a and not shifts_b:
            raise PlanningDataError("a swap needs at least one shift")
        self._validate_side(employee_a, employee_b, shifts_a)
        self._validate_side(employee_b, employee_a, shifts_b)

        before = list(self.published.assignments)
        after = list(before)
        for giver, taker, shift_ids in (
            (employee_a, employee_b, shifts_a),
            (employee_b, employee_a, shifts_b),
        ):
            for shift_id in shift_ids:
                index = next(
                    i
                    for i, a in enumerate(before)
                    if a.shift_id == shift_id and a.employee_id == giver
                )
                after[index] = Assignment(shift_id=shift_id, employee_id=taker)

        swapped = self.published.model_copy(
            update={
                "assignments": after,
                "status": RotaStatus.proposed,
                "version": self.published.version + 1,
            }
        )
        violations = self._check(swapped)
        new = [v for v in violations if v not in self.baseline_set]
        existing = [v for v in violations if v in self.baseline_set]

        boundary: list[str] = []
        if self.following_ids is not None:
            old_end = _latest_ends(before, self.shifts_by_id)
            new_end = _latest_ends(after, self.shifts_by_id)
            boundary = sorted(
                (
                    employee_id
                    for employee_id, end in new_end.items()
                    if employee_id in self.following_ids
                    and (employee_id not in old_end or end > old_end[employee_id])
                ),
                key=lambda e: self.order.get(e, len(self.order)),
            )

        allowed = not violations and not boundary
        return SwapCheck(
            allowed=allowed,
            employee_a=employee_a,
            employee_b=employee_b,
            given_by_a=[shift_line(self.shifts_by_id[i], self.config) for i in shifts_a],
            given_by_b=[shift_line(self.shifts_by_id[i], self.config) for i in shifts_b],
            new_violations=[self._violation(v) for v in new],
            existing_violations=[self._violation(v) for v in existing],
            boundary_employee_ids=boundary,
            hour_effects=[
                self._hour_effect(person_a, before, after),
                self._hour_effect(person_b, before, after),
            ],
            changes=self._changes(after),
            rota=swapped if allowed else None,
        )

    def _rank(self, employee: Employee) -> tuple[PartnerGroup, int, str]:
        """Group, rank minutes and reason in the order of D-32: permanent staff by the
        minutes missing to their weekly target, mini-jobbers by the working time left
        under the weekly mini-job cap, both before the swap."""
        labour_law = self.config.labour_law
        planned = sum(working_minutes(s, labour_law) for s in self.own_shifts(employee.id))
        if employee.contract_type == ContractType.mini_job:
            assert employee.hourly_wage_eur is not None
            wage_cents = round(employee.hourly_wage_eur * 100)
            cap_cents_min = labour_law.mini_job_monthly_cap_eur * 100 * 12 * 60
            left = max(0, (cap_cents_min - planned * wage_cents * 52) // (wage_cents * 52))
            return (
                PartnerGroup.mini_job,
                left,
                f"mini-job, {format_minutes(left)} left under the weekly cap",
            )
        target = weekly_target_minutes(employee, self.absences, self.published.week_start)
        assert target is not None
        missing = target - planned
        contract = "full-time" if employee.contract_type == ContractType.full_time else "part-time"
        if missing > 0:
            reason = f"{contract}, {format_minutes(missing)} below weekly target"
        elif missing < 0:
            reason = f"{contract}, {format_minutes(-missing)} above weekly target"
        else:
            reason = f"{contract}, on weekly target"
        return PartnerGroup.permanent, missing, reason

    def partners(self, employee_id: str, shift_id: str) -> SwapPartnerResult:
        self.employee(employee_id)
        shift = self.shift(shift_id)
        if not self.works(employee_id, shift_id):
            raise PlanningDataError(
                f"employee {employee_id!r} does not work shift {shift_id!r} in the published rota"
            )
        found: list[tuple[int, int, int, SwapPartner]] = []
        for other in self.scope_employees:
            if other.id == employee_id or other.area != shift.area:
                continue
            if self.works(other.id, shift_id):
                continue
            take_over = self.check(employee_id, [shift_id], other.id, []).allowed
            returns = [
                shift_line(own, self.config)
                for own in self.own_shifts(other.id)
                if not self.works(employee_id, own.id)
                and self.check(employee_id, [shift_id], other.id, [own.id]).allowed
            ]
            if not take_over and not returns:
                continue
            group, rank, reason = self._rank(other)
            found.append(
                (
                    0 if group == PartnerGroup.permanent else 1,
                    -rank,
                    self.order[other.id],
                    SwapPartner(
                        employee_id=other.id,
                        pseudonym=other.pseudonym,
                        group=group,
                        rank_minutes=rank,
                        reason=reason,
                        can_take_over=take_over,
                        return_shifts=returns,
                    ),
                )
            )
        found.sort(key=lambda t: (t[0], t[1], t[2]))
        return SwapPartnerResult(
            employee_id=employee_id,
            shift=shift_line(shift, self.config),
            partners=[partner for *_, partner in found],
        )


def check_swap(
    config: PlanningConfig,
    published: Rota,
    *,
    employee_a: str,
    shifts_a: list[str],
    employee_b: str,
    shifts_b: list[str],
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    manager_rules: list[ManagerRule] | None = None,
    following_week_employee_ids: Set[str] | None = None,
) -> SwapCheck:
    """Employee A hands the shifts `shifts_a` to B and B hands `shifts_b` to A; one list
    may be empty (a takeover). `following_week_employee_ids` are the people with a shift
    in the published rota of the following week, None if that week is not published.
    An allowed swap carries the swapped rota as proposed version published.version + 1."""
    context = _SwapContext(
        config,
        published,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        manager_rules=manager_rules,
        following_week_employee_ids=following_week_employee_ids,
    )
    return context.check(employee_a, shifts_a, employee_b, shifts_b)


def find_swap_partners(
    config: PlanningConfig,
    published: Rota,
    *,
    employee_id: str,
    shift_id: str,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    previous_work_end: Mapping[str, datetime] | None = None,
    manager_rules: list[ManagerRule] | None = None,
    following_week_employee_ids: Set[str] | None = None,
) -> SwapPartnerResult:
    """AC-6.4: everyone of the shift's area who could take the shift over, and per person
    the own shifts of the week the employee could take in return; each option passes
    check_swap. Order as D-32; people without an option are left out."""
    context = _SwapContext(
        config,
        published,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        manager_rules=manager_rules,
        following_week_employee_ids=following_week_employee_ids,
    )
    return context.partners(employee_id, shift_id)


__all__ = [
    "HourEffect",
    "PartnerGroup",
    "SwapCheck",
    "SwapPartner",
    "SwapPartnerResult",
    "SwapViolation",
    "check_swap",
    "find_swap_partners",
]
