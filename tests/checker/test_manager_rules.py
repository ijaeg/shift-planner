from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from shift_planner.checker import Violation, check_rota
from shift_planner.checker.manager_rules import check_hr10
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.planning import Assignment, Rota, ShiftInstance
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_BASE = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"
W50 = date(2026, 12, 7)  # ISO week 50/2026, a Monday
CREATED_ON = date(2026, 11, 30)

BISTRO_MON = "bistro:bistro_station:2026-12-07"
LUNCH_FRI = "restaurant:lunch_station_2:2026-12-11"
EVENING_FRI = "restaurant:evening_station_fri_sat:2026-12-11"
EVENING_SAT = "restaurant:evening_station_fri_sat:2026-12-12"
EVENING_SUN = "restaurant:evening_bar_sun:2026-12-13"

ONLY_RESTAURANT = ManagerRule(
    kind=ManagerRuleKind.only_venues,
    employee_id="service-04",
    venue_ids=["restaurant"],
    text="works only in the restaurant",
    created_on=CREATED_ON,
)
NEVER_SUNDAY = ManagerRule(
    kind=ManagerRuleKind.not_on_weekdays,
    employee_id="service-04",
    weekdays=["sun"],
    text="never on Sundays",
    created_on=CREATED_ON,
)
NO_SPLIT = ManagerRule(
    kind=ManagerRuleKind.no_split_shift,
    employee_id="service-04",
    text="no split shifts",
    created_on=CREATED_ON,
)
NEVER_MONDAY = ManagerRule(
    kind=ManagerRuleKind.not_on_weekdays,
    employee_id="service-04",
    weekdays=["mon"],
    text="never on Mondays",
    created_on=CREATED_ON,
)
NO_SPLIT_NOBODY = ManagerRule(
    kind=ManagerRuleKind.no_split_shift,
    employee_id="nobody",
    text="no split shifts",
    created_on=CREATED_ON,
)


@pytest.fixture
def config() -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / "three_venues.yaml")


@pytest.fixture
def shifts_by_id(config: PlanningConfig) -> dict[str, ShiftInstance]:
    return {shift.id: shift for shift in build_shift_instances(config, "service", W50, [])}


def _rota(*pairs: tuple[str, str | None]) -> Rota:
    return Rota(
        scope_id="service",
        week_start=W50,
        assignments=[
            Assignment(shift_id=shift_id, employee_id=employee_id)
            for shift_id, employee_id in pairs
        ],
        status="proposed",
        version=1,
    )


# --- only_venues ------------------------------------------------------------------


def test_only_venues_reports_the_shift_outside_the_allowed_venues(
    shifts_by_id: dict[str, ShiftInstance],
) -> None:
    rota = _rota((BISTRO_MON, "service-04"), (EVENING_SAT, "service-04"))

    violations = check_hr10(rota, shifts_by_id, [ONLY_RESTAURANT])

    assert len(violations) == 1
    assert violations[0].rule_id == "HR-10"
    assert violations[0].shift_id == BISTRO_MON
    assert violations[0].employee_id == "service-04"
    assert violations[0].message == (
        f"employee 'service-04' works at venue 'bistro' in shift {BISTRO_MON!r}; "
        "manager rule allows only ['restaurant']"
    )


# --- not_on_weekdays ---------------------------------------------------------------


def test_not_on_weekdays_reports_the_shift_on_the_excluded_weekday(
    shifts_by_id: dict[str, ShiftInstance],
) -> None:
    rota = _rota((EVENING_SAT, "service-04"), (EVENING_SUN, "service-04"))

    violations = check_hr10(rota, shifts_by_id, [NEVER_SUNDAY])

    assert len(violations) == 1
    assert violations[0].rule_id == "HR-10"
    assert violations[0].shift_id == EVENING_SUN
    assert violations[0].employee_id == "service-04"
    assert violations[0].message == (
        f"employee 'service-04' works on 'sun' in shift {EVENING_SUN!r}; "
        "manager rule excludes this weekday"
    )


# --- no_split_shift ----------------------------------------------------------------


def test_no_split_shift_reports_the_latest_shift_of_the_day(
    shifts_by_id: dict[str, ShiftInstance],
) -> None:
    rota = _rota(
        (LUNCH_FRI, "service-04"),
        (EVENING_FRI, "service-04"),
        (EVENING_SAT, "service-04"),
    )

    violations = check_hr10(rota, shifts_by_id, [NO_SPLIT])

    assert len(violations) == 1
    assert violations[0].rule_id == "HR-10"
    assert violations[0].shift_id == EVENING_FRI
    assert violations[0].employee_id == "service-04"
    assert violations[0].message == (
        "employee 'service-04' has 2 shifts starting on 2026-12-11; "
        "manager rule forbids split shifts"
    )


# --- no violation ------------------------------------------------------------------


@pytest.mark.parametrize(
    "pairs",
    [
        pytest.param(((BISTRO_MON, "service-05"),), id="rule_is_for_someone_else"),
        pytest.param(((BISTRO_MON, None),), id="external_slot"),
        pytest.param(((LUNCH_FRI, "service-04"),), id="single_allowed_shift"),
        pytest.param((("bistro:unknown:2026-12-07", "service-04"),), id="unknown_shift_id"),
    ],
)
def test_no_violation_cases(
    shifts_by_id: dict[str, ShiftInstance], pairs: tuple[tuple[str, str | None], ...]
) -> None:
    rota = _rota(*pairs)

    rules = [ONLY_RESTAURANT, NEVER_MONDAY, NO_SPLIT, NO_SPLIT_NOBODY]

    assert check_hr10(rota, shifts_by_id, rules) == []


# --- check_rota integration --------------------------------------------------------


def test_check_rota_adds_hr10_only_with_a_manager_rule(config: PlanningConfig) -> None:
    employees = FileEmployeeSource(DATA_BASE / "employees.json").list_employees()
    absences = FileAbsenceSource(DATA_BASE / "absences.json").list_absences(W50, date(2026, 12, 13))
    rota = _rota((BISTRO_MON, "service-04"))

    def _check(manager_rules: list[ManagerRule] | None) -> list[Violation]:
        return check_rota(
            rota,
            config=config,
            employees=employees,
            absences=absences,
            events=[],
            manager_rules=manager_rules,
        )

    without_rules = _check(None)
    with_rule = _check([ONLY_RESTAURANT])

    assert all(violation.rule_id != "HR-10" for violation in without_rules)
    extra = [violation for violation in with_rule if violation not in without_rules]
    assert len(extra) == 1
    assert extra[0].rule_id == "HR-10"
    assert extra[0].shift_id == BISTRO_MON
    assert extra[0].employee_id == "service-04"
