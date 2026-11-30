"""HR-10 in the solver, the rota store and re-planning (S-5, FR-7, FR-22, D-35).

Week 50/2026 (Mon 7 Dec), the three_venues dev data, planning scope service,
no events, num_workers = 1.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from shift_planner.checker import check_rota
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.planning import Assignment, Rota
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Absence, Employee
from shift_planner.solver import find_substitutes, replan_week, solve_week
from shift_planner.solver.replan import published_base
from shift_planner.solver.solve import SolveResult, SolveStatus
from shift_planner.store import RotaRejectedError, RotaStore

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_BASE = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"
W50 = date(2026, 12, 7)  # ISO week 50/2026, a Monday
W50_END = date(2026, 12, 13)
FRIDAY = date(2026, 12, 11)
CREATED_ON = date(2026, 11, 30)

BISTRO_MON = "bistro:bistro_station:2026-12-07"
LUNCH_FRI = "restaurant:lunch_station_2:2026-12-11"
EVENING_FRI = "restaurant:evening_station_fri_sat:2026-12-11"
EVENING_THU = "restaurant:evening_station_thu:2026-12-10"
EVENING_SUN = "restaurant:evening_bar_sun:2026-12-13"


def _rule(kind: ManagerRuleKind, employee_id: str = "service-04", **kwargs: object) -> ManagerRule:
    return ManagerRule.model_validate(
        {
            "kind": kind,
            "employee_id": employee_id,
            "text": "manager instruction",
            "created_on": CREATED_ON,
            **kwargs,
        }
    )


ONLY_RESTAURANT = _rule(ManagerRuleKind.only_venues, venue_ids=["restaurant"])
ONLY_RESTAURANT_BISTRO = _rule(ManagerRuleKind.only_venues, venue_ids=["restaurant", "bistro"])
NEVER_SUNDAY = _rule(ManagerRuleKind.not_on_weekdays, weekdays=["sun"])
NEVER_FRIDAY = _rule(ManagerRuleKind.not_on_weekdays, weekdays=["fri"])
NO_SPLIT = _rule(ManagerRuleKind.no_split_shift)
KITCHEN_RULE = _rule(ManagerRuleKind.only_venues, "kitchen-01", venue_ids=["restaurant"])
NO_SPLIT_FOR_12 = _rule(ManagerRuleKind.no_split_shift, "service-12")
ONLY_BISTRO_FOR_08 = _rule(ManagerRuleKind.only_venues, "service-08", venue_ids=["bistro"])


@pytest.fixture
def config() -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / "three_venues.yaml")


@pytest.fixture
def employees() -> list[Employee]:
    return FileEmployeeSource(DATA_BASE / "employees.json").list_employees()


@pytest.fixture
def absences() -> list[Absence]:
    return FileAbsenceSource(DATA_BASE / "absences.json").list_absences(W50, W50_END)


def _solve(
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    *,
    fixed_assignments: list[Assignment] | None = None,
    manager_rules: list[ManagerRule] | None = None,
) -> SolveResult:
    return solve_week(
        config,
        "service",
        W50,
        employees=employees,
        absences=absences,
        events=[],
        fixed_assignments=fixed_assignments,
        manager_rules=manager_rules,
        time_limit_s=30.0,
        num_workers=1,
        random_seed=0,
    )


def _publish_rule_free_v1(
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    store: RotaStore,
) -> Rota:
    result = _solve(config, employees, absences)
    assert result.rota is not None
    return store.publish(
        result.rota.model_copy(update={"version": 1}),
        config=config,
        employees=employees,
        absences=absences,
        events=[],
    )


def _shift_ids_of(rota: Rota, employee_id: str) -> list[str]:
    return [a.shift_id for a in rota.assignments if a.employee_id == employee_id]


# --- all three rules at once -------------------------------------------------------


def test_solve_with_all_three_rules_respects_them(
    config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    rules = [ONLY_RESTAURANT, NEVER_SUNDAY, NO_SPLIT]

    result = _solve(config, employees, absences, manager_rules=rules)

    assert result.status == SolveStatus.optimal
    rota = result.rota
    assert rota is not None
    assert len(rota.assignments) == 49
    assert sum(1 for a in rota.assignments if a.employee_id is None) == 6

    shift_ids = _shift_ids_of(rota, "service-04")
    assert shift_ids
    assert all(shift_id.startswith("restaurant:") for shift_id in shift_ids)
    dates = [shift_id.rsplit(":", 1)[1] for shift_id in shift_ids]
    assert len(set(dates)) == len(dates)
    assert date(2026, 12, 13).isoformat() not in dates

    assert (
        check_rota(
            rota,
            config=config,
            employees=employees,
            absences=absences,
            events=[],
            manager_rules=rules,
        )
        == []
    )


# --- several only_venues rules of one person intersect ------------------------------


def test_two_only_venues_rules_intersect(
    config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    fixed = [Assignment(shift_id=BISTRO_MON, employee_id="service-04")]

    wide = _solve(
        config, employees, absences, fixed_assignments=fixed, manager_rules=[ONLY_RESTAURANT_BISTRO]
    )
    assert wide.status == SolveStatus.optimal

    narrowed = _solve(
        config,
        employees,
        absences,
        fixed_assignments=fixed,
        manager_rules=[ONLY_RESTAURANT_BISTRO, ONLY_RESTAURANT],
    )
    assert narrowed.status == SolveStatus.infeasible
    assert narrowed.conflict_rule_ids == ["HR-10"]


# --- a rule for someone outside the scope ------------------------------------------


def test_rule_for_an_employee_outside_the_scope_is_ignored(
    config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    without = _solve(config, employees, absences)
    with_rule = _solve(config, employees, absences, manager_rules=[KITCHEN_RULE])

    assert with_rule.status == without.status
    assert with_rule.rota == without.rota


def test_no_split_shift_rule_without_two_shifts_on_any_date_changes_nothing(
    config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    """service-12 is eligible for at most one shift per date, so the rule is vacuous."""
    without = _solve(config, employees, absences)
    with_rule = _solve(config, employees, absences, manager_rules=[NO_SPLIT_FOR_12])

    assert with_rule.status == without.status
    assert with_rule.rota == without.rota


# --- fixed assignments a rule rules out --------------------------------------------


@pytest.mark.parametrize(
    ("shift_id", "rule"),
    [
        pytest.param(BISTRO_MON, ONLY_RESTAURANT, id="only_venues"),
        pytest.param(LUNCH_FRI, NEVER_FRIDAY, id="not_on_weekdays"),
    ],
)
def test_fixed_assignment_ruled_out_by_a_rule_is_reported_as_hr10(
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    shift_id: str,
    rule: ManagerRule,
) -> None:
    fixed = [Assignment(shift_id=shift_id, employee_id="service-04")]

    result = _solve(config, employees, absences, fixed_assignments=fixed, manager_rules=[rule])

    assert result.status == SolveStatus.infeasible
    assert result.rota is None
    assert result.conflict_rule_ids == ["HR-10"]
    assert result.conflict_assignments == fixed


def test_no_split_shift_core_names_both_fixed_assignments(
    config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    fixed = [
        Assignment(shift_id=LUNCH_FRI, employee_id="service-04"),
        Assignment(shift_id=EVENING_FRI, employee_id="service-04"),
    ]

    assert _solve(config, employees, absences, fixed_assignments=fixed).status == (
        SolveStatus.optimal
    )

    result = _solve(config, employees, absences, fixed_assignments=fixed, manager_rules=[NO_SPLIT])

    assert result.status == SolveStatus.infeasible
    assert result.conflict_rule_ids == ["HR-10"]
    assert result.conflict_assignments == fixed


# --- the rota store refuses a rota against a stored rule (NFR-10) -------------------


def test_publish_is_rejected_by_the_checker_with_stored_rules(
    tmp_path: Path, config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    store = RotaStore(tmp_path / "three_venues.db")
    result = _solve(config, employees, absences)
    assert result.rota is not None

    with pytest.raises(RotaRejectedError, match="rota rejected by checker: HR-10, HR-10, HR-10"):
        store.publish(
            result.rota.model_copy(update={"version": 1}),
            config=config,
            employees=employees,
            absences=absences,
            events=[],
            manager_rules=[ONLY_RESTAURANT, NEVER_SUNDAY, NO_SPLIT],
        )

    assert store.versions("service", W50) == []


# --- a new rule applies to a re-plan of a published week (FR-22) --------------------


def test_replan_moves_the_assignments_a_new_rule_rules_out(
    tmp_path: Path, config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    store = RotaStore(tmp_path / "three_venues.db")
    published = _publish_rule_free_v1(config, employees, absences, store)
    rules = [ONLY_RESTAURANT, NEVER_SUNDAY]

    base = published_base(
        config,
        published,
        employees=employees,
        absences=absences,
        events=[],
        manager_rules=rules,
    )
    assert sorted(base.invalid_shift_ids) == [BISTRO_MON, EVENING_SUN]

    result = replan_week(
        config,
        published,
        employees=employees,
        absences=absences,
        events=[],
        manager_rules=rules,
        time_limit_s=30.0,
        num_workers=1,
        random_seed=0,
    )

    assert result.solve_result.status == SolveStatus.optimal
    assert result.affected_shift_ids == [BISTRO_MON, EVENING_SUN]
    assert [(c.shift_id, c.removed, c.added) for c in result.changes] == [
        (BISTRO_MON, ["service-04"], [None]),
        (EVENING_SUN, ["service-04"], [None]),
    ]
    assert result.affected_employee_ids == ["service-04"]
    assert result.solve_result.rota is not None
    assert (
        check_rota(
            result.solve_result.rota,
            config=config,
            employees=employees,
            absences=absences,
            events=[],
            manager_rules=rules,
        )
        == []
    )


def test_replan_with_a_new_split_shift_rule_is_infeasible(
    tmp_path: Path, config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    store = RotaStore(tmp_path / "three_venues.db")
    published = _publish_rule_free_v1(config, employees, absences, store)
    assert LUNCH_FRI in _shift_ids_of(published, "service-04")
    assert EVENING_FRI in _shift_ids_of(published, "service-04")

    result = replan_week(
        config,
        published,
        employees=employees,
        absences=absences,
        events=[],
        manager_rules=[NO_SPLIT],
        time_limit_s=30.0,
        num_workers=1,
        random_seed=0,
    )

    assert result.affected_shift_ids == []
    assert result.solve_result.status == SolveStatus.infeasible
    assert result.solve_result.conflict_rule_ids == ["HR-10"]
    assert result.solve_result.conflict_assignments == [
        Assignment(shift_id=LUNCH_FRI, employee_id="service-04"),
        Assignment(shift_id=EVENING_FRI, employee_id="service-04"),
    ]


# --- the substitute search drops candidates a rule rules out (D-32) ----------------


def test_find_substitutes_skips_a_candidate_a_rule_rules_out(
    tmp_path: Path, config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    store = RotaStore(tmp_path / "three_venues.db")
    published = _publish_rule_free_v1(config, employees, absences, store)
    with_absence = [
        *absences,
        Absence(employee_id="service-04", start_date=FRIDAY, end_date=FRIDAY, kind="unavailable"),
    ]

    def _candidate_ids(manager_rules: list[ManagerRule] | None) -> list[str | None]:
        result = find_substitutes(
            config,
            published,
            LUNCH_FRI,
            employees=employees,
            absences=with_absence,
            events=[],
            manager_rules=manager_rules,
            time_limit_s=10.0,
            random_seed=0,
        )
        return [candidate.employee_id for candidate in result.candidates]

    assert _candidate_ids(None) == ["service-08", "service-05", "service-14", None]
    assert _candidate_ids([ONLY_BISTRO_FOR_08]) == ["service-05", "service-14", None]

    base = published_base(
        config,
        published,
        employees=employees,
        absences=with_absence,
        events=[],
        manager_rules=[ONLY_BISTRO_FOR_08],
    )
    assert EVENING_THU in base.invalid_shift_ids
