from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from shift_planner.config.loader import load_config
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.planning import Event
from shift_planner.solver.solve import SolveStatus, solve_week
from shift_planner.store import EventStore, RotaStore

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_PATH = REPO_ROOT / "src" / "shift_planner" / "ui" / "app.py"
WEEK_START = date(2026, 12, 7)  # a Monday


def _three_venues_events() -> list[Event]:
    return [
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
    ]


def _load_three_venues() -> tuple[object, list, list]:
    config = load_config(REPO_ROOT / "config" / "three_venues.yaml")
    base = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"
    employees = FileEmployeeSource(base / "employees.json").list_employees()
    absences = FileAbsenceSource(base / "absences.json").list_absences(
        WEEK_START, WEEK_START + timedelta(days=6)
    )
    return config, employees, absences


# --- 8: defaults ---------------------------------------------------------------


def test_app_starts_with_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHIFT_PLANNER_DB_DIR", str(tmp_path))
    at = AppTest.from_file(str(APP_PATH))
    at.run(timeout=60)

    assert not at.exception
    assert not at.error
    assert any("No rota for this week yet" in info.value for info in at.info)


# --- 9: plan a week via the developer action -----------------------------------


def test_app_plan_week_service_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHIFT_PLANNER_DB_DIR", str(tmp_path))
    config = load_config(REPO_ROOT / "config" / "three_venues.yaml")
    event_store = EventStore(tmp_path / "three_venues.db")
    for event in _three_venues_events():
        event_store.add_event(event, config=config)

    at = AppTest.from_file(str(APP_PATH))
    at.run(timeout=60)

    at.get_by_key("config").select("three_venues").run(timeout=60)
    at.get_by_key("scope").select("Service").run(timeout=60)
    at.get_by_key("week").set_value(WEEK_START).run(timeout=60)
    at.get_by_key("plan_week").click().run(timeout=60)

    assert not at.exception
    assert not at.error
    assert any("Optimal plan · proposed v1" in md.value for md in at.markdown)
    assert [tab.label for tab in at.tabs] == ["Demo Restaurant", "Demo Bistro", "Demo Event Hall"]

    venue_names = {"Demo Restaurant", "Demo Bistro", "Demo Event Hall"}
    assert any(
        "External – book" in warning.value or any(name in warning.value for name in venue_names)
        for warning in at.warning
    )
    assert any("Unmet wishes: none" in caption.value for caption in at.caption)


# --- 10: published view --------------------------------------------------------


def test_app_shows_published_rota(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHIFT_PLANNER_DB_DIR", str(tmp_path))
    config, employees, absences = _load_three_venues()
    events = _three_venues_events()

    solved = solve_week(
        config,
        "service",
        WEEK_START,
        employees=employees,
        absences=absences,
        events=events,
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )
    assert solved.status == SolveStatus.optimal
    assert solved.rota is not None

    store = RotaStore(tmp_path / "three_venues.db")
    rota_v1 = solved.rota.model_copy(update={"version": 1})
    store.publish(rota_v1, config=config, employees=employees, absences=absences, events=events)

    at = AppTest.from_file(str(APP_PATH))
    at.run(timeout=60)

    at.get_by_key("config").select("three_venues").run(timeout=60)
    at.get_by_key("scope").select("Service").run(timeout=60)
    at.get_by_key("week").set_value(WEEK_START).run(timeout=60)

    assert not at.exception
    assert not at.error
    assert any("Published v1" in md.value for md in at.markdown)
    assert len(at.tabs) == 3
