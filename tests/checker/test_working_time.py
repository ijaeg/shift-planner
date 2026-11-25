from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from shift_planner.checker import check_rota
from shift_planner.checker.working_time import check_hr7, check_hr8, check_hr9, working_minutes
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.models import Area, LabourLawProfile
from shift_planner.domain.planning import Assignment, Event, Rota, ShiftInstance, ShiftSource
from shift_planner.domain.staff import Employee

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_START = date(2026, 12, 7)  # a Monday


def _shift(
    shift_id: str, starts_at: datetime, ends_at: datetime, **overrides: object
) -> ShiftInstance:
    base: dict[str, object] = {
        "id": shift_id,
        "venue_id": "v1",
        "on_date": starts_at.date(),
        "starts_at": starts_at,
        "ends_at": ends_at,
        "area": Area.service,
        "role": "station",
        "headcount": 1,
        "requires_qualification": None,
        "source": ShiftSource.template,
        "event_id": None,
    }
    base.update(overrides)
    return ShiftInstance.model_validate(base)


def _employee(**overrides: object) -> Employee:
    base: dict[str, object] = {
        "id": "e1",
        "pseudonym": "Anna K.",
        "area": Area.service,
        "qualifications": ["station"],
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


def _mini_job_employee(**overrides: object) -> Employee:
    base: dict[str, object] = {
        "id": "m1",
        "pseudonym": "Mini J.",
        "area": Area.service,
        "qualifications": ["station"],
        "allowed_venues": ["v1"],
        "contract_type": "mini_job",
        "contract_hours_per_month": None,
        "hourly_wage_eur": 13.90,
        "hour_balance_min": 0,
        "available_weekdays": ["mon"],
        "wishes": [],
    }
    base.update(overrides)
    return Employee.model_validate(base)


def _assignment(shift_id: str, employee_id: str | None) -> Assignment:
    return Assignment.model_validate({"shift_id": shift_id, "employee_id": employee_id})


def _rota(assignments: list[Assignment], **overrides: object) -> Rota:
    base: dict[str, object] = {
        "scope_id": "all",
        "week_start": WEEK_START,
        "assignments": assignments,
        "status": "proposed",
        "version": 1,
    }
    base.update(overrides)
    return Rota.model_validate(base)


def _labour_law(**overrides: object) -> LabourLawProfile:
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
        "split_span_includes_break": False,
        "mini_job_monthly_cap_eur": 603,
    }
    base.update(overrides)
    return LabourLawProfile.model_validate(base)


def _three_venues_config() -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / "three_venues.yaml")


def _single_venue_config() -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / "single_venue.yaml")


def _shifts_by_id(
    config: PlanningConfig, scope_id: str, events: list[Event] | None = None
) -> dict[str, ShiftInstance]:
    shifts = build_shift_instances(config, scope_id, WEEK_START, events or [])
    return {shift.id: shift for shift in shifts}


# --- working_minutes: statutory break deduction (A-12) ----------------------


@pytest.mark.parametrize(
    ("duration_min", "expected"),
    [
        (300, 300),
        (330, 330),
        (360, 360),
        (390, 360),
        (480, 450),
        (540, 510),
        (570, 540),
        (600, 555),
    ],
)
def test_working_minutes_three_venues_breaks(duration_min: int, expected: int) -> None:
    labour_law = _labour_law()
    starts_at = datetime(2026, 12, 7, 8, 0)
    shift = _shift("s1", starts_at, starts_at + timedelta(minutes=duration_min))
    assert working_minutes(shift, labour_law) == expected


# --- HR-7 / HR-8: config-based split-shift and daily-max cases --------------


def test_hr7_and_hr8_fire_for_service_lunch_plus_evening_split() -> None:
    config = _three_venues_config()
    shifts_by_id = _shifts_by_id(config, "service")
    s1 = "restaurant:lunch_station_1:2026-12-07"
    s2 = "restaurant:evening_station_mon_wed:2026-12-07"
    rota = _rota([_assignment(s1, "e1"), _assignment(s2, "e1")])

    hr7 = check_hr7(rota, shifts_by_id, config.labour_law)
    assert len(hr7) == 1
    assert "10 h 30 min" in hr7[0].message
    assert "9 h 00 min" in hr7[0].message

    hr8 = check_hr8(rota, shifts_by_id, config.labour_law)
    assert len(hr8) == 1
    assert "10 h 30 min" in hr8[0].message
    assert "10 h 00 min" in hr8[0].message


