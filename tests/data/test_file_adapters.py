from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.sources import DataSourceError
from shift_planner.domain.staff import Absence, AbsenceKind, ContractType, Employee

EMPLOYEE_B = {
    "id": "kitchen-02",
    "pseudonym": "Mara K.",
    "area": "kitchen",
    "qualifications": ["cook"],
    "allowed_venues": ["restaurant"],
    "contract_type": "full_time",
    "contract_hours_per_month": 160,
    "hourly_wage_eur": None,
    "hour_balance_min": 0,
    "available_weekdays": ["mon"],
    "wishes": [],
}
EMPLOYEE_A = {**EMPLOYEE_B, "id": "kitchen-01", "pseudonym": "Anna K."}


def _write(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, indent=2))


def test_employee_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "employees.json"
    _write(path, [EMPLOYEE_B, EMPLOYEE_A])

    employees = FileEmployeeSource(path).list_employees()

    assert [e.id for e in employees] == ["kitchen-01", "kitchen-02"]
    assert all(isinstance(e, Employee) for e in employees)
    assert employees[0].contract_type == ContractType.full_time


def test_employee_source_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(DataSourceError, match="could not read"):
        FileEmployeeSource(tmp_path / "missing.json").list_employees()


def test_employee_source_invalid_json_raises(tmp_path: Path) -> None:
    path = tmp_path / "employees.json"
    path.write_text("not json")
    with pytest.raises(DataSourceError, match="invalid JSON"):
        FileEmployeeSource(path).list_employees()


def test_employee_source_invalid_record_raises(tmp_path: Path) -> None:
    path = tmp_path / "employees.json"
    bad = {**EMPLOYEE_A}
    bad["contract_type"] = "external"
    _write(path, [bad])
    with pytest.raises(DataSourceError, match="invalid employee record"):
        FileEmployeeSource(path).list_employees()


def test_employee_source_non_list_raises(tmp_path: Path) -> None:
    path = tmp_path / "employees.json"
    _write(path, {"not": "a list"})
    with pytest.raises(DataSourceError, match="must contain a JSON list"):
        FileEmployeeSource(path).list_employees()


def _absence(employee_id: str, start: str, end: str, kind: str = "holiday") -> dict[str, object]:
    return {"employee_id": employee_id, "start_date": start, "end_date": end, "kind": kind}


def test_absence_round_trip_sorted(tmp_path: Path) -> None:
    path = tmp_path / "absences.json"
    _write(
        path,
        [
            _absence("kitchen-02", "2026-12-10", "2026-12-12"),
            _absence("kitchen-01", "2026-12-05", "2026-12-06"),
        ],
    )

    absences = FileAbsenceSource(path).list_absences(date(2026, 12, 1), date(2026, 12, 31))

    assert [a.employee_id for a in absences] == ["kitchen-01", "kitchen-02"]
    assert all(isinstance(a, Absence) for a in absences)
    assert absences[0].kind == AbsenceKind.holiday


def test_absence_overlap_filter_excludes_non_overlapping(tmp_path: Path) -> None:
    path = tmp_path / "absences.json"
    _write(
        path,
        [
            _absence("kitchen-01", "2026-12-01", "2026-12-03"),
            _absence("kitchen-02", "2026-12-20", "2026-12-25"),
        ],
    )

    absences = FileAbsenceSource(path).list_absences(date(2026, 12, 10), date(2026, 12, 15))

    assert absences == []


def test_absence_overlap_filter_includes_inclusive_edges(tmp_path: Path) -> None:
    path = tmp_path / "absences.json"
    _write(
        path,
        [
            _absence("kitchen-01", "2026-12-01", "2026-12-10"),  # ends exactly on range start
            _absence("kitchen-02", "2026-12-15", "2026-12-20"),  # starts exactly on range end
        ],
    )

    absences = FileAbsenceSource(path).list_absences(date(2026, 12, 10), date(2026, 12, 15))

    assert {a.employee_id for a in absences} == {"kitchen-01", "kitchen-02"}


def test_absence_source_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(DataSourceError, match="could not read"):
        FileAbsenceSource(tmp_path / "missing.json").list_absences(
            date(2026, 1, 1), date(2026, 1, 31)
        )


def test_absence_source_invalid_json_raises(tmp_path: Path) -> None:
    path = tmp_path / "absences.json"
    path.write_text("{broken")
    with pytest.raises(DataSourceError, match="invalid JSON"):
        FileAbsenceSource(path).list_absences(date(2026, 1, 1), date(2026, 1, 31))


def test_absence_source_invalid_record_raises(tmp_path: Path) -> None:
    path = tmp_path / "absences.json"
    _write(path, [_absence("kitchen-01", "2026-12-12", "2026-12-10")])
    with pytest.raises(DataSourceError, match="invalid absence record"):
        FileAbsenceSource(path).list_absences(date(2026, 1, 1), date(2026, 12, 31))
