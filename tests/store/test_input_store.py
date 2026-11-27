from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileEmployeeSource
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Event
from shift_planner.domain.staff import Absence, Employee
from shift_planner.store import RotaStore
from shift_planner.store.inputs import AbsenceStore, EventStore, InputStoreError

REPO_ROOT = Path(__file__).resolve().parents[2]
W50 = date(2026, 12, 7)  # a Monday
W51 = date(2026, 12, 14)  # the following Monday


def _config() -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / "three_venues.yaml")


def _employees() -> list[Employee]:
    base = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"
    return FileEmployeeSource(base / "employees.json").list_employees()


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


# --- Case 1: add, list, persist across instances -----------------------------


def test_add_events_and_list_persists_across_instances(tmp_path: Path) -> None:
    config = _config()
    db_path = tmp_path / "inputs.db"
    store = EventStore(db_path)

    store.add_event(_wedding(), config=config)
    store.add_event(_restaurant_party(), config=config)

    assert store.list_events(W50, W50 + timedelta(days=6)) == [_wedding(), _restaurant_party()]

    reopened = EventStore(db_path)
    assert reopened.list_events(W50, W50 + timedelta(days=6)) == [
        _wedding(),
        _restaurant_party(),
    ]
    assert reopened.list_events(W51, W51 + timedelta(days=6)) == []


# --- Case 2: duplicate id -------------------------------------------------------


def test_add_event_duplicate_id_raises(tmp_path: Path) -> None:
    config = _config()
    store = EventStore(tmp_path / "inputs.db")
    store.add_event(_wedding(), config=config)
    store.add_event(_restaurant_party(), config=config)

    with pytest.raises(InputStoreError):
        store.add_event(_wedding(), config=config)

    assert store.list_events(W50, W50 + timedelta(days=6)) == [_wedding(), _restaurant_party()]


# --- Case 3: invalid events, nothing stored -------------------------------------


def _unknown_venue_event() -> Event:
    return Event(
        id="bad_venue",
        venue_id="nowhere",
        on_date=date(2026, 12, 12),
        start="18:00",
        end="20:00",
        guests=10,
        kind="test",
    )


def _overnight_event() -> Event:
    return Event(
        id="overnight",
        venue_id="event_venue",
        on_date=date(2026, 12, 12),
        start="20:00",
        end="03:00",
        guests=50,
        kind="test",
    )


@pytest.mark.parametrize(
    ("make_event", "expected_message"),
    [
        (_unknown_venue_event, "unknown venue id 'nowhere'"),
        (_overnight_event, "after latest_end"),
    ],
)
def test_add_event_invalid_raises_and_stores_nothing(
    tmp_path: Path, make_event: object, expected_message: str
) -> None:
    config = _config()
    store = EventStore(tmp_path / "inputs.db")

    with pytest.raises(PlanningDataError, match=re.escape(expected_message)):
        store.add_event(make_event(), config=config)  # type: ignore[operator]

    assert store.list_events(W50, W50 + timedelta(days=6)) == []


# --- Case 4: delete_event -------------------------------------------------------


def test_delete_event(tmp_path: Path) -> None:
    config = _config()
    store = EventStore(tmp_path / "inputs.db")
    store.add_event(_wedding(), config=config)
    store.add_event(_restaurant_party(), config=config)

    store.delete_event("wedding")
    assert store.list_events(W50, W50 + timedelta(days=6)) == [_restaurant_party()]

    with pytest.raises(InputStoreError):
        store.delete_event("wedding")


# --- Case 5: absences add, list, delete -----------------------------------------


def test_absences_add_list_and_delete(tmp_path: Path) -> None:
    employees = _employees()
    store = AbsenceStore(tmp_path / "inputs.db")
    friday = date(2026, 12, 11)
    week50_end = W50 + timedelta(days=6)
    week51_end = W51 + timedelta(days=6)

    number1 = store.add_absence(
        Absence(employee_id="service-04", start_date=friday, end_date=friday, kind="unavailable"),
        employees=employees,
    )
    assert number1 == 1

    number2 = store.add_absence(
        Absence(
            employee_id="service-03",
            start_date=date(2026, 12, 10),
            end_date=date(2026, 12, 15),
            kind="holiday",
        ),
        employees=employees,
    )
    assert number2 == 2

    assert [a.employee_id for a in store.list_absences(W50, week50_end)] == [
        "service-04",
        "service-03",
    ]
    assert [a.employee_id for a in store.list_absences(W51, week51_end)] == ["service-03"]
    assert [entry.number for entry in store.list_entries(W50, week50_end)] == [1, 2]

    store.delete_absence(1)
    assert [a.employee_id for a in store.list_absences(W50, week50_end)] == ["service-03"]

    with pytest.raises(InputStoreError):
        store.delete_absence(1)


# --- Case 6: unknown employee ----------------------------------------------------


def test_add_absence_unknown_employee_raises(tmp_path: Path) -> None:
    employees = _employees()
    store = AbsenceStore(tmp_path / "inputs.db")

    with pytest.raises(InputStoreError):
        store.add_absence(
            Absence(employee_id="nobody", start_date=W50, end_date=W50, kind="unavailable"),
            employees=employees,
        )

    assert store.list_absences(W50, W50 + timedelta(days=6)) == []


# --- Case 7b: next_event_id -----------------------------------------------------


def test_next_event_id_on_empty_store(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "inputs.db")
    assert store.next_event_id("event_venue", date(2026, 12, 12)) == "event_venue-2026-12-12-1"


def test_next_event_id_picks_smallest_free_number(tmp_path: Path) -> None:
    config = _config()
    store = EventStore(tmp_path / "inputs.db")
    on_date = date(2026, 12, 12)
    store.add_event(
        Event(
            id="event_venue-2026-12-12-1",
            venue_id="event_venue",
            on_date=on_date,
            start="12:00",
            end="16:00",
            guests=30,
            kind="test",
        ),
        config=config,
    )
    store.add_event(
        Event(
            id="event_venue-2026-12-12-3",
            venue_id="event_venue",
            on_date=on_date,
            start="12:00",
            end="16:00",
            guests=30,
            kind="test",
        ),
        config=config,
    )

    assert store.next_event_id("event_venue", on_date) == "event_venue-2026-12-12-2"
    assert store.next_event_id("restaurant", on_date) == "restaurant-2026-12-12-1"


# --- Case 7: EventStore, AbsenceStore and RotaStore share a db file -------------


def test_event_absence_and_rota_stores_share_db_file(tmp_path: Path) -> None:
    db_path = tmp_path / "shared.db"
    event_store = EventStore(db_path)
    absence_store = AbsenceStore(db_path)
    rota_store = RotaStore(db_path)

    assert event_store.list_events(W50, W50 + timedelta(days=6)) == []
    assert absence_store.list_absences(W50, W50 + timedelta(days=6)) == []
    assert rota_store.versions("service", W50) == []
