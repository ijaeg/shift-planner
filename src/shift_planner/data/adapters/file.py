"""File adapters reading generated employee/absence JSON files (FR-11, default adapter)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from shift_planner.data.sources import DataSourceError
from shift_planner.domain.staff import Absence, Employee

_EMPLOYEE_LIST = TypeAdapter(list[Employee])
_ABSENCE_LIST = TypeAdapter(list[Absence])


def _load_json_list(path: Path) -> list[object]:
    try:
        raw_text = path.read_text()
    except OSError as exc:
        raise DataSourceError(f"could not read data file {path}: {exc}") from exc

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise DataSourceError(f"invalid JSON in data file {path}: {exc}") from exc

    if not isinstance(data, list):
        raise DataSourceError(f"data file {path} must contain a JSON list")
    return data


class FileEmployeeSource:
    def __init__(self, path: Path) -> None:
        self._path = path

    def list_employees(self) -> list[Employee]:
        raw = _load_json_list(self._path)
        try:
            employees = _EMPLOYEE_LIST.validate_python(raw)
        except ValidationError as exc:
            raise DataSourceError(f"invalid employee record in {self._path}: {exc}") from exc
        return sorted(employees, key=lambda employee: employee.id)


class FileAbsenceSource:
    def __init__(self, path: Path) -> None:
        self._path = path

    def list_absences(self, start: date, end: date) -> list[Absence]:
        raw = _load_json_list(self._path)
        try:
            absences = _ABSENCE_LIST.validate_python(raw)
        except ValidationError as exc:
            raise DataSourceError(f"invalid absence record in {self._path}: {exc}") from exc

        overlapping = [
            absence
            for absence in absences
            if absence.start_date <= end and absence.end_date >= start
        ]
        return sorted(overlapping, key=lambda absence: (absence.start_date, absence.employee_id))


__all__ = [
    "FileAbsenceSource",
    "FileEmployeeSource",
]
