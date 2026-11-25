from __future__ import annotations

import pytest

from shift_planner.config.schema import PlanningConfig
from shift_planner.data.consistency import StaffDataError, check_staff_data
from shift_planner.domain.staff import Absence, Employee


def _config() -> PlanningConfig:
    return PlanningConfig.model_validate(
        {
            "areas": [
                {"area": "kitchen", "roles": ["head_chef", "cook"]},
                {"area": "service", "roles": ["service_lead", "station"]},
                {"area": "dishwashing", "roles": ["dishwasher"]},
            ],
            "extra_qualifications": ["bar_strong", "event_lead"],
            "venues": [
                {
                    "id": "v1",
                    "name": "Venue One",
                    "type": "fixed_hours",
                    "opening_hours": {"mon": {"open": "10:00", "close": "20:00"}},
                    "shift_templates": [
                        {
                            "id": "t1",
                            "weekdays": ["mon"],
                            "start": "10:00",
                            "end": "18:00",
                            "area": "service",
                            "role": "station",
                            "headcount": 1,
                        }
                    ],
                },
                {
                    "id": "v2",
                    "name": "Venue Two",
                    "type": "event_only",
                    "opening_hours": {},
                    "shift_templates": [],
                },
            ],
            "planning_scopes": [
                {"id": "s1", "name": "Scope One", "areas": ["service"]},
                {"id": "s2", "name": "Scope Two", "areas": ["kitchen", "dishwashing"]},
            ],
            "event_staffing": {
                "areas": {
                    "kitchen": {"role": "cook", "guests_per_staff": 40},
                    "service": {"role": "station", "guests_per_staff": 30},
                    "dishwashing": {"role": "dishwasher", "fixed_headcount": 1},
                },
                "lead_area": "service",
                "lead_role": "service_lead",
                "lead_qualification": "event_lead",
                "lead_excluded_roles": ["station"],
                "latest_end": "02:00",
            },
            "labour_law": {
                "daily_max_min": 600,
                "rest_min": 660,
                "shortened_rest": None,
                "breaks": [{"worked_more_than_min": 360, "break_min": 30}],
                "split_break_max_min": 180,
                "split_span_max_min": 540,
                "split_span_includes_break": True,
                "mini_job_monthly_cap_eur": 603,
            },
        }
    )


def _employee(**overrides: object) -> Employee:
    base: dict[str, object] = {
        "id": "kitchen-01",
        "pseudonym": "Anna K.",
        "area": "kitchen",
        "qualifications": ["cook"],
        "allowed_venues": ["v1"],
        "contract_type": "full_time",
        "contract_hours_per_month": 160,
        "hourly_wage_eur": None,
        "hour_balance_min": 0,
        "available_weekdays": ["mon"],
        "wishes": [],
    }
    base.update(overrides)
    return Employee.model_validate(base)


def test_valid_data_passes() -> None:
    employees = [_employee()]
    absences = [
        Absence.model_validate(
            {
                "employee_id": "kitchen-01",
                "start_date": "2026-12-10",
                "end_date": "2026-12-12",
                "kind": "holiday",
            }
        )
    ]
    check_staff_data(_config(), employees, absences)


def test_duplicate_employee_id_fires() -> None:
    employees = [_employee(id="kitchen-01"), _employee(id="kitchen-01", pseudonym="Mara K.")]
    with pytest.raises(StaffDataError, match="employee id 'kitchen-01' is not unique"):
        check_staff_data(_config(), employees, [])


def test_duplicate_pseudonym_fires() -> None:
    employees = [
        _employee(id="kitchen-01", pseudonym="Anna K."),
        _employee(id="kitchen-02", pseudonym="Anna K."),
    ]
    with pytest.raises(StaffDataError, match="pseudonym 'Anna K.' is not unique"):
        check_staff_data(_config(), employees, [])


def test_qualification_not_a_known_role_or_extra_fires() -> None:
    employees = [_employee(qualifications=["imaginary_role"])]
    with pytest.raises(StaffDataError, match="qualification 'imaginary_role'"):
        check_staff_data(_config(), employees, [])


def test_qualification_without_own_area_role_fires() -> None:
    employees = [_employee(qualifications=["bar_strong"])]
    with pytest.raises(StaffDataError, match="no qualification that is a role of"):
        check_staff_data(_config(), employees, [])


def test_qualification_with_only_own_area_role_passes() -> None:
    employees = [_employee(qualifications=["cook"])]
    check_staff_data(_config(), employees, [])


def test_qualification_own_area_plus_extra_passes() -> None:
    employees = [_employee(area="service", qualifications=["station", "bar_strong"])]
    check_staff_data(_config(), employees, [])


def test_unknown_allowed_venue_fires() -> None:
    employees = [_employee(allowed_venues=["unknown_venue"])]
    with pytest.raises(StaffDataError, match="unknown venue id 'unknown_venue'"):
        check_staff_data(_config(), employees, [])


def test_absence_unknown_employee_id_fires() -> None:
    absences = [
        Absence.model_validate(
            {
                "employee_id": "ghost-01",
                "start_date": "2026-12-10",
                "end_date": "2026-12-12",
                "kind": "holiday",
            }
        )
    ]
    with pytest.raises(StaffDataError, match="unknown employee id 'ghost-01'"):
        check_staff_data(_config(), [_employee()], absences)


def test_overlapping_absences_for_same_employee_fires() -> None:
    absences = [
        Absence.model_validate(
            {
                "employee_id": "kitchen-01",
                "start_date": "2026-12-10",
                "end_date": "2026-12-12",
                "kind": "holiday",
            }
        ),
        Absence.model_validate(
            {
                "employee_id": "kitchen-01",
                "start_date": "2026-12-12",
                "end_date": "2026-12-14",
                "kind": "unavailable",
            }
        ),
    ]
    with pytest.raises(StaffDataError, match="overlap"):
        check_staff_data(_config(), [_employee()], absences)


def test_non_overlapping_absences_for_same_employee_pass() -> None:
    absences = [
        Absence.model_validate(
            {
                "employee_id": "kitchen-01",
                "start_date": "2026-12-10",
                "end_date": "2026-12-11",
                "kind": "holiday",
            }
        ),
        Absence.model_validate(
            {
                "employee_id": "kitchen-01",
                "start_date": "2026-12-12",
                "end_date": "2026-12-13",
                "kind": "unavailable",
            }
        ),
    ]
    check_staff_data(_config(), [_employee()], absences)


def test_multiple_problems_all_listed() -> None:
    employees = [_employee(id="kitchen-01"), _employee(id="kitchen-01", pseudonym="Mara K.")]
    absences = [
        Absence.model_validate(
            {
                "employee_id": "ghost-01",
                "start_date": "2026-12-10",
                "end_date": "2026-12-12",
                "kind": "holiday",
            }
        )
    ]
    with pytest.raises(StaffDataError) as exc_info:
        check_staff_data(_config(), employees, absences)
    message = str(exc_info.value)
    assert "not unique" in message
    assert "unknown employee id" in message
