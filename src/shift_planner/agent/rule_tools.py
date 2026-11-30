"""Agent tools for manager rules: save_manager_rule, list_manager_rules and
delete_manager_rule (FR-2, FR-3, FR-10, S-5, NFR-5, D-35, D-36).

The tools work on the planning scope of the run context: a rule is saved, listed or
deleted only for a person of that scope. save_manager_rule and delete_manager_rule
validate first, then pause the run with interrupt() until the manager confirms or
rejects the change in the chat; only a confirmed change is written. On resume
LangGraph runs the whole tool again from the start, so nothing is written before
interrupt() (D-28). The creation date comes from the run context, never from the
model. A changed rule triggers no solve: it applies to every rota planned or
re-planned from now on, and the agent asks which week to re-plan (D-36).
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
from shift_planner.agent.tools import (
    REJECTED_NOTE,
    TOOL_ERROR_TYPES,
    ToolError,
)
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.models import Weekday
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind, StoredManagerRule
from shift_planner.domain.staff import Employee
from shift_planner.memory import ManagerRuleError

RULE_STORED_NOTE = (
    "Stored after the manager confirmed it. The rule applies to every rota planned or "
    "re-planned from now on; published rotas stay as they are until they are re-planned. "
    "Ask the manager whether to re-plan a week; never assume a week."
)
RULE_DELETED_NOTE = (
    "Deleted after the manager confirmed it. The rule no longer applies to rotas planned "
    "or re-planned from now on; published rotas stay as they are until they are "
    "re-planned. Ask the manager whether to re-plan a week; never assume a week."
)
RULES_NOTE = (
    "Stored manager rules of the selected planning scope. A rule is deleted by its "
    "number with delete_manager_rule."
)
NO_RULES_NOTE = "No manager rules are stored for the selected planning scope."


def _scope_employees(context: AgentContext) -> list[Employee]:
    week_start = context.today - timedelta(days=context.today.weekday())
    inputs = context.load_inputs(week_start)
    scope = next(s for s in context.config.planning_scopes if s.id == context.scope_id)
    return [employee for employee in inputs.employees if employee.area in scope.areas]


def _validation_message(exc: ValidationError) -> str:
    return "; ".join(str(error["msg"]) for error in exc.errors())


def rule_summary(rule: ManagerRule, config: PlanningConfig) -> str:
    """Short English form of a rule: "no split shifts", "only <venue names in config
    order>" or "not on <weekdays from Monday to Sunday>"."""
    if rule.kind == ManagerRuleKind.no_split_shift:
        return "no split shifts"
    if rule.kind == ManagerRuleKind.only_venues:
        names = [venue.name for venue in config.venues if venue.id in rule.venue_ids]
        return f"only {', '.join(names)}"
    days = sorted(rule.weekdays, key=lambda weekday: weekday.day_index)
    return f"not on {', '.join(day.value.capitalize() for day in days)}"


class ManagerRuleView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int
    employee_id: str
    pseudonym: str
    kind: ManagerRuleKind
    venue_ids: list[str]
    weekdays: list[Weekday]
    summary: str
    text: str
    created_on: date


def manager_rule_views(
    entries: list[StoredManagerRule],
    employees: list[Employee],
    config: PlanningConfig,
    scope_id: str,
) -> list[ManagerRuleView]:
    """Stored rules of the people in one planning scope, ordered by number."""
    scope = next(s for s in config.planning_scopes if s.id == scope_id)
    employees_by_id = {
        employee.id: employee for employee in employees if employee.area in scope.areas
    }
    views: list[ManagerRuleView] = []
    for entry in sorted(entries, key=lambda item: item.number):
        employee = employees_by_id.get(entry.rule.employee_id)
        if employee is None:
            continue
        views.append(
            ManagerRuleView(
                number=entry.number,
                employee_id=employee.id,
                pseudonym=employee.pseudonym,
                kind=entry.rule.kind,
                venue_ids=entry.rule.venue_ids,
                weekdays=entry.rule.weekdays,
                summary=rule_summary(entry.rule, config),
                text=entry.rule.text,
                created_on=entry.rule.created_on,
            )
        )
    return views


class ManagerRuleChangeStatus(StrEnum):
    stored = "stored"
    deleted = "deleted"
    rejected = "rejected"


class ManagerRuleChangeReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: ManagerRuleChangeStatus
    change: str
    number: int | None
    note: str


class ManagerRulesReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope_id: str
    rules: list[ManagerRuleView]
    note: str


