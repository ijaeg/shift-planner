"""Agent tools for checking and explaining a rota: check_rota and explain_assignment
(FR-2, S-3, S-4, AC-3.1, AC-3.2, AC-4.4, D-37).

Both tools read the open proposal of the week if there is one, otherwise the latest
published version, and work on the planning scope of the run context with the
current planning data. They change nothing. check_rota runs the independent checker;
explain_assignment returns facts computed by code (shift_planner.explanation), so the
model explains from tool results, never from guesses (AC-3.1).
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, ConfigDict, Field

from shift_planner.agent.context import AgentContext
from shift_planner.agent.tools import TOOL_ERROR_TYPES, IsoWeek, IsoYear, ToolError, iso_week_start
from shift_planner.checker import check_rota
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Rota
from shift_planner.explanation import (
    EmployeeExplanation,
    RotaExplainer,
    ShiftExplanation,
    ShiftLine,
    shift_line,
)
from shift_planner.ui.grid import RotaWarnings, build_warnings

CHECK_OK_NOTE = "The independent checker found no violation of the hard rules in this rota."
CHECK_VIOLATIONS_NOTE = (
    "The rota breaks the listed hard rules with the current planning data. A proposal "
    "with a violation is never stored. A published rota is fixed by re-planning the week "
    "with solve_week once the manager agrees."
)
EXPLAIN_NOTE = (
    "Facts from the rota, the planning data and the independent checker; explain only "
    "from them. A reason names the rule and the actual versus required value. allowed "
    "true means the rules allow the person on the shift: the solver chose differently by "
    "its goals, in this order: avoid minus hours of permanent staff, permanent staff "
    "before mini-jobbers before external staff, fair spread of weekend and evening "
    "shifts, day-off wishes, split shifts end early. difference_min below 0 means minus "
    "hours; they are unavoidable if allowed_open_shifts is empty."
)


class RotaSource(StrEnum):
    proposal = "proposal"
    published = "published"


def current_rota(context: AgentContext, week_start: date) -> tuple[RotaSource, Rota]:
    """The open proposal of the week, otherwise its latest published version (D-37)."""
    pending = context.pending_for(week_start)
    if pending is not None:
        return RotaSource.proposal, pending.rota
    published = context.rota_store.latest(context.scope_id, week_start)
    if published is None:
        iso_year, iso_week, _ = week_start.isocalendar()
        raise PlanningDataError(
            f"week {iso_week}/{iso_year} has no proposal and no published rota; "
            "call solve_week first"
        )
    return RotaSource.published, published


class ViolationView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str
    employee_id: str | None
    pseudonym: str | None
    shift: ShiftLine | None
    message: str


class RotaCheckReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    iso_year: int
    iso_week: int
    source: RotaSource
    version: int
    violations: list[ViolationView]
    warnings: RotaWarnings
    note: str


class AssignmentExplanationReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    iso_year: int
    iso_week: int
    source: RotaSource
    version: int
    employee: EmployeeExplanation | None
    shift: ShiftExplanation | None
    note: str


@tool("check_rota")
def check_rota_tool(
    iso_year: IsoYear, iso_week: IsoWeek, runtime: ToolRuntime[AgentContext]
) -> str:
    """Check the rota of one ISO week against all hard rules with the independent
    checker and the current planning data: the open proposal if there is one,
    otherwise the latest published version. Lists every violation with its rule and
    the slots to book externally, unmet day-off wishes and mini-jobbers close to their
    cap. Changes nothing."""
    context = runtime.context
    try:
        week_start = iso_week_start(iso_year, iso_week)
        source, rota = current_rota(context, week_start)
        inputs = context.load_inputs(week_start)
        violations = check_rota(
            rota,
            config=context.config,
            employees=inputs.employees,
            absences=inputs.absences,
            events=inputs.events,
            previous_work_end=inputs.previous_work_end or None,
            manager_rules=inputs.manager_rules,
        )
        shifts = build_shift_instances(context.config, context.scope_id, week_start, inputs.events)
        shifts_by_id = {shift.id: shift for shift in shifts}
        employees_by_id = {employee.id: employee for employee in inputs.employees}
        views: list[ViolationView] = []
        for violation in violations:
            shift = shifts_by_id.get(violation.shift_id or "")
            employee = employees_by_id.get(violation.employee_id or "")
            views.append(
                ViolationView(
                    rule_id=violation.rule_id,
                    employee_id=violation.employee_id,
                    pseudonym=None if employee is None else employee.pseudonym,
                    shift=None if shift is None else shift_line(shift, context.config),
                    message=violation.message,
                )
            )
        # The warnings read only shifts the rota still has with the current events.
        current = rota.model_copy(
            update={"assignments": [a for a in rota.assignments if a.shift_id in shifts_by_id]}
        )
        warnings = build_warnings(current, shifts, inputs.employees, context.config)
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    return RotaCheckReport(
        iso_year=iso_year,
        iso_week=iso_week,
        source=source,
        version=rota.version,
        violations=views,
        warnings=warnings,
        note=CHECK_VIOLATIONS_NOTE if views else CHECK_OK_NOTE,
    ).model_dump_json()


@tool("explain_assignment")
def explain_assignment_tool(
    iso_year: IsoYear,
    iso_week: IsoWeek,
    runtime: ToolRuntime[AgentContext],
    employee_id: Annotated[
        str | None,
        Field(description="Employee id from get_planning_data: explain this person's week"),
    ] = None,
    shift_id: Annotated[
        str | None,
        Field(
            description="Shift id from solve_week, check_rota, find_substitutes or "
            "explain_assignment: explain who works this shift and why others do not"
        ),
    ] = None,
) -> str:
    """Explain the rota of one ISO week (the open proposal, otherwise the latest
    published version) with facts computed from the planning data and the rule
    checker. With employee_id: the person's shifts, working time against the weekly
    target (minus hours), the shifts they do not work with the rules that rule them
    out, day-off wishes and weekend and evening shifts compared with similar staff.
    With shift_id: who works the shift, and for every qualified person who does not,
    the rules that rule them out with actual versus required values. Pass employee_id,
    shift_id or both. Changes nothing."""
    context = runtime.context
    try:
        if employee_id is None and shift_id is None:
            raise PlanningDataError("pass employee_id, shift_id or both")
        week_start = iso_week_start(iso_year, iso_week)
        source, rota = current_rota(context, week_start)
        inputs = context.load_inputs(week_start)
        explainer = RotaExplainer(
            rota,
            config=context.config,
            employees=inputs.employees,
            absences=inputs.absences,
            events=inputs.events,
            previous_work_end=inputs.previous_work_end or None,
            manager_rules=inputs.manager_rules,
        )
        employee = None if employee_id is None else explainer.explain_employee(employee_id)
        shift = None if shift_id is None else explainer.explain_shift(shift_id)
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    return AssignmentExplanationReport(
        iso_year=iso_year,
        iso_week=iso_week,
        source=source,
        version=rota.version,
        employee=employee,
        shift=shift,
        note=EXPLAIN_NOTE,
    ).model_dump_json()


EXPLAIN_TOOLS = [
    check_rota_tool,
    explain_assignment_tool,
]


__all__ = [
    "CHECK_OK_NOTE",
    "CHECK_VIOLATIONS_NOTE",
    "EXPLAIN_NOTE",
    "EXPLAIN_TOOLS",
    "AssignmentExplanationReport",
    "RotaCheckReport",
    "RotaSource",
    "ViolationView",
    "check_rota_tool",
    "current_rota",
    "explain_assignment_tool",
]
