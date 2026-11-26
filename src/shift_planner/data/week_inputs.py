"""Merged week inputs: employees, absences, events and the previous end of work for a
planning scope and week, from file and stored sources (FR-11, FR-13, D-23)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict

from shift_planner.data.sources import AbsenceSource, DataSourceError, EmployeeSource, EventSource
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Event
from shift_planner.domain.staff import Absence, Employee
from shift_planner.store.rotas import RotaStore


class WeekInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope_id: str
    week_start: date
    employees: list[Employee]
    absences: list[Absence]
    events: list[Event]
    previous_work_end: dict[str, datetime]


def load_week_inputs(
    scope_id: str,
    week_start: date,
    *,
    employee_source: EmployeeSource,
    absence_sources: Sequence[AbsenceSource],
    event_source: EventSource,
    rota_store: RotaStore,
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
    )


__all__ = [
    "WeekInputs",
    "load_week_inputs",
]
