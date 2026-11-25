from __future__ import annotations

from datetime import time

import pytest
from pydantic import ValidationError

from shift_planner.domain.models import (
    AreaConfig,
    BreakRule,
    EventAreaStaffing,
    EventStaffing,
    LabourLawProfile,
    PlanningScope,
    ShiftTemplate,
    ShortenedRest,
    Weekday,
)


def _template(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "t1",
        "weekdays": ["mon"],
        "start": "10:00",
        "end": "15:00",
        "area": "service",
        "role": "station",
        "headcount": 1,
    }
    base.update(overrides)
    return base


def test_weekday_day_index_monday_is_zero() -> None:
    assert Weekday.mon.day_index == 0
    assert Weekday.sun.day_index == 6


def test_duration_min_same_day() -> None:
    template = ShiftTemplate.model_validate(_template(start="10:00", end="15:00"))
    assert template.duration_min == 5 * 60


def test_duration_min_after_midnight() -> None:
    template = ShiftTemplate.model_validate(_template(start="22:00", end="02:00"))
    assert template.duration_min == 4 * 60


def test_end_equal_to_start_is_rejected() -> None:
    with pytest.raises(ValidationError, match="must not equal start"):
        ShiftTemplate.model_validate(_template(start="10:00", end="10:00"))


def test_unquoted_time_int_is_rejected_with_clear_message() -> None:
    with pytest.raises(ValidationError, match="HH:MM"):
        ShiftTemplate.model_validate(_template(start=600))


def test_empty_weekdays_rejected() -> None:
    with pytest.raises(ValidationError, match="non-empty"):
        ShiftTemplate.model_validate(_template(weekdays=[]))


def test_duplicate_weekdays_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicates"):
        ShiftTemplate.model_validate(_template(weekdays=["mon", "mon"]))


def test_headcount_below_one_rejected() -> None:
    with pytest.raises(ValidationError):
        ShiftTemplate.model_validate(_template(headcount=0))


def _event_staffing(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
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
    }
    base.update(overrides)
    return base


def test_event_area_staffing_neither_number_set_rejected() -> None:
    with pytest.raises(ValidationError, match="exactly one of"):
        EventAreaStaffing.model_validate({"role": "cook"})


def test_event_area_staffing_both_numbers_set_rejected() -> None:
    with pytest.raises(ValidationError, match="exactly one of"):
        EventAreaStaffing.model_validate(
            {"role": "cook", "guests_per_staff": 40, "fixed_headcount": 1}
        )


def test_event_area_staffing_guests_per_staff_below_one_rejected() -> None:
    with pytest.raises(ValidationError, match="must be >= 1"):
        EventAreaStaffing.model_validate({"role": "cook", "guests_per_staff": 0})


def test_event_area_staffing_fixed_headcount_below_one_rejected() -> None:
    with pytest.raises(ValidationError, match="must be >= 1"):
        EventAreaStaffing.model_validate({"role": "cook", "fixed_headcount": 0})


def test_event_staffing_areas_empty_rejected() -> None:
    with pytest.raises(ValidationError, match="non-empty"):
        EventStaffing.model_validate(_event_staffing(areas={}))


def _labour_law(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "daily_max_min": 600,
        "rest_min": 660,
        "shortened_rest": None,
        "breaks": [
            {"worked_more_than_min": 360, "break_min": 30},
            {"worked_more_than_min": 540, "break_min": 45},
        ],
        "split_break_max_min": 180,
        "split_span_max_min": 540,
        "split_span_includes_break": True,
        "mini_job_monthly_cap_eur": 603,
    }
    base.update(overrides)
    return base


def test_break_thresholds_strictly_increasing_accepted() -> None:
    law = LabourLawProfile.model_validate(_labour_law())
    assert [b.worked_more_than_min for b in law.breaks] == [360, 540]


def test_break_thresholds_not_increasing_rejected() -> None:
    with pytest.raises(ValidationError, match="strictly increasing"):
        LabourLawProfile.model_validate(
            _labour_law(
                breaks=[
                    {"worked_more_than_min": 540, "break_min": 45},
                    {"worked_more_than_min": 360, "break_min": 30},
                ]
            )
        )


def test_break_thresholds_duplicate_rejected() -> None:
    with pytest.raises(ValidationError, match="strictly increasing"):
        LabourLawProfile.model_validate(
            _labour_law(
                breaks=[
                    {"worked_more_than_min": 360, "break_min": 30},
                    {"worked_more_than_min": 360, "break_min": 45},
                ]
            )
        )


def test_labour_law_non_positive_values_rejected() -> None:
    with pytest.raises(ValidationError, match="must be > 0"):
        LabourLawProfile.model_validate(_labour_law(daily_max_min=0))


def test_break_rule_non_positive_values_rejected() -> None:
    with pytest.raises(ValidationError, match="must be > 0"):
        BreakRule.model_validate({"worked_more_than_min": 0, "break_min": 30})


def test_time_object_passed_through() -> None:
    template = ShiftTemplate.model_validate(_template(start=time(10, 0)))
    assert template.start == time(10, 0)


def test_malformed_time_string_rejected() -> None:
    with pytest.raises(ValidationError, match="HH:MM"):
        ShiftTemplate.model_validate(_template(start="10-00"))


def test_out_of_range_time_rejected() -> None:
    with pytest.raises(ValidationError, match="HH:MM"):
        ShiftTemplate.model_validate(_template(start="25:00"))


def test_area_config_empty_roles_rejected() -> None:
    with pytest.raises(ValidationError, match="non-empty"):
        AreaConfig.model_validate({"area": "kitchen", "roles": []})


def test_area_config_duplicate_roles_rejected() -> None:
    with pytest.raises(ValidationError, match="unique"):
        AreaConfig.model_validate({"area": "kitchen", "roles": ["cook", "cook"]})


def test_planning_scope_empty_areas_rejected() -> None:
    with pytest.raises(ValidationError, match="non-empty"):
        PlanningScope.model_validate({"id": "s1", "name": "Scope", "areas": []})


def test_event_staffing_lead_excluded_roles_empty_rejected() -> None:
    with pytest.raises(ValidationError, match="non-empty"):
        EventStaffing.model_validate(_event_staffing(lead_excluded_roles=[]))


def test_event_staffing_lead_excluded_roles_duplicate_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicates"):
        EventStaffing.model_validate(_event_staffing(lead_excluded_roles=["station", "station"]))


def test_event_staffing_lead_role_in_excluded_roles_rejected() -> None:
    with pytest.raises(ValidationError, match="must not be in lead_excluded_roles"):
        EventStaffing.model_validate(_event_staffing(lead_excluded_roles=["service_lead"]))


def test_shortened_rest_non_positive_rest_min_rejected() -> None:
    with pytest.raises(ValidationError, match="rest_min must be > 0"):
        ShortenedRest.model_validate({"rest_min": 0, "compensation_rest_min": 720})


def test_shortened_rest_non_positive_compensation_rejected() -> None:
    with pytest.raises(ValidationError, match="compensation_rest_min must be > 0"):
        ShortenedRest.model_validate({"rest_min": 600, "compensation_rest_min": 0})


def test_break_rule_non_positive_break_min_rejected() -> None:
    with pytest.raises(ValidationError, match="break_min must be > 0"):
        BreakRule.model_validate({"worked_more_than_min": 360, "break_min": 0})