@tool("save_manager_rule")
def save_manager_rule_tool(
    kind: Annotated[
        ManagerRuleKind,
        Field(
            description="no_split_shift: at most one shift per day; only_venues: shifts "
            "only in venue_ids; not_on_weekdays: no shift on weekdays"
        ),
    ],
    employee_id: Annotated[
        str, Field(min_length=1, description="Employee id from get_planning_data")
    ],
    text: Annotated[
        str,
        Field(
            min_length=1,
            max_length=200,
            description="The manager's instruction word for word from the manager's "
            "message; never rephrase or shorten it",
        ),
    ],
    runtime: ToolRuntime[AgentContext],
    venue_ids: Annotated[
        list[str] | None,
        Field(description="Only for only_venues: venue ids from get_planning_data"),
    ] = None,
    weekdays: Annotated[
        list[Weekday] | None,
        Field(description="Only for not_on_weekdays: the weekdays without shifts"),
    ] = None,
) -> str:
    """Save a lasting rule for one person of the selected planning scope: no split
    shifts, only some venues, or never on some weekdays. It applies to every rota
    planned or re-planned from now on. The manager confirms or rejects it in the app
    before it is stored."""
    context = runtime.context
    try:
        employees = _scope_employees(context)
        employee = next((e for e in employees if e.id == employee_id), None)
        if employee is None:
            raise PlanningDataError(
                f"unknown employee id {employee_id!r} in planning scope {context.scope_id!r}"
            )
        rule = ManagerRule(
            kind=kind,
            employee_id=employee_id,
            venue_ids=venue_ids or [],
            weekdays=weekdays or [],
            text=text,
            created_on=context.today,
        )
        context.rule_store.validate_rule(rule, config=context.config, employees=employees)
    except ValidationError as exc:
        return ToolError(error=_validation_message(exc)).model_dump_json()
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    change = f'Save rule: {employee.pseudonym} – {rule_summary(rule, context.config)} ("{text}")'
    approved = interrupt(
        InputConfirmation(kind=InputChangeKind.save_manager_rule, text=change).model_dump(
            mode="json"
        )
    )

    if approved is not True:
        return ManagerRuleChangeReport(
            status=ManagerRuleChangeStatus.rejected, change=change, number=None, note=REJECTED_NOTE
        ).model_dump_json()

    try:
        number = context.rule_store.add_rule(rule, config=context.config, employees=employees)
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    return ManagerRuleChangeReport(
        status=ManagerRuleChangeStatus.stored, change=change, number=number, note=RULE_STORED_NOTE
    ).model_dump_json()


@tool("list_manager_rules")
def list_manager_rules_tool(runtime: ToolRuntime[AgentContext]) -> str:
    """List the stored manager rules of the selected planning scope with their numbers.
    Changes nothing."""
    context = runtime.context
    try:
        views = manager_rule_views(
            context.rule_store.list_entries(),
            _scope_employees(context),
            context.config,
            context.scope_id,
        )
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    return ManagerRulesReport(
        scope_id=context.scope_id, rules=views, note=RULES_NOTE if views else NO_RULES_NOTE
    ).model_dump_json()


@tool("delete_manager_rule")
def delete_manager_rule_tool(
    number: Annotated[int, Field(ge=1, description="Rule number from list_manager_rules")],
    runtime: ToolRuntime[AgentContext],
) -> str:
    """Delete a stored manager rule of the selected planning scope by its number. The
    manager confirms or rejects it in the app before it is deleted."""
    context = runtime.context
    try:
        views = manager_rule_views(
            context.rule_store.list_entries(),
            _scope_employees(context),
            context.config,
            context.scope_id,
        )
        view = next((v for v in views if v.number == number), None)
        if view is None:
            raise ManagerRuleError(
                f"unknown manager rule number {number} in planning scope {context.scope_id!r}"
            )
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    change = f'Delete rule {number}: {view.pseudonym} – {view.summary} ("{view.text}")'
    approved = interrupt(
        InputConfirmation(kind=InputChangeKind.delete_manager_rule, text=change).model_dump(
            mode="json"
        )
    )

    if approved is not True:
        return ManagerRuleChangeReport(
            status=ManagerRuleChangeStatus.rejected,
            change=change,
            number=number,
            note=REJECTED_NOTE,
        ).model_dump_json()

    try:
        context.rule_store.delete_rule(number)
    except TOOL_ERROR_TYPES as exc:
        return ToolError(error=str(exc)).model_dump_json()

    return ManagerRuleChangeReport(
        status=ManagerRuleChangeStatus.deleted,
        change=change,
        number=number,
        note=RULE_DELETED_NOTE,
    ).model_dump_json()


MANAGER_RULE_TOOLS = [
    save_manager_rule_tool,
    list_manager_rules_tool,
    delete_manager_rule_tool,
]


__all__ = [
    "MANAGER_RULE_TOOLS",
    "NO_RULES_NOTE",
    "RULES_NOTE",
    "RULE_DELETED_NOTE",
    "RULE_STORED_NOTE",
    "ManagerRuleChangeReport",
    "ManagerRuleChangeStatus",
    "ManagerRuleView",
    "ManagerRulesReport",
    "delete_manager_rule_tool",
    "list_manager_rules_tool",
    "manager_rule_views",
    "rule_summary",
    "save_manager_rule_tool",
]
