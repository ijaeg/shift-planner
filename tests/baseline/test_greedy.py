from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from shift_planner.baseline import plan_greedy
from shift_planner.checker import check_rota
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.planning import Event, Rota
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Absence, AbsenceKind, Employee
from shift_planner.evaluation.rule_compliance import _week_events, load_ev1_cases

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_PATH = REPO_ROOT / "evals" / "cases" / "ev1.yaml"
WEEK_START = date(2026, 12, 7)  # a Monday


def _load_test_data(stem: str) -> tuple[PlanningConfig, list[Employee], list[Absence]]:
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")
    base = REPO_ROOT / "data" / "generated" / stem / "test"
    employees = FileEmployeeSource(base / "employees.json").list_employees()
    absences = FileAbsenceSource(base / "absences.json").list_absences(
        WEEK_START, WEEK_START + (date(2026, 12, 13) - date(2026, 12, 7))
    )
    return config, employees, absences


def _ev1_events(stem: str) -> list[Event]:
    cases = load_ev1_cases(CASES_PATH)
    return _week_events(cases.events.get(stem, []), WEEK_START)


# --- real data: no violations, determinism, external slots -----------------


@pytest.mark.parametrize(
    ("stem", "scope_id", "expected_external"),
    [
        ("three_venues", "service", 4),
        ("three_venues", "kitchen", 6),
        ("single_venue", "all", 9),
    ],
)
def test_real_data_week_50_is_legal_deterministic_and_matches_external_slots(
    stem: str, scope_id: str, expected_external: int
) -> None:
    config, employees, absences = _load_test_data(stem)
    events = _ev1_events(stem)

    rota = plan_greedy(
        config,
        scope_id,
        WEEK_START,
        employees=employees,
        absences=absences,
        events=events,
    )
    rota_again = plan_greedy(
        config,
        scope_id,
        WEEK_START,
        employees=employees,
        absences=absences,
        events=events,
    )

    violations = check_rota(
        rota, config=config, employees=employees, absences=absences, events=events
    )
    assert violations == []
    assert rota_again == rota

    external_slots = sum(1 for a in rota.assignments if a.employee_id is None)
    assert external_slots == expected_external


# --- HR-5 branch: nobody holds the required qualification ------------------


def test_hr5_branch_leaves_bar_shifts_external_when_no_bar_strong_holder_is_available() -> None:
    config, employees, absences = _load_test_data("single_venue")
    extra_absences = [
        *absences,
        Absence(
            employee_id="service-02",
            start_date=date(2026, 12, 7),
            end_date=date(2026, 12, 13),
            kind=AbsenceKind.unavailable,
        ),
        Absence(
            employee_id="service-03",
            start_date=date(2026, 12, 7),
            end_date=date(2026, 12, 13),
            kind=AbsenceKind.unavailable,
        ),
    ]

    rota = plan_greedy(
        config,
        "all",
        WEEK_START,
        employees=employees,
        absences=extra_absences,
        events=[],
    )

    bar_shift_dates = {
        date(2026, 12, 10),
        date(2026, 12, 11),
        date(2026, 12, 12),
        date(2026, 12, 13),
    }
    bar_assignments = [
        a
        for a in rota.assignments
        if a.shift_id.startswith("brasserie:evening_bar_thu_sun:")
        and date.fromisoformat(a.shift_id.rsplit(":", 1)[1]) in bar_shift_dates
    ]
    assert len(bar_assignments) == 4
    assert all(a.employee_id is None for a in bar_assignments)

    violations = check_rota(
        rota, config=config, employees=employees, absences=extra_absences, events=[]
    )
    assert violations == []


# --- manager rules change the outcome ---------------------------------------


