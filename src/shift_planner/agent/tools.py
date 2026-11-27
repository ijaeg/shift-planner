"""Agent tools: get_planning_data, solve_week, add_event and add_absence (FR-2, FR-3,
FR-4, FR-5, NFR-4, NFR-5, NFR-6, D-26, D-28).

Tool arguments are only the ISO year, week and, for the write tools, the day as a
weekday name; the planning scope, data access and the pending-change sink come from
the run context (AgentContext), never from the model. add_event and add_absence
validate their arguments first, then pause the run with interrupt() until the manager
confirms or rejects the change in the chat; only a confirmed change is written. On
resume LangGraph runs the whole tool again from the start, so nothing is written
before interrupt() (D-28). Every tool returns a model_dump_json() string so the model
always sees plain text; a known data error becomes a ToolError, every other exception
propagates (NFR-6).
"""

from __future__ import annotations

from datetime import date, timedelta
from enum import StrEnum
from typing import Annotated

from langchain.tools import ToolRuntime, tool
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from shift_planner.agent.confirmation import InputChangeKind, InputConfirmation
from shift_planner.agent.context import AgentContext
from shift_planner.agent.proposals import propose_week
from shift_planner.data.sources import DataSourceError
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.models import Area, VenueType, Weekday
from shift_planner.domain.planning import Event
from shift_planner.domain.staff import Absence, AbsenceKind, ContractType, Employee
from shift_planner.solver.solve import SolveStatus
from shift_planner.store import InputStoreError, RotaStoreError
from shift_planner.ui.grid import (
    RotaWarnings,
    build_change_rows,
    build_warnings,
    summarize_rota,
)

TOOL_ERROR_TYPES = (DataSourceError, PlanningDataError, InputStoreError, RotaStoreError)

PROPOSAL_NOTE = "This is a proposal. Nothing is stored until the manager confirms it in the app."
NO_PLAN_NOTE = "No rota was proposed."
STORED_NOTE = "Stored after the manager confirmed it. Call solve_week for this week next."
REJECTED_NOTE = "The manager rejected the change. Nothing was stored."

IsoYear = Annotated[int, Field(ge=2020, le=2100, description="ISO year of the week, e.g. 2026")]
IsoWeek = Annotated[int, Field(ge=1, le=53, description="ISO week number, 1-53")]

_TIME_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
_DAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_WEEKDAYS = list(Weekday)


def _day_label(day: date) -> str:
    return f"{_DAY_ABBR[day.weekday()]} {day.strftime('%d.%m.%Y')}"


def _validation_message(exc: ValidationError) -> str:
    return "; ".join(str(error["msg"]) for error in exc.errors())


def iso_week_start(iso_year: int, iso_week: int) -> date:
    try:
        return date.fromisocalendar(iso_year, iso_week, 1)
    except ValueError as exc:
        raise PlanningDataError(f"ISO week {iso_week} does not exist in {iso_year}") from exc


