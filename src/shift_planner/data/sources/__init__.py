"""Source interfaces: EmployeeSource, AbsenceSource, EventSource (FR-11)."""

from __future__ import annotations

from datetime import date
from typing import Protocol

from shift_planner.domain.planning import Event
from shift_planner.domain.staff import Absence, Employee


class DataSourceError(Exception):
    """Raised when a data source cannot deliver valid data (NFR-6)."""


class EmployeeSource(Protocol):
    def list_employees(self) -> list[Employee]: ...


class AbsenceSource(Protocol):
    def list_absences(self, start: date, end: date) -> list[Absence]:
        """Return every absence overlapping the inclusive range [start, end]."""
        ...


class EventSource(Protocol):
    def list_events(self, start: date, end: date) -> list[Event]:
        """Return every event whose on_date lies in the inclusive range [start, end]."""
        ...


__all__ = [
    "AbsenceSource",
    "DataSourceError",
    "EmployeeSource",
    "EventSource",
]
