"""Agent tools: get_planning_data and solve_week (FR-2, FR-3, FR-4, FR-5, NFR-4, NFR-5,
NFR-6, D-26).

Tool arguments are only the ISO year and week; the planning scope, data access and the
pending-change sink come from the run context (AgentContext), never from the model.
Both tools return model_dump_json() strings so the model always sees plain text; a
known data error becomes a ToolError, every other exception propagates (NFR-6).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, ConfigDict, Field

from shift_planner.agent.context import AgentContext
from shift_planner.agent.proposals import propose_week
from shift_planner.data.sources import DataSourceError
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.models import Area, VenueType
from shift_planner.domain.planning import Event
from shift_planner.domain.staff import AbsenceKind, ContractType, Employee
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

IsoYear = Annotated[int, Field(ge=2020, le=2100, description="ISO year of the week, e.g. 2026")]
IsoWeek = Annotated[int, Field(ge=1, le=53, description="ISO week number, 1-53")]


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


AGENT_TOOLS = [get_planning_data_tool, solve_week_tool]


__all__ = [
    "AGENT_TOOLS",
    "NO_PLAN_NOTE",
    "PROPOSAL_NOTE",
    "TOOL_ERROR_TYPES",
    "AbsenceView",
    "ChangeView",
    "ConflictView",
    "EmployeeView",
    "PlanningData",
    "ScopeView",
    "SolveWeekReport",
    "ToolError",
    "VenueView",
    "WeekView",
    "get_planning_data_tool",
    "iso_week_start",
    "solve_week_tool",
]
