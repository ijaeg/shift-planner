from __future__ import annotations

import ast
import logging
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import langsmith
import pytest

from shift_planner.checker import check_rota
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Assignment, Event, Rota
from shift_planner.domain.staff import Absence, Employee
from shift_planner.solver import SolveResult, SolveStatus, solve_week, weekly_target_minutes

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_START = date(2026, 12, 7)  # a Monday


def _solve(
    config: PlanningConfig,
    scope_id: str,
    *,
    employees: list[Employee],
    absences: list[Absence] | None = None,
    events: list[Event] | None = None,
    previous_work_end: Mapping[str, datetime] | None = None,
    fixed_assignments: list[Assignment] | None = None,
) -> SolveResult:
    return solve_week(
        config,
        scope_id,
        WEEK_START,
        employees=employees,
        absences=absences or [],
        events=events or [],
        previous_work_end=previous_work_end,
        fixed_assignments=fixed_assignments,
        time_limit_s=10.0,
        num_workers=1,
        random_seed=0,
    )


def _employee(**overrides: object) -> Employee:
    base: dict[str, object] = {
        "id": "ft1",
        "pseudonym": "Full T.",
        "area": "service",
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


def _mini_job(**overrides: object) -> Employee:
    base: dict[str, object] = {
        "id": "m1",
        "pseudonym": "Mini J.",
        "area": "service",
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


def _config(shift_templates: list[dict[str, object]], **overrides: object) -> PlanningConfig:
    base: dict[str, object] = {
        "areas": [
            {"area": "kitchen", "roles": ["cook"]},
            {"area": "service", "roles": ["service_lead", "station", "bar", "runner"]},
            {"area": "dishwashing", "roles": ["dishwasher"]},
        ],
        "extra_qualifications": ["bar_strong", "event_lead"],
        "venues": [
            {
                "id": "v1",
                "name": "Fixture Venue",
                "type": "fixed_hours",
                "opening_hours": {
                    "mon": {"open": "08:00", "close": "23:59"},
                    "tue": {"open": "08:00", "close": "23:59"},
                },
                "shift_templates": shift_templates,
            }
        ],
        "planning_scopes": [
            {"id": "all", "name": "All", "areas": ["kitchen", "service", "dishwashing"]}
        ],
        "event_staffing": {
            "areas": {
                "kitchen": {"role": "cook", "fixed_headcount": 1},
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
    base.update(overrides)
    return PlanningConfig.model_validate(base)


def _one_shift_config(start: str = "10:00", end: str = "15:00") -> PlanningConfig:
    return _config(
        [
            {
                "id": "s1",
                "weekdays": ["mon"],
                "start": start,
                "end": end,
                "area": "service",
                "role": "station",
                "headcount": 1,
            }
        ]
    )


def _assignment_map(rota: Rota) -> dict[str, list[str | None]]:
    result: dict[str, list[str | None]] = {}
    for assignment in rota.assignments:
        result.setdefault(assignment.shift_id, []).append(assignment.employee_id)
    return result


def _assert_checker_passes(
    rota: Rota,
    *,
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence] | None = None,
    events: list[Event] | None = None,
) -> None:
    assert (
        check_rota(
            rota,
            config=config,
            employees=employees,
            absences=absences or [],
            events=events or [],
        )
        == []
    )


# --- weekly_target_minutes (SG-1) -------------------------------------------


@pytest.mark.parametrize(
    ("contract_hours_per_month", "absence_days", "hour_balance_min", "expected"),
    [
        (160, 0, 0, 2215),
        (160, 2, 0, 1582),
        (160, 2, -480, 2062),
        (80, 0, 0, 1108),
        (80, 0, 3000, 0),
    ],
)
def test_weekly_target_minutes(
    contract_hours_per_month: int, absence_days: int, hour_balance_min: int, expected: int
) -> None:
    employee = _employee(
        id="e1",
        contract_type="full_time" if contract_hours_per_month == 160 else "part_time",
        contract_hours_per_month=contract_hours_per_month,
        hour_balance_min=hour_balance_min,
    )
    absences = (
        [
            Absence(
                employee_id="e1",
                start_date=WEEK_START,
                end_date=WEEK_START + timedelta(days=absence_days - 1),
                kind="unavailable",
            )
        ]
        if absence_days > 0
        else []
    )
    assert weekly_target_minutes(employee, absences, WEEK_START) == expected


def test_weekly_target_minutes_is_none_for_mini_job() -> None:
    employee = _mini_job()
    assert weekly_target_minutes(employee, [], WEEK_START) is None


# --- case 2/3/4/5: a single shift, who gets it -------------------------------


def test_single_shift_full_time_assigned() -> None:
    config = _one_shift_config()
    ft = _employee()
    result = _solve(config, "all", employees=[ft], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert _assignment_map(result.rota) == {"v1:s1:2026-12-07": ["ft1"]}
    assert result.stage_values["sg2_external"] == 0
    _assert_checker_passes(result.rota, config=config, employees=[ft])


def test_single_shift_full_time_absent_goes_external() -> None:
    config = _one_shift_config()
    ft = _employee()
    absence = Absence(
        employee_id="ft1", start_date=date(2026, 12, 7), end_date=date(2026, 12, 7), kind="holiday"
    )
    result = _solve(config, "all", employees=[ft], absences=[absence], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert _assignment_map(result.rota) == {"v1:s1:2026-12-07": [None]}
    assert result.stage_values["sg2_external"] == 300
    _assert_checker_passes(result.rota, config=config, employees=[ft], absences=[absence])


def test_single_shift_full_time_and_mini_job_prefers_full_time() -> None:
    config = _one_shift_config()
    ft = _employee()
    mini = _mini_job()
    result = _solve(config, "all", employees=[ft, mini], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert _assignment_map(result.rota) == {"v1:s1:2026-12-07": ["ft1"]}
    _assert_checker_passes(result.rota, config=config, employees=[ft, mini])


def test_single_shift_only_mini_job_available() -> None:
    config = _one_shift_config()
    mini = _mini_job()
    result = _solve(config, "all", employees=[mini], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert _assignment_map(result.rota) == {"v1:s1:2026-12-07": ["m1"]}
    assert result.stage_values["sg2_external"] == 0
    assert result.stage_values["sg2_mini_job"] == 300
    _assert_checker_passes(result.rota, config=config, employees=[mini])


# --- case 6: HR-9 mini-job cap forces one of two shifts external ------------


def test_mini_job_two_shifts_one_external() -> None:
    config = _config(
        [
            {
                "id": "ev_mon",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "23:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "ev_tue",
                "weekdays": ["tue"],
                "start": "17:30",
                "end": "23:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ]
    )
    mini = _mini_job(available_weekdays=["mon", "tue"])
    result = _solve(config, "all", employees=[mini], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    assigned_to_mini = sum(1 for ids in assignments.values() for i in ids if i == "m1")
    assigned_external = sum(1 for ids in assignments.values() for i in ids if i is None)
    assert assigned_to_mini == 1
    assert assigned_external == 1
    assert result.stage_values["sg2_external"] == 330
    assert result.stage_values["sg2_mini_job"] == 330
    _assert_checker_passes(result.rota, config=config, employees=[mini])


# --- case 13: HR-6, the service lead takes no station -----------------------


def test_hr6_excludes_service_lead_from_station_shift() -> None:
    config = _one_shift_config()
    lead = _employee(qualifications=["service_lead", "station", "event_lead"])
    result = _solve(config, "all", employees=[lead], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert _assignment_map(result.rota) == {"v1:s1:2026-12-07": [None]}
    assert result.stage_values["sg2_external"] == 300
    _assert_checker_passes(result.rota, config=config, employees=[lead])


# --- case 7: AC-4.4, event lead plus a Friday runner shift ------------------


def _ac44_config() -> PlanningConfig:
    return PlanningConfig.model_validate(
        {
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
    )


def test_ac44_event_lead_and_friday_runner() -> None:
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
    lead = Employee.model_validate(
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

    result = _solve(config, "all", employees=[lead], absences=[], events=[event])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    lead1_shifts = [shift_id for shift_id, ids in assignments.items() for i in ids if i == "lead1"]
    assert lead1_shifts in (["ev1:lead"], ["ev1:service"])
    assert assignments["venue2:runner_fri:2026-12-11"] == [None]
    _assert_checker_passes(result.rota, config=config, employees=[lead], events=[event])


# --- case 8: split shift, gap decides whether both parts are kept -----------


def test_split_shift_long_gap_keeps_evening_only() -> None:
    config = _config(
        [
            {
                "id": "lunch",
                "weekdays": ["mon"],
                "start": "10:00",
                "end": "15:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "evening",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "23:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ]
    )
    ft = _employee()
    result = _solve(config, "all", employees=[ft], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    assert assignments["v1:lunch:2026-12-07"] == [None]
    assert assignments["v1:evening:2026-12-07"] == ["ft1"]
    _assert_checker_passes(result.rota, config=config, employees=[ft])


def test_split_shift_short_gap_keeps_both() -> None:
    config = _config(
        [
            {
                "id": "lunch",
                "weekdays": ["mon"],
                "start": "11:30",
                "end": "15:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "evening",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "23:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ]
    )
    ft = _employee()
    result = _solve(config, "all", employees=[ft], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    assert assignments["v1:lunch:2026-12-07"] == ["ft1"]
    assert assignments["v1:evening:2026-12-07"] == ["ft1"]
    _assert_checker_passes(result.rota, config=config, employees=[ft])


# --- case 14: HR-7 span including the break (split_span_includes_break) ----


def test_hr7_span_includes_break_forbids_wide_split() -> None:
    config = _config(
        [
            {
                "id": "lunch",
                "weekdays": ["mon"],
                "start": "10:00",
                "end": "14:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "evening",
                "weekdays": ["mon"],
                "start": "16:00",
                "end": "21:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ],
        labour_law={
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
        },
    )
    ft = _employee()
    result = _solve(config, "all", employees=[ft], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    assert assignments["v1:lunch:2026-12-07"] == [None]
    assert assignments["v1:evening:2026-12-07"] == ["ft1"]
    _assert_checker_passes(result.rota, config=config, employees=[ft])


# --- case 9: rolling day, rest across midnight decides ----------------------


def test_rolling_day_short_rest_keeps_monday_only() -> None:
    config = _config(
        [
            {
                "id": "mon_evening",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "23:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "tue_early",
                "weekdays": ["tue"],
                "start": "10:00",
                "end": "15:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ]
    )
    ft = _employee(available_weekdays=["mon", "tue"])
    result = _solve(config, "all", employees=[ft], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    assert assignments["v1:mon_evening:2026-12-07"] == ["ft1"]
    assert assignments["v1:tue_early:2026-12-08"] == [None]
    _assert_checker_passes(result.rota, config=config, employees=[ft])


def test_rolling_day_long_rest_keeps_both() -> None:
    config = _config(
        [
            {
                "id": "mon_evening",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "23:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "tue_later",
                "weekdays": ["tue"],
                "start": "11:30",
                "end": "15:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ]
    )
    ft = _employee(available_weekdays=["mon", "tue"])
    result = _solve(config, "all", employees=[ft], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    assert assignments["v1:mon_evening:2026-12-07"] == ["ft1"]
    assert assignments["v1:tue_later:2026-12-08"] == ["ft1"]
    _assert_checker_passes(result.rota, config=config, employees=[ft])


# --- case 10: previous_work_end carries the rest check across weeks --------


def test_previous_work_end_forbids_too_short_rest() -> None:
    config = _one_shift_config()
    ft = _employee()
    result = _solve(
        config,
        "all",
        employees=[ft],
        previous_work_end={"ft1": datetime(2026, 12, 7, 2, 0)},
    )

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert _assignment_map(result.rota) == {"v1:s1:2026-12-07": [None]}
    _assert_checker_passes(result.rota, config=config, employees=[ft])


def test_previous_work_end_omitted_allows_assignment() -> None:
    config = _one_shift_config()
    ft = _employee()
    result = _solve(config, "all", employees=[ft], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert _assignment_map(result.rota) == {"v1:s1:2026-12-07": ["ft1"]}
    _assert_checker_passes(result.rota, config=config, employees=[ft])


# --- SG-3: fair spread of weekend and evening shifts -----------------------


def test_sg3_spreads_unpopular_shifts_evenly() -> None:
    config = _config(
        [
            {
                "id": "eve",
                "weekdays": ["mon", "tue"],
                "start": "17:30",
                "end": "22:30",
                "area": "service",
                "role": "station",
                "headcount": 1,
            }
        ]
    )
    a = _employee(id="a", available_weekdays=["mon", "tue"])
    b = _employee(id="b", available_weekdays=["mon", "tue"])
    result = _solve(config, "all", employees=[a, b])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    for ids in assignments.values():
        assert sum(1 for i in ids if i is not None) == 1
    all_assigned = sorted(i for ids in assignments.values() for i in ids if i is not None)
    assert all_assigned == ["a", "b"]
    assert result.stage_values["sg3"] == 0
    _assert_checker_passes(result.rota, config=config, employees=[a, b])


# --- SG-4: staff wishes -----------------------------------------------------


def test_sg4_wish_met_when_another_employee_can_cover() -> None:
    config = _config(
        [
            {
                "id": "day",
                "weekdays": ["mon", "tue"],
                "start": "10:00",
                "end": "15:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            }
        ]
    )
    a = _employee(
        id="a",
        available_weekdays=["mon", "tue"],
        wishes=[{"on_date": "2026-12-07", "kind": "day_off"}],
    )
    b = _employee(id="b", available_weekdays=["mon", "tue"])
    result = _solve(config, "all", employees=[a, b])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert "a" not in _assignment_map(result.rota)["v1:day:2026-12-07"]
    assert result.stage_values["sg4"] == 0
    _assert_checker_passes(result.rota, config=config, employees=[a, b])


def test_sg4_wish_forced_unmet_without_a_substitute() -> None:
    config = _config(
        [
            {
                "id": "day",
                "weekdays": ["mon"],
                "start": "10:00",
                "end": "15:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            }
        ]
    )
    a = _employee(wishes=[{"on_date": "2026-12-07", "kind": "day_off"}])
    result = _solve(config, "all", employees=[a])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert _assignment_map(result.rota) == {"v1:day:2026-12-07": ["ft1"]}
    assert result.stage_values["sg4"] == 1
    _assert_checker_passes(result.rota, config=config, employees=[a])


# --- Fixed assignments honoured as solver input (FR-7, D-20) ----------------


def test_fixed_assignment_honoured_forces_unmet_wish() -> None:
    config = _config(
        [
            {
                "id": "day",
                "weekdays": ["mon", "tue"],
                "start": "10:00",
                "end": "15:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            }
        ]
    )
    a = _employee(
        id="a",
        available_weekdays=["mon", "tue"],
        wishes=[{"on_date": "2026-12-07", "kind": "day_off"}],
    )
    b = _employee(id="b", available_weekdays=["mon", "tue"])
    fixed = [Assignment(shift_id="v1:day:2026-12-07", employee_id="a")]
    result = _solve(config, "all", employees=[a, b], fixed_assignments=fixed)

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert "a" in _assignment_map(result.rota)["v1:day:2026-12-07"]
    assert result.stage_values["sg4"] == 1
    _assert_checker_passes(result.rota, config=config, employees=[a, b])


# --- SG-5: a split shift finishes first in the evening ----------------------


def test_sg5_split_shift_finishes_first() -> None:
    config = _config(
        [
            {
                "id": "lunch",
                "weekdays": ["mon"],
                "start": "11:30",
                "end": "15:00",
                "area": "service",
                "role": "runner",
                "headcount": 1,
            },
            {
                "id": "eve_early",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "22:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "eve_late",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "23:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ]
    )
    a = _employee(id="a", qualifications=["station", "runner"])
    b = _employee(id="b", qualifications=["station"])
    result = _solve(config, "all", employees=[a, b])

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assignments = _assignment_map(result.rota)
    assert assignments["v1:lunch:2026-12-07"] == ["a"]
    assert assignments["v1:eve_early:2026-12-07"] == ["a"]
    assert assignments["v1:eve_late:2026-12-07"] == ["b"]
    assert result.stage_values["sg5"] == 0
    _assert_checker_passes(result.rota, config=config, employees=[a, b])


# --- AC-4.4: fixed assignments that force an HR-8 rest conflict -------------


def test_ac44_fixed_both_produces_hr8_core() -> None:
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
    lead = Employee.model_validate(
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
    fixed = [
        Assignment(shift_id="ev1:lead", employee_id="lead1"),
        Assignment(shift_id="venue2:runner_fri:2026-12-11", employee_id="lead1"),
    ]
    result = _solve(config, "all", employees=[lead], events=[event], fixed_assignments=fixed)

    assert result.status == SolveStatus.infeasible
    assert result.rota is None
    assert result.stage_values == {}
    assert result.conflict_rule_ids == ["HR-8"]
    assert result.conflict_assignments == fixed


# --- FR-7 phase 2: infeasibility cores for the other modelled rule groups ---


def _assert_single_rule_core(result: SolveResult, rule_id: str, fixed: list[Assignment]) -> None:
    assert result.status == SolveStatus.infeasible
    assert result.rota is None
    assert result.stage_values == {}
    assert result.conflict_rule_ids == [rule_id]
    assert result.conflict_assignments == fixed


def test_phase2_core_hr11_overlap() -> None:
    config = _config(
        [
            {
                "id": "s1",
                "weekdays": ["mon"],
                "start": "10:00",
                "end": "15:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "s2",
                "weekdays": ["mon"],
                "start": "14:00",
                "end": "18:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ]
    )
    ft = _employee()
    fixed = [
        Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1"),
        Assignment(shift_id="v1:s2:2026-12-07", employee_id="ft1"),
    ]
    result = _solve(config, "all", employees=[ft], fixed_assignments=fixed)
    _assert_single_rule_core(result, "HR-11", fixed)


def test_phase2_core_hr1_demand() -> None:
    config = _one_shift_config()
    a = _employee(id="a")
    b = _employee(id="b")
    fixed = [
        Assignment(shift_id="v1:s1:2026-12-07", employee_id="a"),
        Assignment(shift_id="v1:s1:2026-12-07", employee_id="b"),
    ]
    result = _solve(config, "all", employees=[a, b], fixed_assignments=fixed)
    _assert_single_rule_core(result, "HR-1", fixed)


def test_phase2_core_hr7_split_gap() -> None:
    config = _config(
        [
            {
                "id": "l",
                "weekdays": ["mon"],
                "start": "10:00",
                "end": "13:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "e",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "22:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
        ]
    )
    ft = _employee()
    fixed = [
        Assignment(shift_id="v1:l:2026-12-07", employee_id="ft1"),
        Assignment(shift_id="v1:e:2026-12-07", employee_id="ft1"),
    ]
    result = _solve(config, "all", employees=[ft], fixed_assignments=fixed)
    _assert_single_rule_core(result, "HR-7", fixed)


def test_phase2_core_hr9_mini_job_cap() -> None:
    config = _config(
        [
            {
                "id": "s",
                "weekdays": ["mon", "tue"],
                "start": "10:00",
                "end": "16:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            }
        ]
    )
    mini = _mini_job(available_weekdays=["mon", "tue"])
    fixed = [
        Assignment(shift_id="v1:s:2026-12-07", employee_id="m1"),
        Assignment(shift_id="v1:s:2026-12-08", employee_id="m1"),
    ]
    result = _solve(config, "all", employees=[mini], fixed_assignments=fixed)
    _assert_single_rule_core(result, "HR-9", fixed)


def test_phase2_core_hr5_subset_of_hr1_hr5() -> None:
    config = _config(
        [
            {
                "id": "bar",
                "weekdays": ["mon"],
                "start": "17:30",
                "end": "23:00",
                "area": "service",
                "role": "bar",
                "headcount": 1,
                "requires_qualification": "bar_strong",
            }
        ]
    )
    employee = _employee(qualifications=["bar"])
    fixed = [Assignment(shift_id="v1:bar:2026-12-07", employee_id="ft1")]
    result = _solve(config, "all", employees=[employee], fixed_assignments=fixed)

    assert result.status == SolveStatus.infeasible
    assert result.rota is None
    assert result.stage_values == {}
    assert result.conflict_assignments == fixed
    assert result.conflict_rule_ids
    assert set(result.conflict_rule_ids) <= {"HR-1", "HR-5"}


# --- Fixed assignments: structural rejection without solving (step 3) ------


@pytest.mark.parametrize(
    ("rule_id", "employee_kwargs", "absences"),
    [
        pytest.param("HR-2", {"qualifications": ["bar"]}, None, id="role"),
        pytest.param("HR-2", {"allowed_venues": ["v2"]}, None, id="venue"),
        pytest.param("HR-2", {"area": "kitchen", "qualifications": ["cook"]}, None, id="area"),
        pytest.param("HR-3", {"available_weekdays": ["tue"]}, None, id="weekday"),
        pytest.param(
            "HR-3",
            {},
            [
                Absence(
                    employee_id="ft1",
                    start_date=date(2026, 12, 7),
                    end_date=date(2026, 12, 7),
                    kind="holiday",
                )
            ],
            id="absence",
        ),
        pytest.param(
            "HR-6",
            {"qualifications": ["service_lead", "station", "event_lead"]},
            None,
            id="lead_excluded",
        ),
    ],
)
def test_fixed_assignment_structural_rejection(
    rule_id: str,
    employee_kwargs: dict[str, object],
    absences: list[Absence] | None,
) -> None:
    config = _one_shift_config()
    employee = _employee(**employee_kwargs)
    fixed = [Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1")]
    result = _solve(config, "all", employees=[employee], absences=absences, fixed_assignments=fixed)

    assert result.status == SolveStatus.infeasible
    assert result.rota is None
    assert result.stage_values == {}
    assert result.conflict_rule_ids == [rule_id]
    assert result.conflict_assignments == fixed


def test_fixed_assignment_hr4_rejection() -> None:
    config = _config(
        [
            {
                "id": "dish",
                "weekdays": ["mon"],
                "start": "14:00",
                "end": "23:00",
                "area": "dishwashing",
                "role": "dishwasher",
                "headcount": 1,
            }
        ]
    )
    employee = _employee(area="service", qualifications=["station"])
    fixed = [Assignment(shift_id="v1:dish:2026-12-07", employee_id="ft1")]
    result = _solve(config, "all", employees=[employee], fixed_assignments=fixed)

    assert result.status == SolveStatus.infeasible
    assert result.rota is None
    assert result.stage_values == {}
    assert result.conflict_rule_ids == ["HR-4"]
    assert result.conflict_assignments == fixed


def test_fixed_assignment_structural_rejection_distinct_ids_numeric_order() -> None:
    config = _one_shift_config()
    a = _employee(id="a", available_weekdays=["tue"])  # HR-3: wrong weekday
    b = _employee(id="b", qualifications=["bar"])  # HR-2: wrong role
    fixed = [
        Assignment(shift_id="v1:s1:2026-12-07", employee_id="a"),
        Assignment(shift_id="v1:s1:2026-12-07", employee_id="b"),
    ]
    result = _solve(config, "all", employees=[a, b], fixed_assignments=fixed)

    assert result.status == SolveStatus.infeasible
    assert result.rota is None
    assert result.stage_values == {}
    assert result.conflict_rule_ids == ["HR-2", "HR-3"]
    assert result.conflict_assignments == fixed


# --- Fixed assignments: malformed input raises PlanningDataError -----------


@pytest.mark.parametrize(
    "fixed",
    [
        pytest.param(
            [Assignment(shift_id="v1:missing:2026-12-07", employee_id="ft1")], id="unknown_shift"
        ),
        pytest.param(
            [Assignment(shift_id="v1:s1:2026-12-07", employee_id="missing")],
            id="unknown_employee",
        ),
        pytest.param(
            [Assignment(shift_id="v1:s1:2026-12-07", employee_id=None)], id="employee_none"
        ),
        pytest.param(
            [
                Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1"),
                Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1"),
            ],
            id="duplicate_pair",
        ),
    ],
)
def test_fixed_assignment_input_errors(fixed: list[Assignment]) -> None:
    config = _one_shift_config()
    employee = _employee()
    with pytest.raises(PlanningDataError):
        _solve(config, "all", employees=[employee], fixed_assignments=fixed)


# --- case 11: integration with the generated dev data -----------------------


def _load_dev_data(stem: str) -> tuple[PlanningConfig, list[Employee], list[Absence]]:
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")
    base = REPO_ROOT / "data" / "generated" / stem / "dev"
    employees = FileEmployeeSource(base / "employees.json").list_employees()
    absences = FileAbsenceSource(base / "absences.json").list_absences(
        WEEK_START, WEEK_START + (date(2026, 12, 13) - date(2026, 12, 7))
    )
    return config, employees, absences


@pytest.mark.parametrize(
    ("stem", "scope_id", "events", "expected_stage_values"),
    [
        (
            "three_venues",
            "service",
            [
                Event(
                    id="wedding",
                    venue_id="event_venue",
                    on_date=date(2026, 12, 12),
                    start="18:00",
                    end="02:00",
                    guests=120,
                    kind="wedding",
                ),
                Event(
                    id="restaurant_party",
                    venue_id="restaurant",
                    on_date=date(2026, 12, 12),
                    start="18:00",
                    end="23:00",
                    guests=60,
                    kind="party",
                ),
            ],
            {
                "sg1": 42229,
                "sg2_external": 3750,
                "sg2_mini_job": 2460,
                "sg3": 4,
                "sg4": 0,
                "sg5": 0,
            },
        ),
        (
            "three_venues",
            "kitchen",
            [
                Event(
                    id="wedding",
                    venue_id="event_venue",
                    on_date=date(2026, 12, 12),
                    start="18:00",
                    end="02:00",
                    guests=120,
                    kind="wedding",
                ),
                Event(
                    id="restaurant_party",
                    venue_id="restaurant",
                    on_date=date(2026, 12, 12),
                    start="18:00",
                    end="23:00",
                    guests=60,
                    kind="party",
                ),
            ],
            {
                "sg1": 8490,
                "sg2_external": 4290,
                "sg2_mini_job": 0,
                "sg3": 7,
                "sg4": 1,
                "sg5": 0,
            },
        ),
        (
            "single_venue",
            "all",
            [],
            {
                "sg1": 23070,
                "sg2_external": 3240,
                "sg2_mini_job": 720,
                "sg3": 5,
                "sg4": 0,
                "sg5": 0,
            },
        ),
    ],
)
def test_integration_generated_dev_data(
    stem: str, scope_id: str, events: list[Event], expected_stage_values: dict[str, int]
) -> None:
    config, employees, absences = _load_dev_data(stem)

    result = solve_week(
        config,
        scope_id,
        WEEK_START,
        employees=employees,
        absences=absences,
        events=events,
        time_limit_s=20.0,
        num_workers=8,
        random_seed=0,
    )

    assert result.status == SolveStatus.optimal
    assert result.rota is not None
    assert result.stage_values == expected_stage_values
    assert (
        check_rota(
            result.rota, config=config, employees=employees, absences=absences, events=events
        )
        == []
    )


# --- case 12: AST invariant, mirrored in tests/test_invariants.py -----------


def test_solver_does_not_import_checker() -> None:
    solver_dir = REPO_ROOT / "src" / "shift_planner" / "solver"
    py_files = list(solver_dir.rglob("*.py"))
    assert py_files, "expected source files under src/shift_planner/solver/"

    for path in py_files:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("shift_planner.checker"), (
                        f"{path} imports {alias.name!r}"
                    )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert not module.startswith("shift_planner.checker"), (
                    f"{path} imports from {module!r}"
                )


# --- NFR-2, D-31: one log line per run and a cp_sat_solve trace span --------


def test_solve_week_logs_one_info_line_on_success(caplog: pytest.LogCaptureFixture) -> None:
    config = _one_shift_config()
    ft = _employee()
    with caplog.at_level(logging.INFO, logger="shift_planner.solver.solve"):
        result = _solve(config, "all", employees=[ft], absences=[], events=[])

    assert result.status == SolveStatus.optimal
    records = [r for r in caplog.records if r.name == "shift_planner.solver.solve"]
    assert len(records) == 1
    message = records[0].getMessage()
    assert message.startswith("solve_week scope=all week=2026-W")
    assert "objective=sg1:" in message
    assert message.endswith("conflicts=-")


def test_solve_week_logs_infeasible_core(caplog: pytest.LogCaptureFixture) -> None:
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
    lead = Employee.model_validate(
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
    fixed = [
        Assignment(shift_id="ev1:lead", employee_id="lead1"),
        Assignment(shift_id="venue2:runner_fri:2026-12-11", employee_id="lead1"),
    ]
    with caplog.at_level(logging.INFO, logger="shift_planner.solver.solve"):
        result = _solve(config, "all", employees=[lead], events=[event], fixed_assignments=fixed)

    assert result.status == SolveStatus.infeasible
    records = [r for r in caplog.records if r.name == "shift_planner.solver.solve"]
    assert len(records) == 1
    message = records[0].getMessage()
    assert "status=infeasible" in message
    assert "objective=-" in message
    assert f"conflicts={','.join(result.conflict_rule_ids)}" in message


def test_solve_week_trace_span_inputs_and_outputs() -> None:
    client = MagicMock(spec=langsmith.Client)
    config = _one_shift_config()
    ft = _employee()

    with langsmith.tracing_context(enabled=True, client=client, project_name="test"):
        _solve(config, "all", employees=[ft], absences=[], events=[])

    assert client.create_run.call_count == 1
    create_kwargs = client.create_run.call_args.kwargs
    assert create_kwargs["name"] == "cp_sat_solve"
    assert set(create_kwargs["inputs"].keys()) == {
        "scope_id",
        "week_start",
        "employees",
        "absences",
        "events",
        "fixed_assignments",
        "locked_shift_ids",
        "manager_rules",
        "time_limit_s",
        "num_workers",
        "random_seed",
    }
    assert create_kwargs["inputs"]["manager_rules"] == 0

    assert client.update_run.call_count == 1
    update_kwargs = client.update_run.call_args.kwargs
    assert set(update_kwargs["outputs"].keys()) == {
        "status",
        "runtime_s",
        "stage_values",
        "conflict_rule_ids",
        "assignments",
    }
