from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileEmployeeSource
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind, StoredManagerRule
from shift_planner.domain.staff import Employee
from shift_planner.memory import ManagerRuleError, ManagerRuleStore
from shift_planner.store import RotaStore

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_BASE = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"
W50 = date(2026, 12, 7)  # a Monday
CREATED_ON = date(2026, 11, 30)


@pytest.fixture
def config() -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / "three_venues.yaml")


@pytest.fixture
def employees() -> list[Employee]:
    return FileEmployeeSource(DATA_BASE / "employees.json").list_employees()


def _only_restaurant(employee_id: str = "service-04") -> ManagerRule:
    return ManagerRule(
        kind=ManagerRuleKind.only_venues,
        employee_id=employee_id,
        venue_ids=["restaurant"],
        text="works only in the restaurant",
        created_on=CREATED_ON,
    )


def _no_split(employee_id: str = "service-04") -> ManagerRule:
    return ManagerRule(
        kind=ManagerRuleKind.no_split_shift,
        employee_id=employee_id,
        text="no split shifts",
        created_on=CREATED_ON,
    )


# --- add, list and survive a new store instance ------------------------------------


def test_added_rules_are_numbered_and_survive_a_new_store_instance(
    tmp_path: Path, config: PlanningConfig, employees: list[Employee]
) -> None:
    db_path = tmp_path / "three_venues.db"
    store = ManagerRuleStore(db_path)

    first = store.add_rule(_only_restaurant(), config=config, employees=employees)
    second = store.add_rule(_no_split(), config=config, employees=employees)
    assert (first, second) == (1, 2)

    reopened = ManagerRuleStore(db_path)
    assert reopened.list_entries() == [
        StoredManagerRule(number=1, rule=_only_restaurant()),
        StoredManagerRule(number=2, rule=_no_split()),
    ]
    assert reopened.list_rules() == [_only_restaurant(), _no_split()]


def test_rule_table_and_rota_table_coexist_in_one_file(
    tmp_path: Path, config: PlanningConfig, employees: list[Employee]
) -> None:
    db_path = tmp_path / "three_venues.db"
    rule_store = ManagerRuleStore(db_path)
    rota_store = RotaStore(db_path)

    rule_store.add_rule(_no_split(), config=config, employees=employees)

    with closing(sqlite3.connect(db_path)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert {"manager_rules", "rota_versions"} <= tables
    assert rule_store.list_rules() == [_no_split()]
    assert rota_store.versions("service", W50) == []


# --- delete -----------------------------------------------------------------------


def test_delete_rule_keeps_the_other_and_the_next_number(
    tmp_path: Path, config: PlanningConfig, employees: list[Employee]
) -> None:
    store = ManagerRuleStore(tmp_path / "three_venues.db")
    store.add_rule(_only_restaurant(), config=config, employees=employees)
    store.add_rule(_no_split(), config=config, employees=employees)

    store.delete_rule(1)

    assert store.list_entries() == [StoredManagerRule(number=2, rule=_no_split())]
    assert store.add_rule(_only_restaurant(), config=config, employees=employees) == 3


def test_delete_unknown_number_raises(tmp_path: Path) -> None:
    store = ManagerRuleStore(tmp_path / "three_venues.db")

    with pytest.raises(ManagerRuleError, match="unknown manager rule number 7"):
        store.delete_rule(7)


# --- validation before the write --------------------------------------------------


@pytest.mark.parametrize(
    ("rule_kwargs", "message"),
    [
        (
            {"kind": "no_split_shift", "employee_id": "nobody"},
            "unknown employee id 'nobody'",
        ),
        (
            {"kind": "only_venues", "employee_id": "service-04", "venue_ids": ["harbour"]},
            "unknown venue id 'harbour'",
        ),
        (
            {"kind": "only_venues", "employee_id": "service-03", "venue_ids": ["bistro"]},
            "employee 'service-03' is not allowed at venue 'bistro'",
        ),
    ],
)
def test_invalid_rule_raises_and_stores_nothing(
    tmp_path: Path,
    config: PlanningConfig,
    employees: list[Employee],
    rule_kwargs: dict[str, object],
    message: str,
) -> None:
    store = ManagerRuleStore(tmp_path / "three_venues.db")
    data: dict[str, object] = {"text": "some instruction", "created_on": CREATED_ON}
    data.update(rule_kwargs)
    rule = ManagerRule.model_validate(data)

    with pytest.raises(ManagerRuleError, match=message):
        store.add_rule(rule, config=config, employees=employees)

    assert store.list_entries() == []


def test_validate_rule_checks_without_storing(
    tmp_path: Path, config: PlanningConfig, employees: list[Employee]
) -> None:
    store = ManagerRuleStore(tmp_path / "three_venues.db")

    assert store.validate_rule(_only_restaurant(), config=config, employees=employees) is None
    assert store.list_entries() == []

    with pytest.raises(ManagerRuleError, match="unknown employee id 'nobody'"):
        store.validate_rule(_no_split("nobody"), config=config, employees=employees)

    assert store.list_entries() == []
