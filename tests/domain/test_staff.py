from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from shift_planner.domain.staff import (
    Absence,
    AbsenceKind,
    ContractType,
    Employee,
    Wish,
    WishKind,
)


def _employee(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "kitchen-01",
        "pseudonym": "Anna K.",
        "area": "kitchen",
        "qualifications": ["cook"],
        "allowed_venues": ["restaurant"],
        "contract_type": "full_time",
        "contract_hours_per_month": 160,
        "hourly_wage_eur": None,
        "hour_balance_min": 0,
        "available_weekdays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        "wishes": [],
    }
    base.update(overrides)
    return base


def test_valid_full_time_employee_accepted() -> None:
    employee = Employee.model_validate(_employee())
    assert employee.contract_type == ContractType.full_time


def test_valid_mini_job_employee_accepted() -> None:
    employee = Employee.model_validate(
        _employee(
            contract_type="mini_job",
            contract_hours_per_month=None,
            hourly_wage_eur=13.90,
            hour_balance_min=0,
        )
    )
    assert employee.hourly_wage_eur == 13.90


def test_external_contract_type_rejected() -> None:
    with pytest.raises(ValidationError, match="external"):
        Employee.model_validate(_employee(contract_type="external", contract_hours_per_month=None))


def test_full_time_requires_positive_contract_hours() -> None:
    with pytest.raises(ValidationError, match="contract_hours_per_month must be > 0"):
        Employee.model_validate(_employee(contract_hours_per_month=0))


def test_full_time_requires_no_contract_hours_rejected_when_none() -> None:
    with pytest.raises(ValidationError, match="contract_hours_per_month must be > 0"):
        Employee.model_validate(_employee(contract_hours_per_month=None))


def test_full_time_rejects_hourly_wage() -> None:
    with pytest.raises(ValidationError, match="hourly_wage_eur must be None"):
        Employee.model_validate(_employee(hourly_wage_eur=13.90))


def test_part_time_requires_positive_contract_hours() -> None:
    with pytest.raises(ValidationError, match="contract_hours_per_month must be > 0"):
        Employee.model_validate(_employee(contract_type="part_time", contract_hours_per_month=-1))


def test_mini_job_requires_positive_wage() -> None:
    with pytest.raises(ValidationError, match="hourly_wage_eur must be > 0"):
        Employee.model_validate(
            _employee(
                contract_type="mini_job",
                contract_hours_per_month=None,
                hourly_wage_eur=0,
            )
        )


def test_mini_job_rejects_contract_hours() -> None:
    with pytest.raises(ValidationError, match="contract_hours_per_month must be None"):
        Employee.model_validate(
            _employee(
                contract_type="mini_job",
                contract_hours_per_month=80,
                hourly_wage_eur=13.90,
            )
        )


def test_mini_job_requires_zero_hour_balance() -> None:
    with pytest.raises(ValidationError, match="hour_balance_min must be 0"):
        Employee.model_validate(
            _employee(
                contract_type="mini_job",
                contract_hours_per_month=None,
                hourly_wage_eur=13.90,
                hour_balance_min=60,
            )
        )


def test_empty_qualifications_rejected() -> None:
    with pytest.raises(ValidationError, match="qualifications must be non-empty"):
        Employee.model_validate(_employee(qualifications=[]))


def test_duplicate_qualifications_rejected() -> None:
    with pytest.raises(ValidationError, match="qualifications must not contain duplicates"):
        Employee.model_validate(_employee(qualifications=["cook", "cook"]))


def test_empty_allowed_venues_rejected() -> None:
    with pytest.raises(ValidationError, match="allowed_venues must be non-empty"):
        Employee.model_validate(_employee(allowed_venues=[]))


def test_duplicate_allowed_venues_rejected() -> None:
    with pytest.raises(ValidationError, match="allowed_venues must not contain duplicates"):
        Employee.model_validate(_employee(allowed_venues=["restaurant", "restaurant"]))


def test_empty_available_weekdays_rejected() -> None:
    with pytest.raises(ValidationError, match="available_weekdays must be non-empty"):
        Employee.model_validate(_employee(available_weekdays=[]))


def test_duplicate_available_weekdays_rejected() -> None:
    with pytest.raises(ValidationError, match="available_weekdays must not contain duplicates"):
        Employee.model_validate(_employee(available_weekdays=["mon", "mon"]))


def test_duplicate_wish_dates_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate dates"):
        Employee.model_validate(
            _employee(
                wishes=[
                    {"on_date": "2026-12-07", "kind": "day_off"},
                    {"on_date": "2026-12-07", "kind": "day_off"},
                ]
            )
        )


def test_unique_wish_dates_accepted() -> None:
    employee = Employee.model_validate(
        _employee(
            wishes=[
                {"on_date": "2026-12-07", "kind": "day_off"},
                {"on_date": "2026-12-08", "kind": "day_off"},
            ]
        )
    )
    assert employee.wishes == [
        Wish(on_date=date(2026, 12, 7), kind=WishKind.day_off),
        Wish(on_date=date(2026, 12, 8), kind=WishKind.day_off),
    ]


def test_qualification_not_a_role_is_not_rejected_by_employee_model() -> None:
    # Employee itself does not check roles against a config (that is
    # check_staff_data's job, HR-2/HR-4); it only checks shape and type rules.
    employee = Employee.model_validate(_employee(qualifications=["not_a_real_role"]))
    assert employee.qualifications == ["not_a_real_role"]


def _absence(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "employee_id": "kitchen-01",
        "start_date": "2026-12-10",
        "end_date": "2026-12-12",
        "kind": "holiday",
    }
    base.update(overrides)
    return base


def test_valid_absence_accepted() -> None:
    absence = Absence.model_validate(_absence())
    assert absence.kind == AbsenceKind.holiday


def test_single_day_absence_accepted() -> None:
    absence = Absence.model_validate(_absence(end_date="2026-12-10"))
    assert absence.start_date == absence.end_date


def test_end_before_start_rejected() -> None:
    with pytest.raises(ValidationError, match="end_date must not be before"):
        Absence.model_validate(_absence(start_date="2026-12-12", end_date="2026-12-10"))


def test_absence_has_no_reason_field() -> None:
    with pytest.raises(ValidationError):
        Absence.model_validate(_absence(reason="sick"))
