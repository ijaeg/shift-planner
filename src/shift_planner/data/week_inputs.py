"""Merged week inputs: employees, absences, events, the previous end of work and the
stored manager rules for a planning scope and week, from file and stored sources
(FR-10, FR-11, FR-13, D-23, D-35)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from shift_planner.data.sources import AbsenceSource, DataSourceError, EmployeeSource, EventSource
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Event
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, Employee
from shift_planner.memory.rules import ManagerRuleStore
from shift_planner.store.rotas import RotaStore


class WeekInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope_id: str
    week_start: date
    employees: list[Employee]
    absences: list[Absence]
    events: list[Event]
    previous_work_end: dict[str, datetime]
    manager_rules: list[ManagerRule] = Field(default_factory=list)


def load_week_inputs(
    scope_id: str,
    week_start: date,
    *,
    employee_source: EmployeeSource,
    absence_sources: Sequence[AbsenceSource],
    event_source: EventSource,
    rota_store: RotaStore,
    rule_store: ManagerRuleStore | None = None,
) -> WeekInputs:
    if week_start.weekday() != 0:
        raise PlanningDataError(f"week_start {week_start} must be a Monday")

    week_end = week_start + timedelta(days=6)
    employees = employee_source.list_employees()
    absences: list[Absence] = []
    for source in absence_sources:
        absences.extend(source.list_absences(week_start, week_end))
    events = event_source.list_events(week_start, week_end)
    previous_work_end = rota_store.previous_work_end(scope_id, week_start)
    manager_rules = rule_store.list_rules() if rule_store is not None else []

    known_employee_ids = {employee.id for employee in employees}
    unknown_ids = [
        absence.employee_id for absence in absences if absence.employee_id not in known_employee_ids
    ]
    if unknown_ids:
        raise DataSourceError(f"unknown employee ids in absences: {unknown_ids}")

    return WeekInputs(
        scope_id=scope_id,
        week_start=week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=previous_work_end,
        manager_rules=manager_rules,
    )


__all__ = [
    "WeekInputs",
    "load_week_inputs",
]