class ToolError(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    error: str


class ScopeView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    areas: list[Area]


class WeekView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    iso_year: int
    iso_week: int
    start: date
    end: date


class VenueView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    type: VenueType


class EmployeeView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    pseudonym: str
    area: Area
    contract_type: ContractType
    contract_hours_per_month: int | None
    hour_balance_min: int
    qualifications: list[str]
    allowed_venues: list[str]
    available_weekdays: list[str]
    day_off_wishes: list[date]


class AbsenceView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    start_date: date
    end_date: date
    kind: AbsenceKind


class PlanningData(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope: ScopeView
    week: WeekView
    venues: list[VenueView]
    employees: list[EmployeeView]
    absences: list[AbsenceView]
    events: list[Event]
    published_versions: list[int]


class ChangeView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shift_id: str
    day: str
    venue: str
    time_range: str
    role: str
    before: str
    after: str


class ConflictView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shift_id: str
    employee_id: str | None


class SolveWeekReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: SolveStatus
    version: int | None
    base_version: int | None
    slots: int
    internal: int
    external: int
    changes: list[ChangeView]
    warnings: RotaWarnings | None
    conflict_rule_ids: list[str]
    conflict_assignments: list[ConflictView]
    note: str


def _employee_view(employee: Employee, week_start: date, week_end: date) -> EmployeeView:
    day_off_wishes = sorted(
        wish.on_date for wish in employee.wishes if week_start <= wish.on_date <= week_end
    )
    return EmployeeView(
        id=employee.id,
        pseudonym=employee.pseudonym,
        area=employee.area,
        contract_type=employee.contract_type,
        contract_hours_per_month=employee.contract_hours_per_month,
        hour_balance_min=employee.hour_balance_min,
        qualifications=employee.qualifications,
        allowed_venues=employee.allowed_venues,
        available_weekdays=[str(weekday) for weekday in employee.available_weekdays],
        day_off_wishes=day_off_wishes,
    )


@tool("get_planning_data")
def get_planning_data_tool(
    iso_year: IsoYear, iso_week: IsoWeek, runtime: ToolRuntime[AgentContext]
) -> str:
    """Read the planning data of the selected planning scope for one ISO week: venues,
    staff (pseudonyms, contracts, qualifications, availability, day-off wishes),
    absences, events and published rota versions."""
    context = runtime.context
    try:
        week_start = iso_week_start(iso_year, iso_week)
        week_end = week_start + timedelta(days=6)
        scope = next(s for s in context.config.planning_scopes if s.id == context.scope_id)
        inputs = context.load_inputs(week_start)

        scope_areas = set(scope.areas)
        employees = [employee for employee in inputs.employees if employee.area in scope_areas]
        employee_ids = {employee.id for employee in employees}
        absences = [absence for absence in inputs.absences if absence.employee_id in employee_ids]

        data = PlanningData(
            scope=ScopeView(id=scope.id, name=scope.name, areas=scope.areas),
            week=WeekView(iso_year=iso_year, iso_week=iso_week, start=week_start, end=week_end),
            venues=[
                VenueView(id=venue.id, name=venue.name, type=venue.type)
                for venue in context.config.venues
            ],
            employees=[_employee_view(employee, week_start, week_end) for employee in employees],
            absences=[
                AbsenceView(
                    employee_id=absence.employee_id,
                    start_date=absence.start_date,
                    end_date=absence.end_date,
                    kind=absence.kind,
                )
                for absence in absences
            ],
            events=inputs.events,
            published_versions=context.rota_store.versions(context.scope_id, week_start),
        )
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()
    return data.model_dump_json()


@tool("solve_week")
def solve_week_tool(
    iso_year: IsoYear, iso_week: IsoWeek, runtime: ToolRuntime[AgentContext]
) -> str:
    """Compute a rota proposal for the selected planning scope and one ISO week with
    the constraint solver. Without a published version this is a first rota;
    otherwise the latest published version is re-planned with as few changes as
    possible. Nothing is stored: the manager confirms or rejects the proposal in
    the app."""
    context = runtime.context
    try:
        week_start = iso_week_start(iso_year, iso_week)
        inputs = context.load_inputs(week_start)
        result = propose_week(
            context.config,
            context.scope_id,
            week_start,
            inputs=inputs,
            rota_store=context.rota_store,
            time_limit_s=context.settings.solver_time_limit_s,
            num_workers=context.settings.solver_num_workers,
            random_seed=context.settings.solver_random_seed,
        )

        pending = result.pending
        if pending is None:
            report = SolveWeekReport(
                status=result.solve_result.status,
                version=None,
                base_version=None,
                slots=0,
                internal=0,
                external=0,
                changes=[],
                warnings=None,
                conflict_rule_ids=result.solve_result.conflict_rule_ids,
                conflict_assignments=[
                    ConflictView(shift_id=assignment.shift_id, employee_id=assignment.employee_id)
                    for assignment in result.solve_result.conflict_assignments
                ],
                note=NO_PLAN_NOTE,
            )
            return report.model_dump_json()

        summary = summarize_rota(pending.rota)
        warnings = build_warnings(pending.rota, pending.shifts, inputs.employees, context.config)

        changes: list[ChangeView] = []
        if pending.base_version is not None and pending.changes:
            previous_shifts = context.rota_store.shifts(
                context.scope_id, week_start, version=pending.base_version
            )
            rows = build_change_rows(
                pending.changes, pending.shifts, previous_shifts, inputs.employees, context.config
            )
            changes = [
                ChangeView(shift_id=change.shift_id, **row.model_dump())
                for row, change in zip(rows, pending.changes, strict=True)
            ]

        report = SolveWeekReport(
            status=pending.solve_status,
            version=pending.rota.version,
            base_version=pending.base_version,
            slots=summary.slots,
            internal=summary.internal,
            external=summary.external,
            changes=changes,
            warnings=warnings,
            conflict_rule_ids=[],
            conflict_assignments=[],
            note=PROPOSAL_NOTE,
        )
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    context.on_pending(pending)
    return report.model_dump_json()


class InputChangeStatus(StrEnum):
    stored = "stored"
    rejected = "rejected"


class InputChangeReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: InputChangeStatus
    change: str
    event_id: str | None
    absence_number: int | None
    iso_year: int
    iso_week: int
    note: str


@tool("add_event")
def add_event_tool(
    iso_year: IsoYear,
    iso_week: IsoWeek,
    weekday: Annotated[Weekday, Field(description="Day of the event within the week")],
    venue_id: Annotated[str, Field(min_length=1, description="Venue id from get_planning_data")],
    start: Annotated[str, Field(pattern=_TIME_PATTERN, description="Start time, HH:MM")],
    end: Annotated[
        str,
        Field(
            pattern=_TIME_PATTERN,
            description="End time, HH:MM; an end before the start means the next day",
        ),
    ],
    guests: Annotated[int, Field(ge=1, le=2000, description="Number of guests")],
    kind: Annotated[str, Field(min_length=1, max_length=40, description="e.g. wedding")],
    runtime: ToolRuntime[AgentContext],
) -> str:
    """Add an event (e.g. a wedding or a party) to a venue on one day of an ISO week.
    The manager confirms or rejects it in the app before it is stored. Ask for the
    venue, start, end and number of guests if any is missing; never assume them."""
    context = runtime.context
    try:
        week_start = iso_week_start(iso_year, iso_week)
        on_date = week_start + timedelta(days=_WEEKDAYS.index(weekday))
        event = Event(
            id=context.event_store.next_event_id(venue_id, on_date),
            venue_id=venue_id,
            on_date=on_date,
            start=start,
            end=end,
            guests=guests,
            kind=kind,
        )
        inputs = context.load_inputs(week_start)
        build_shift_instances(context.config, context.scope_id, week_start, [*inputs.events, event])
    except ValidationError as exc:
        return ToolError(error=_validation_message(exc)).model_dump_json()
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    venue = next(v for v in context.config.venues if v.id == venue_id)
    text = (
        f"Add event: {venue.name}, {_day_label(on_date)}, {start}–{end}, {guests} guests ({kind})"
    )
    approved = interrupt(
        InputConfirmation(kind=InputChangeKind.add_event, text=text).model_dump(mode="json")
    )

    if approved is not True:
        return InputChangeReport(
            status=InputChangeStatus.rejected,
            change=text,
            event_id=None,
            absence_number=None,
            iso_year=iso_year,
            iso_week=iso_week,
            note=REJECTED_NOTE,
        ).model_dump_json()

    try:
        event = event.model_copy(
            update={"id": context.event_store.next_event_id(venue_id, on_date)}
        )
        context.event_store.add_event(event, config=context.config)
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    return InputChangeReport(
        status=InputChangeStatus.stored,
        change=text,
        event_id=event.id,
        absence_number=None,
        iso_year=iso_year,
        iso_week=iso_week,
        note=STORED_NOTE,
    ).model_dump_json()


@tool("add_absence")
def add_absence_tool(
    iso_year: IsoYear,
    iso_week: IsoWeek,
    employee_id: Annotated[
        str, Field(min_length=1, description="Employee id from get_planning_data")
    ],
    from_weekday: Annotated[Weekday, Field(description="First day of the absence")],
    to_weekday: Annotated[Weekday, Field(description="Last day of the absence, same week")],
    kind: Annotated[
        AbsenceKind,
        Field(description="holiday, or unavailable for sickness and every other reason"),
    ],
    runtime: ToolRuntime[AgentContext],
) -> str:
    """Add an absence of one person of the selected planning scope for one or more
    consecutive days within one ISO week. The manager confirms or rejects it in the
    app before it is stored. Record sickness as unavailable; never pass health
    details."""
    context = runtime.context
    try:
        week_start = iso_week_start(iso_year, iso_week)
        if _WEEKDAYS.index(to_weekday) < _WEEKDAYS.index(from_weekday):
            raise PlanningDataError(
                f"to_weekday {to_weekday.value} is before from_weekday {from_weekday.value}"
            )
        inputs = context.load_inputs(week_start)
        scope = next(s for s in context.config.planning_scopes if s.id == context.scope_id)
        employee = next((e for e in inputs.employees if e.id == employee_id), None)
        if employee is None or employee.area not in scope.areas:
            raise PlanningDataError(
                f"unknown employee id {employee_id!r} in planning scope {context.scope_id!r}"
            )
        start_date = week_start + timedelta(days=_WEEKDAYS.index(from_weekday))
        end_date = week_start + timedelta(days=_WEEKDAYS.index(to_weekday))
        absence = Absence(
            employee_id=employee_id, start_date=start_date, end_date=end_date, kind=kind
        )
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    days = _day_label(start_date)
    if end_date != start_date:
        days += f"–{_day_label(end_date)}"
    text = f"Add absence: {employee.pseudonym}, {days}, {kind.value}"
    approved = interrupt(
        InputConfirmation(kind=InputChangeKind.add_absence, text=text).model_dump(mode="json")
    )

    if approved is not True:
        return InputChangeReport(
            status=InputChangeStatus.rejected,
            change=text,
            event_id=None,
            absence_number=None,
            iso_year=iso_year,
            iso_week=iso_week,
            note=REJECTED_NOTE,
        ).model_dump_json()

    try:
        number = context.absence_store.add_absence(absence, employees=inputs.employees)
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    return InputChangeReport(
        status=InputChangeStatus.stored,
        change=text,
        event_id=None,
        absence_number=number,
        iso_year=iso_year,
        iso_week=iso_week,
        note=STORED_NOTE,
    ).model_dump_json()


AGENT_TOOLS = [get_planning_data_tool, solve_week_tool, add_event_tool, add_absence_tool]


__all__ = [
    "AGENT_TOOLS",
    "NO_PLAN_NOTE",
    "PROPOSAL_NOTE",
    "REJECTED_NOTE",
    "STORED_NOTE",
    "TOOL_ERROR_TYPES",
    "AbsenceView",
    "ChangeView",
    "ConflictView",
    "EmployeeView",
    "InputChangeReport",
    "InputChangeStatus",
    "PlanningData",
    "ScopeView",
    "SolveWeekReport",
    "ToolError",
    "VenueView",
    "WeekView",
    "add_absence_tool",
    "add_event_tool",
    "get_planning_data_tool",
    "iso_week_start",
    "solve_week_tool",
]