def test_hr7_fires_without_hr8_for_kitchen_split() -> None:
    config = _three_venues_config()
    shifts_by_id = _shifts_by_id(config, "kitchen")
    s1 = "restaurant:lunch_cook_2:2026-12-07"
    s2 = "restaurant:evening_cook_mon_wed:2026-12-07"
    rota = _rota([_assignment(s1, "e1"), _assignment(s2, "e1")])

    hr7 = check_hr7(rota, shifts_by_id, config.labour_law)
    assert len(hr7) == 1
    assert "9 h 30 min" in hr7[0].message

    assert check_hr8(rota, shifts_by_id, config.labour_law) == []


def test_hr7_and_hr8_pass_for_shorter_service_split() -> None:
    config = _three_venues_config()
    shifts_by_id = _shifts_by_id(config, "service")
    s1 = "restaurant:lunch_station_2:2026-12-07"
    s2 = "restaurant:evening_station_mon_wed:2026-12-07"
    rota = _rota([_assignment(s1, "e1"), _assignment(s2, "e1")])

    assert check_hr7(rota, shifts_by_id, config.labour_law) == []
    assert check_hr8(rota, shifts_by_id, config.labour_law) == []


def test_hr7_gap_violation_against_an_event_shift() -> None:
    config = _three_venues_config()
    event = Event(
        id="ev1",
        venue_id="restaurant",
        on_date=date(2026, 12, 7),
        start="19:00",
        end="23:00",
        guests=30,
        kind="test",
    )
    shifts_by_id = _shifts_by_id(config, "service", events=[event])
    s1 = "restaurant:lunch_station_1:2026-12-07"
    s2 = "ev1:service"
    assert s2 in shifts_by_id
    rota = _rota([_assignment(s1, "e1"), _assignment(s2, "e1")])

    hr7 = check_hr7(rota, shifts_by_id, config.labour_law)
    assert len(hr7) == 1
    assert "4 h 00 min" in hr7[0].message
    assert "3 h 00 min" in hr7[0].message

    assert check_hr8(rota, shifts_by_id, config.labour_law) == []


def test_hr7_split_span_respects_includes_break_flag() -> None:
    part1 = _shift("p1", datetime(2026, 12, 7, 10, 0), datetime(2026, 12, 7, 14, 0))
    part2 = _shift("p2", datetime(2026, 12, 7, 16, 0), datetime(2026, 12, 7, 21, 0))
    shifts_by_id = {"p1": part1, "p2": part2}
    rota = _rota([_assignment("p1", "e1"), _assignment("p2", "e1")])

    includes_break = _labour_law(
        split_span_includes_break=True,
        split_span_max_min=540,
        split_break_max_min=180,
        breaks=[{"worked_more_than_min": 360, "break_min": 30}],
    )
    violations = check_hr7(rota, shifts_by_id, includes_break)
    assert len(violations) == 1
    assert "11 h 00 min" in violations[0].message

    excludes_break = _labour_law(
        split_span_includes_break=False,
        split_span_max_min=540,
        split_break_max_min=180,
        breaks=[{"worked_more_than_min": 360, "break_min": 30}],
    )
    assert check_hr7(rota, shifts_by_id, excludes_break) == []


def test_hr7_and_hr8_skip_overlapping_parts() -> None:
    part1 = _shift("p1", datetime(2026, 12, 7, 10, 0), datetime(2026, 12, 7, 15, 0))
    part2 = _shift("p2", datetime(2026, 12, 7, 14, 0), datetime(2026, 12, 7, 18, 0))
    shifts_by_id = {"p1": part1, "p2": part2}
    rota = _rota([_assignment("p1", "e1"), _assignment("p2", "e1")])
    labour_law = _labour_law()

    assert check_hr7(rota, shifts_by_id, labour_law) == []
    assert check_hr8(rota, shifts_by_id, labour_law) == []


