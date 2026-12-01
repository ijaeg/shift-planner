"""Agent tools for swaps that staff agreed among themselves: check_swap and
find_swap_partners (FR-2, FR-3, S-6, AC-6.1-AC-6.4, D-42, D-43).

Both tools work on the latest published rota of the week with the current planning
data and refuse while the week has an open proposal. The model names the people by
employee id and the shifts by weekday; a weekday stands for all of the person's
shifts that start on that day in the published rota, so both parts of a split shift
move together. The decision comes from the independent checker (shift_planner.swap),
never from the model. An allowed swap becomes a pending change of kind swap that the
manager confirms or rejects in the app (AC-6.3); nothing is stored here. Neither tool
contacts staff (AC-6.1).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, ConfigDict, Field

from shift_planner.agent.context import AgentContext
from shift_planner.agent.explain_tools import ViolationView
from shift_planner.agent.pending import PendingChange, PendingChangeKind
from shift_planner.agent.tools import (
    TOOL_ERROR_TYPES,
    ChangeView,
    IsoWeek,
    IsoYear,
    ToolError,
    iso_week_start,
)
from shift_planner.data.week_inputs import WeekInputs
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.models import Weekday
from shift_planner.domain.planning import Rota, ShiftInstance
from shift_planner.domain.staff import Employee
from shift_planner.explanation import ShiftLine
from shift_planner.swap import (
    HourEffect,
    SwapPartnerResult,
    SwapViolation,
    check_swap,
    find_swap_partners,
)
from shift_planner.ui.grid import build_change_rows

SWAP_ALLOWED_NOTE = (
    "The swap passes every hard rule. It is a proposal: nothing is stored until the "
    "manager confirms it in the app. You never contact staff."
)
SWAP_REFUSED_NOTE = (
    "The swap is not allowed and nothing was proposed. new_violations are the rules "
    "the swap would break, with actual versus required values. existing_violations were "
    "already in the published rota with the current data and block every swap until the "
    "week is re-planned with solve_week. boundary_employees would end work later before "
    "their shifts in the published following week."
)
PARTNERS_NOTE = (
    "Possible partners per shift in the order to ask them: permanent staff, then "
    "mini-jobbers. can_take_over: the person can take the shift without giving one "
    "back; return_shifts: own shifts the person could hand over in return. Each option "
    "passes check_swap. These are offers only: you never contact staff. When the "
    "manager reports an agreed swap, call check_swap."
)
NO_PARTNER_NOTE = (
    "Nobody of the shift's area can take over or swap for this shift under the hard rules."
)

_WEEKDAYS = list(Weekday)


class SwapCheckReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    iso_year: int
    iso_week: int
    published_version: int
    allowed: bool
    proposed_version: int | None
    given_by_a: list[ShiftLine]
    given_by_b: list[ShiftLine]
    new_violations: list[ViolationView]
    existing_violations: list[ViolationView]
    boundary_employees: list[str]
    hour_effects: list[HourEffect]
    changes: list[ChangeView]
    note: str


class SwapPartnersReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    iso_year: int
    iso_week: int
    published_version: int
    employee_id: str
    pseudonym: str
    shifts: list[SwapPartnerResult]
    note: str


class _PublishedWeek:
    """The latest published rota of a week with the current planning data, only while
    the week has no open proposal (D-43)."""

    def __init__(self, context: AgentContext, iso_year: int, iso_week: int) -> None:
        self.context = context
        self.week_start = iso_week_start(iso_year, iso_week)
        if context.pending_for(self.week_start) is not None:
            raise PlanningDataError(
                f"week {iso_week}/{iso_year} has an open proposal; the manager confirms or "
                "rejects it in the app first"
            )
        published = context.rota_store.latest(context.scope_id, self.week_start)
        if published is None:
            raise PlanningDataError(
                f"week {iso_week}/{iso_year} has no published rota; a swap needs one"
            )
        self.published: Rota = published
        self.inputs: WeekInputs = context.load_inputs(self.week_start)
        scope = next(s for s in context.config.planning_scopes if s.id == context.scope_id)
        self.scope_employees = [e for e in self.inputs.employees if e.area in scope.areas]
        self.shifts: list[ShiftInstance] = build_shift_instances(
            context.config, context.scope_id, self.week_start, self.inputs.events
        )
        self.shifts_by_id = {shift.id: shift for shift in self.shifts}

    def employee(self, employee_id: str) -> Employee:
        employee = next((e for e in self.scope_employees if e.id == employee_id), None)
        if employee is None:
            raise PlanningDataError(
                f"unknown employee id {employee_id!r} in planning scope {self.context.scope_id!r}"
            )
        return employee

    def shift_ids(self, employee: Employee, weekdays: list[Weekday]) -> list[str]:
        """All shifts of the person that start on the given weekdays, in time order."""
        result: list[str] = []
        for weekday in dict.fromkeys(weekdays):
            on_date: date = self.week_start + timedelta(days=_WEEKDAYS.index(weekday))
            ids = sorted(
                {
                    a.shift_id
                    for a in self.published.assignments
                    if a.employee_id == employee.id
                    and a.shift_id in self.shifts_by_id
                    and self.shifts_by_id[a.shift_id].on_date == on_date
                },
                key=lambda i: (self.shifts_by_id[i].starts_at, i),
            )
            if not ids:
                raise PlanningDataError(
                    f"{employee.pseudonym} ({employee.id}) has no shift on {weekday.value} "
                    f"in published v{self.published.version}"
                )
            result.extend(ids)
        return result

    def following_week_employee_ids(self) -> set[str] | None:
        following = self.context.rota_store.latest(
            self.context.scope_id, self.week_start + timedelta(days=7)
        )
        if following is None:
            return None
        return {a.employee_id for a in following.assignments if a.employee_id is not None}


def _violation_view(
    violation: SwapViolation, employees_by_id: dict[str, Employee]
) -> ViolationView:
    employee = employees_by_id.get(violation.employee_id or "")
    return ViolationView(
        rule_id=violation.rule_id,
        employee_id=violation.employee_id,
        pseudonym=None if employee is None else employee.pseudonym,
        shift=violation.shift,
        message=violation.message,
    )


@tool("check_swap")
def check_swap_tool(
    iso_year: IsoYear,
    iso_week: IsoWeek,
    employee_a: Annotated[
        str, Field(min_length=1, description="Employee id from get_planning_data")
    ],
    days_a: Annotated[
        list[Weekday],
        Field(description="Days whose shifts employee_a hands to employee_b; empty if none"),
    ],
    employee_b: Annotated[
        str, Field(min_length=1, description="Employee id from get_planning_data")
    ],
    days_b: Annotated[
        list[Weekday],
        Field(description="Days whose shifts employee_b hands to employee_a; empty if none"),
    ],
    runtime: ToolRuntime[AgentContext],
) -> str:
    """Check a swap that two people of the selected planning scope agreed, against all
    hard rules with the independent checker, on the latest published rota of one ISO
    week. A weekday stands for all of the person's shifts that start on that day; one
    side may be empty (a takeover). Shows the shifts each person gives, the rules a
    refused swap breaks and the working time of both people before and after. An
    allowed swap becomes a proposal that the manager confirms or rejects in the app."""
    context = runtime.context
    try:
        week = _PublishedWeek(context, iso_year, iso_week)
        person_a = week.employee(employee_a)
        person_b = week.employee(employee_b)
        result = check_swap(
            context.config,
            week.published,
            employee_a=person_a.id,
            shifts_a=week.shift_ids(person_a, days_a),
            employee_b=person_b.id,
            shifts_b=week.shift_ids(person_b, days_b),
            employees=week.inputs.employees,
            absences=week.inputs.absences,
            events=week.inputs.events,
            previous_work_end=week.inputs.previous_work_end or None,
            manager_rules=week.inputs.manager_rules,
            following_week_employee_ids=week.following_week_employee_ids(),
        )
        employees_by_id = {employee.id: employee for employee in week.inputs.employees}
        previous_shifts = context.rota_store.shifts(
            context.scope_id, week.week_start, version=week.published.version
        )
        rows = build_change_rows(
            result.changes, week.shifts, previous_shifts, week.inputs.employees, context.config
        )
        pending = None
        if result.rota is not None:
            pending = PendingChange(
                kind=PendingChangeKind.swap,
                rota=result.rota,
                solve_status=None,
                shifts=week.shifts,
                base_version=week.published.version,
                changes=result.changes,
            )
        report = SwapCheckReport(
            iso_year=iso_year,
            iso_week=iso_week,
            published_version=week.published.version,
            allowed=result.allowed,
            proposed_version=None if result.rota is None else result.rota.version,
            given_by_a=result.given_by_a,
            given_by_b=result.given_by_b,
            new_violations=[_violation_view(v, employees_by_id) for v in result.new_violations],
            existing_violations=[
                _violation_view(v, employees_by_id) for v in result.existing_violations
            ],
            boundary_employees=[employees_by_id[e].pseudonym for e in result.boundary_employee_ids],
            hour_effects=result.hour_effects,
            changes=[
                ChangeView(shift_id=change.shift_id, **row.model_dump())
                for row, change in zip(rows, result.changes, strict=True)
            ],
            note=SWAP_ALLOWED_NOTE if result.allowed else SWAP_REFUSED_NOTE,
        )
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    if pending is not None:
        context.on_pending(pending)
    return report.model_dump_json()


@tool("find_swap_partners")
def find_swap_partners_tool(
    iso_year: IsoYear,
    iso_week: IsoWeek,
    employee_id: Annotated[
        str, Field(min_length=1, description="Employee id from get_planning_data")
    ],
    weekday: Annotated[Weekday, Field(description="Day of the shift the person wants to give")],
    runtime: ToolRuntime[AgentContext],
) -> str:
    """Propose rule-compliant swap partners for a person who has no partner: for each of
    the person's shifts on one day of the latest published rota of an ISO week, everyone
    of the shift's area who could take it over, and their own shifts the person could
    take in return, each passing check_swap. Ordered as for substitutes. Offers only;
    changes nothing."""
    context = runtime.context
    try:
        week = _PublishedWeek(context, iso_year, iso_week)
        employee = week.employee(employee_id)
        results = [
            find_swap_partners(
                context.config,
                week.published,
                employee_id=employee.id,
                shift_id=shift_id,
                employees=week.inputs.employees,
                absences=week.inputs.absences,
                events=week.inputs.events,
                previous_work_end=week.inputs.previous_work_end or None,
                manager_rules=week.inputs.manager_rules,
                following_week_employee_ids=week.following_week_employee_ids(),
            )
            for shift_id in week.shift_ids(employee, [weekday])
        ]
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    return SwapPartnersReport(
        iso_year=iso_year,
        iso_week=iso_week,
        published_version=week.published.version,
        employee_id=employee.id,
        pseudonym=employee.pseudonym,
        shifts=results,
        note=PARTNERS_NOTE if any(r.partners for r in results) else NO_PARTNER_NOTE,
    ).model_dump_json()


SWAP_TOOLS = [
    check_swap_tool,
    find_swap_partners_tool,
]


__all__ = [
    "NO_PARTNER_NOTE",
    "PARTNERS_NOTE",
    "SWAP_ALLOWED_NOTE",
    "SWAP_REFUSED_NOTE",
    "SWAP_TOOLS",
    "SwapCheckReport",
    "SwapPartnersReport",
    "check_swap_tool",
    "find_swap_partners_tool",
]
