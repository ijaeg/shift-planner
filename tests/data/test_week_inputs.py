from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.sources import DataSourceError
from shift_planner.data.week_inputs import load_week_inputs
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Event
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Absence
from shift_planner.memory import ManagerRuleStore
from shift_planner.solver import solve_week
from shift_planner.solver.solve import SolveStatus
from shift_planner.store import RotaStore
from shift_planner.store.inputs import AbsenceStore, EventStore

REPO_ROOT = Path(__file__).resolve().parents[2]
W50 = date(2026, 12, 7)  # a Monday
W51 = date(2026, 12, 14)  # the following Monday
DATA_BASE = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"


def _config() -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / "three_venues.yaml")


def _employee_source() -> FileEmployeeSource:
    return FileEmployeeSource(DATA_BASE / "employees.json")


def _file_absence_source() -> FileAbsenceSource:
    return FileAbsenceSource(DATA_BASE / "absences.json")


def _wedding() -> Event:
    return Event(
        id="wedding",
        venue_id="event_venue",
        on_date=date(2026, 12, 12),
        start="18:00",
        end="02:00",
        guests=120,
        kind="wedding",
    )


def _restaurant_party() -> Event:
    return Event(
        id="restaurant_party",
        venue_id="restaurant",
        on_date=date(2026, 12, 12),
        start="18:00",
        end="23:00",
        guests=60,
        kind="party",
    )


# --- Case 8: merge of file and stored sources -----------------------------------


def test_load_week_inputs_merges_sources(tmp_path: Path) -> None:
    config = _config()
    employee_source = _employee_source()
    file_absences = _file_absence_source()
    absence_store = AbsenceStore(tmp_path / "inputs.db")
    event_store = EventStore(tmp_path / "inputs.db")
    rota_store = RotaStore(tmp_path / "rotas.db")

    employees = employee_source.list_employees()
    friday = date(2026, 12, 11)
    absence_store.add_absence(
        Absence(employee_id="service-04", start_date=friday, end_date=friday, kind="unavailable"),
        employees=employees,
    )
    event_store.add_event(_wedding(), config=config)
    event_store.add_event(_restaurant_party(), config=config)

    inputs = load_week_inputs(
        "service",
        W50,
        employee_source=employee_source,
        absence_sources=[file_absences, absence_store],
        event_source=event_store,
        rota_store=rota_store,
    )

    assert inputs.employees == employees
    file_absences_w50 = file_absences.list_absences(W50, W50 + timedelta(days=6))
    assert len(file_absences_w50) == 4
    assert len(inputs.absences) == 5
    assert inputs.absences[:4] == file_absences_w50
    assert inputs.absences[4].employee_id == "service-04"
    assert inputs.events == [_wedding(), _restaurant_party()]
    assert inputs.previous_work_end == {}
    assert inputs.manager_rules == []


def test_load_week_inputs_reads_the_stored_manager_rules(tmp_path: Path) -> None:
    config = _config()
    employee_source = _employee_source()
    rule_store = ManagerRuleStore(tmp_path / "inputs.db")
    no_split = ManagerRule(
        kind=ManagerRuleKind.no_split_shift,
        employee_id="service-04",
        text="no split shifts",
        created_on=date(2026, 11, 30),
    )
    rule_store.add_rule(no_split, config=config, employees=employee_source.list_employees())

    inputs = load_week_inputs(
        "service",
        W50,
        employee_source=employee_source,
        absence_sources=[_file_absence_source()],
        event_source=EventStore(tmp_path / "inputs.db"),
        rota_store=RotaStore(tmp_path / "rotas.db"),
        rule_store=rule_store,
    )

    assert inputs.manager_rules == [no_split]


# --- Case 9: unknown employee id in an absence source ---------------------------


class _FakeAbsenceSourceWithUnknownEmployee:
    def list_absences(self, start: date, end: date) -> list[Absence]:
        return [Absence(employee_id="nobody", start_date=start, end_date=start, kind="holiday")]


def test_load_week_inputs_unknown_absence_employee_raises(tmp_path: Path) -> None:
    rota_store = RotaStore(tmp_path / "rotas.db")

    with pytest.raises(DataSourceError, match="nobody"):
        load_week_inputs(
            "service",
            W50,
            employee_source=_employee_source(),
            absence_sources=[_FakeAbsenceSourceWithUnknownEmployee()],
            event_source=EventStore(tmp_path / "inputs.db"),
            rota_store=rota_store,
        )


# --- Case 10: non-Monday week_start ----------------------------------------------


def test_load_week_inputs_non_monday_raises(tmp_path: Path) -> None:
    rota_store = RotaStore(tmp_path / "rotas.db")

    with pytest.raises(PlanningDataError):
        load_week_inputs(
            "service",
            date(2026, 12, 8),
            employee_source=_employee_source(),
            absence_sources=[_file_absence_source()],
            event_source=EventStore(tmp_path / "inputs.db"),
            rota_store=rota_store,
        )


# --- Case 11: integration with the solver and the rota store -------------------


def test_load_week_inputs_integration_with_solver_and_rota_store(tmp_path: Path) -> None:
    config = _config()
    employee_source = _employee_source()
    file_absences = _file_absence_source()
    event_store = EventStore(tmp_path / "inputs.db")
    rota_store = RotaStore(tmp_path / "rotas.db")

    event_store.add_event(_wedding(), config=config)
    event_store.add_event(_restaurant_party(), config=config)

    inputs = load_week_inputs(
        "service",
        W50,
        employee_source=employee_source,
        absence_sources=[file_absences],
        event_source=event_store,
        rota_store=rota_store,
    )

    result = solve_week(
        config,
        "service",
        W50,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
        previous_work_end=inputs.previous_work_end or None,
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )
    assert result.status == SolveStatus.optimal
    assert result.stage_values == {
        "sg1": 42229,
        "sg2_external": 3750,
        "sg2_mini_job": 2460,
        "sg3": 4,
        "sg4": 0,
        "sg5": 0,
    }
    assert result.rota is not None

    rota_v1 = result.rota.model_copy(update={"version": 1})
    rota_store.publish(
        rota_v1,
        config=config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
    )

    next_week_inputs = load_week_inputs(
        "service",
        W51,
        employee_source=employee_source,
        absence_sources=[file_absences],
        event_source=event_store,
        rota_store=rota_store,
    )
    assert next_week_inputs.previous_work_end == rota_store.previous_work_end("service", W51)
    assert next_week_inputs.previous_work_end != {}