def test_hr8_daily_rolling_window_across_midnight() -> None:
    config = _three_venues_config()
    shifts_by_id = _shifts_by_id(config, "service")
    s_mon = "restaurant:evening_station_mon_wed:2026-12-07"
    s_tue_early = "restaurant:lunch_station_1:2026-12-08"

    rota = _rota([_assignment(s_mon, "e1"), _assignment(s_tue_early, "e1")])
    violations = check_hr8(rota, shifts_by_id, config.labour_law)
    daily_violations = [v for v in violations if "daily working time" in v.message]
    rest_violations = [v for v in violations if "daily working time" not in v.message]
    assert len(daily_violations) == 1
    assert "10 h 30 min" in daily_violations[0].message
    assert rest_violations == []

    s_tue_later = "restaurant:lunch_station_2:2026-12-08"
    rota2 = _rota([_assignment(s_mon, "e1"), _assignment(s_tue_later, "e1")])
    assert check_hr8(rota2, shifts_by_id, config.labour_law) == []


# --- HR-8: fixed test case spec §10 / AC-4.4, via check_rota -----------------


def _ac44_config() -> PlanningConfig:
    data = {
        "areas": [
            {"area": "kitchen", "roles": ["cook"]},
            {"area": "service", "roles": ["service_lead", "runner", "station"]},
            {"area": "dishwashing", "roles": ["dishwasher"]},
        ],
        "extra_qualifications": ["event_lead"],
        "venues": [
            {
                "id": "evhall",
                "name": "Fixture Event Hall",
                "type": "event_only",
                "opening_hours": {},
                "shift_templates": [],
            },
            {
                "id": "venue2",
                "name": "Fixture Venue",
                "type": "fixed_hours",
                "opening_hours": {"fri": {"open": "08:00", "close": "18:00"}},
                "shift_templates": [
                    {
                        "id": "runner_fri",
                        "weekdays": ["fri"],
                        "start": "10:00",
                        "end": "15:00",
                        "area": "service",
                        "role": "runner",
                        "headcount": 1,
                    }
                ],
            },
        ],
        "planning_scopes": [
            {"id": "all", "name": "All", "areas": ["kitchen", "service", "dishwashing"]}
        ],
        "event_staffing": {
            "areas": {
                "kitchen": {"role": "cook", "fixed_headcount": 1},
                "service": {"role": "runner", "guests_per_staff": 30},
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
            "breaks": [
                {"worked_more_than_min": 360, "break_min": 30},
                {"worked_more_than_min": 540, "break_min": 45},
            ],
            "split_break_max_min": 180,
            "split_span_max_min": 540,
            "split_span_includes_break": False,
            "mini_job_monthly_cap_eur": 603,
        },
    }
    return PlanningConfig.model_validate(data)


def test_ac44_event_lead_rest_and_daily_max_via_check_rota() -> None:
    config = _ac44_config()
    event = Event(
        id="ev1",
        venue_id="evhall",
        on_date=date(2026, 12, 10),  # Thursday
        start="18:00",
        end="02:00",
        guests=30,
        kind="test",
    )
    employee = Employee.model_validate(
        {
            "id": "lead1",
            "pseudonym": "Lead One",
            "area": "service",
            "qualifications": ["service_lead", "runner", "event_lead"],
            "allowed_venues": ["evhall", "venue2"],
            "contract_type": "full_time",
            "contract_hours_per_month": 160,
            "hourly_wage_eur": None,
            "hour_balance_min": 0,
            "available_weekdays": ["thu", "fri"],
            "wishes": [],
        }
    )

    lead_shift_id = "ev1:lead"
    runner_shift_id = "venue2:runner_fri:2026-12-11"  # Friday

    shifts = build_shift_instances(config, "all", WEEK_START, [event])
    assignments = [
        Assignment(
            shift_id=shift.id,
            employee_id="lead1" if shift.id in (lead_shift_id, runner_shift_id) else None,
        )
        for shift in shifts
        for _ in range(shift.headcount)
    ]
    rota = Rota(
        scope_id="all",
        week_start=WEEK_START,
        assignments=assignments,
        status="proposed",
        version=1,
    )

    violations = check_rota(rota, config=config, employees=[employee], absences=[], events=[event])

    assert len(violations) == 2
    assert all(v.rule_id == "HR-8" for v in violations)

    daily = next(v for v in violations if v.shift_id == lead_shift_id)
    assert "12 h 30 min" in daily.message
    assert "10 h 00 min" in daily.message

    rest = next(v for v in violations if v.shift_id == runner_shift_id)
    assert "8 h 00 min" in rest.message
    assert "11 h 00 min" in rest.message


# --- HR-8: shortened rest with compensation in the same week ----------------


def test_hr8_shortened_rest_compensated_in_same_week_passes() -> None:
    config = _single_venue_config()
    day1 = _shift(
        "d1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 9, 0), on_date=date(2026, 12, 7)
    )
    day2 = _shift(
        "d2",
        datetime(2026, 12, 7, 19, 30),
        datetime(2026, 12, 7, 20, 30),
        on_date=date(2026, 12, 8),
    )
    day3 = _shift(
        "d3", datetime(2026, 12, 8, 8, 30), datetime(2026, 12, 8, 9, 30), on_date=date(2026, 12, 9)
    )
    shifts_by_id = {shift.id: shift for shift in (day1, day2, day3)}
    rota = _rota([_assignment("d1", "e1"), _assignment("d2", "e1"), _assignment("d3", "e1")])

    assert check_hr8(rota, shifts_by_id, config.labour_law) == []


def test_hr8_shortened_rest_without_compensation_fires() -> None:
    config = _single_venue_config()
    day1 = _shift(
        "d1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 9, 0), on_date=date(2026, 12, 7)
    )
    day2 = _shift(
        "d2",
        datetime(2026, 12, 7, 19, 30),
        datetime(2026, 12, 7, 20, 30),
        on_date=date(2026, 12, 8),
    )
    shifts_by_id = {shift.id: shift for shift in (day1, day2)}
    rota = _rota([_assignment("d1", "e1"), _assignment("d2", "e1")])

    violations = check_hr8(rota, shifts_by_id, config.labour_law)
    assert len(violations) == 1
    assert "10 h 30 min" in violations[0].message
    assert "12 h 00 min" in violations[0].message


def test_hr8_rest_below_floor_fires() -> None:
    config = _single_venue_config()
    day1 = _shift(
        "d1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 9, 0), on_date=date(2026, 12, 7)
    )
    day2 = _shift(
        "d2",
        datetime(2026, 12, 7, 18, 30),
        datetime(2026, 12, 7, 19, 30),
        on_date=date(2026, 12, 8),
    )
    shifts_by_id = {shift.id: shift for shift in (day1, day2)}
    rota = _rota([_assignment("d1", "e1"), _assignment("d2", "e1")])

    violations = check_hr8(rota, shifts_by_id, config.labour_law)
    assert len(violations) == 1
    assert "9 h 30 min" in violations[0].message
    assert "10 h 00 min" in violations[0].message


def test_hr8_rest_without_shortened_rest_uses_full_rest_min() -> None:
    config = _three_venues_config()
    day1 = _shift(
        "d1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 9, 0), on_date=date(2026, 12, 7)
    )
    day2 = _shift(
        "d2",
        datetime(2026, 12, 7, 19, 30),
        datetime(2026, 12, 7, 20, 30),
        on_date=date(2026, 12, 8),
    )
    shifts_by_id = {shift.id: shift for shift in (day1, day2)}
    rota = _rota([_assignment("d1", "e1"), _assignment("d2", "e1")])

    violations = check_hr8(rota, shifts_by_id, config.labour_law)
    assert len(violations) == 1
    assert "10 h 30 min" in violations[0].message
    assert "11 h 00 min" in violations[0].message


# --- HR-8: previous_work_end adds one more rest of the week ------------------


def test_check_rota_previous_work_end_adds_virtual_rest() -> None:
    config = _three_venues_config()
    employee = Employee.model_validate(
        {
            "id": "e1",
            "pseudonym": "Mon Only",
            "area": "service",
            "qualifications": ["station"],
            "allowed_venues": ["restaurant"],
            "contract_type": "full_time",
            "contract_hours_per_month": 160,
            "hourly_wage_eur": None,
            "hour_balance_min": 0,
            "available_weekdays": ["mon"],
            "wishes": [],
        }
    )
    target_shift_id = "restaurant:lunch_station_1:2026-12-07"
    shifts = build_shift_instances(config, "service", WEEK_START, [])
    assignments = [
        Assignment(shift_id=shift.id, employee_id="e1" if shift.id == target_shift_id else None)
        for shift in shifts
        for _ in range(shift.headcount)
    ]
    rota = Rota(
        scope_id="service",
        week_start=WEEK_START,
        assignments=assignments,
        status="proposed",
        version=1,
    )

    short_rest = check_rota(
        rota,
        config=config,
        employees=[employee],
        absences=[],
        events=[],
        previous_work_end={"e1": datetime(2026, 12, 7, 2, 0)},
    )
    assert len(short_rest) == 1
    assert short_rest[0].rule_id == "HR-8"
    assert "8 h 00 min" in short_rest[0].message

    long_rest = check_rota(
        rota,
        config=config,
        employees=[employee],
        absences=[],
        events=[],
        previous_work_end={"e1": datetime(2026, 12, 6, 22, 0)},
    )
    assert long_rest == []

    omitted = check_rota(rota, config=config, employees=[employee], absences=[], events=[])
    assert omitted == []


# --- HR-9: mini-job earnings cap ---------------------------------------------


def test_hr9_two_shifts_within_cap_passes() -> None:
    labour_law = _labour_law()
    employee = _mini_job_employee()
    s1 = _shift("s1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 13, 0))  # 300 min
    s2 = _shift("s2", datetime(2026, 12, 8, 8, 0), datetime(2026, 12, 8, 13, 0))  # 300 min
    shifts_by_id = {"s1": s1, "s2": s2}
    rota = _rota([_assignment("s1", "m1"), _assignment("s2", "m1")])

    assert check_hr9(rota, shifts_by_id, {"m1": employee}, labour_law) == []


def test_hr9_one_minute_over_cap_fires() -> None:
    labour_law = _labour_law()
    employee = _mini_job_employee()
    s1 = _shift("s1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 13, 0))  # 300 min
    s2 = _shift("s2", datetime(2026, 12, 8, 8, 0), datetime(2026, 12, 8, 13, 1))  # 301 min
    shifts_by_id = {"s1": s1, "s2": s2}
    rota = _rota([_assignment("s1", "m1"), _assignment("s2", "m1")])

    violations = check_hr9(rota, shifts_by_id, {"m1": employee}, labour_law)
    assert len(violations) == 1


def test_hr9_message_reports_earnings_and_cap_share() -> None:
    labour_law = _labour_law()
    employee = _mini_job_employee()
    s1 = _shift("s1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 13, 30))  # 330 min
    s2 = _shift("s2", datetime(2026, 12, 8, 8, 0), datetime(2026, 12, 8, 13, 30))  # 330 min
    shifts_by_id = {"s1": s1, "s2": s2}
    rota = _rota([_assignment("s1", "m1"), _assignment("s2", "m1")])

    violations = check_hr9(rota, shifts_by_id, {"m1": employee}, labour_law)
    assert len(violations) == 1
    assert "152.90 EUR" in violations[0].message
    assert "139.15 EUR" in violations[0].message
    assert violations[0].shift_id is None
    assert violations[0].employee_id == "m1"


def test_hr9_full_time_employee_is_ignored() -> None:
    labour_law = _labour_law()
    employee = _employee()
    s1 = _shift("s1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 19, 0))  # 660 min
    shifts_by_id = {"s1": s1}
    rota = _rota([_assignment("s1", "e1")])

    assert check_hr9(rota, shifts_by_id, {"e1": employee}, labour_law) == []


def test_hr9_external_assignment_is_ignored() -> None:
    labour_law = _labour_law()
    s1 = _shift("s1", datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 13, 0))
    shifts_by_id = {"s1": s1}
    rota = _rota([_assignment("s1", None)])

    assert check_hr9(rota, shifts_by_id, {}, labour_law) == []