def test_manager_rule_removes_kitchen_01_from_the_friday_shift() -> None:
    config, employees, absences = _load_test_data("single_venue")

    without_rules = plan_greedy(
        config, "all", WEEK_START, employees=employees, absences=absences, events=[]
    )
    friday_shifts_without = [
        a
        for a in without_rules.assignments
        if a.shift_id.endswith(":2026-12-11") and a.employee_id == "kitchen-01"
    ]
    assert friday_shifts_without != []

    rule = ManagerRule(
        kind=ManagerRuleKind.not_on_weekdays,
        employee_id="kitchen-01",
        weekdays=["fri"],
        text="kitchen-01 does not want Fridays",
        created_on=date(2026, 11, 1),
    )

    with_rules = plan_greedy(
        config,
        "all",
        WEEK_START,
        employees=employees,
        absences=absences,
        events=[],
        manager_rules=[rule],
    )
    friday_shifts_with = [
        a
        for a in with_rules.assignments
        if a.shift_id.endswith(":2026-12-11") and a.employee_id == "kitchen-01"
    ]
    assert friday_shifts_with == []

    violations = check_rota(
        with_rules,
        config=config,
        employees=employees,
        absences=absences,
        events=[],
        manager_rules=[rule],
    )
    assert violations == []


# --- ordering of candidates -------------------------------------------------


def _station_employee(**overrides: object) -> Employee:
    base: dict[str, object] = {
        "id": "e1",
        "pseudonym": "Employee One",
        "area": "service",
        "qualifications": ["station"],
        "allowed_venues": ["venue2"],
        "contract_type": "full_time",
        "contract_hours_per_month": 160,
        "hourly_wage_eur": None,
        "hour_balance_min": 0,
        "available_weekdays": ["mon"],
        "wishes": [],
    }
    base.update(overrides)
    return Employee.model_validate(base)


def _station_mon_assignment(rota: Rota) -> str | None:
    for assignment in rota.assignments:
        if assignment.shift_id == "venue2:station_mon:2026-12-07":
            return assignment.employee_id
    raise AssertionError("station_mon shift not found in rota")


def test_full_time_beats_part_time_regardless_of_data_order(ac44_config: PlanningConfig) -> None:
    part_time = _station_employee(
        id="part1", contract_type="part_time", contract_hours_per_month=80
    )
    full_time = _station_employee(
        id="full1", contract_type="full_time", contract_hours_per_month=160
    )

    rota = plan_greedy(
        ac44_config,
        "service",
        WEEK_START,
        employees=[part_time, full_time],
        absences=[],
        events=[],
    )

    assert _station_mon_assignment(rota) == "full1"


def test_part_time_beats_mini_jobber_regardless_of_data_order(
    ac44_config: PlanningConfig,
) -> None:
    mini_jobber = _station_employee(
        id="mini1",
        contract_type="mini_job",
        contract_hours_per_month=None,
        hourly_wage_eur=12.0,
    )
    part_time = _station_employee(
        id="part1", contract_type="part_time", contract_hours_per_month=80
    )

    rota = plan_greedy(
        ac44_config,
        "service",
        WEEK_START,
        employees=[mini_jobber, part_time],
        absences=[],
        events=[],
    )

    assert _station_mon_assignment(rota) == "part1"


def test_tied_full_time_employees_the_first_in_the_data_wins(
    ac44_config: PlanningConfig,
) -> None:
    first = _station_employee(id="first", contract_type="full_time", contract_hours_per_month=160)
    second = _station_employee(id="second", contract_type="full_time", contract_hours_per_month=160)

    rota = plan_greedy(
        ac44_config,
        "service",
        WEEK_START,
        employees=[first, second],
        absences=[],
        events=[],
    )

    assert _station_mon_assignment(rota) == "first"


def test_the_service_lead_without_the_station_qualification_leaves_the_shift_external(
    ac44_config: PlanningConfig, ac44_lead: Employee
) -> None:
    rota = plan_greedy(
        ac44_config,
        "service",
        WEEK_START,
        employees=[ac44_lead],
        absences=[],
        events=[],
    )

    assert _station_mon_assignment(rota) is None
