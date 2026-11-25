from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from shift_planner.config.loader import load_config
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Event, ShiftSource

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_START = date(2026, 12, 7)


def _three_venues():
    return load_config(REPO_ROOT / "config" / "three_venues.yaml")


def _single_venue():
    return load_config(REPO_ROOT / "config" / "single_venue.yaml")


def _event(**overrides: object) -> Event:
    base: dict[str, object] = {
        "id": "e1",
        "venue_id": "event_venue",
        "on_date": date(2026, 12, 12),
        "start": "18:00",
        "end": "02:00",
        "guests": 120,
        "kind": "wedding",
    }
    base.update(overrides)
    return Event.model_validate(base)


# --- expected values (prompt section 3) ---------------------------------


def test_three_venues_service_scope_no_events() -> None:
    instances = build_shift_instances(_three_venues(), "service", WEEK_START, [])
    assert len(instances) == 31
    assert sum(i.headcount for i in instances) == 49


def test_three_venues_kitchen_scope_no_events() -> None:
    instances = build_shift_instances(_three_venues(), "kitchen", WEEK_START, [])
    assert len(instances) == 29
    assert sum(i.headcount for i in instances) == 49


def test_three_venues_service_scope_with_120_guest_event() -> None:
    event = _event(guests=120)
    instances = build_shift_instances(_three_venues(), "service", WEEK_START, [event])
    assert len(instances) == 33
    assert sum(i.headcount for i in instances) == 53

    event_instances = {i.id: i for i in instances if i.source == ShiftSource.event}
    assert event_instances["e1:lead"].role == "service_lead"
    assert event_instances["e1:lead"].headcount == 1
    assert event_instances["e1:service"].role == "station"
    assert event_instances["e1:service"].headcount == 3


def test_three_venues_kitchen_scope_with_120_guest_event() -> None:
    event = _event(guests=120)
    instances = build_shift_instances(_three_venues(), "kitchen", WEEK_START, [event])
    assert len(instances) == 30
    assert sum(i.headcount for i in instances) == 51

    event_instance = next(i for i in instances if i.source == ShiftSource.event)
    assert event_instance.id == "e1:kitchen"
    assert event_instance.role == "cook"
    assert event_instance.headcount == 2


def test_largest_remainder_split_100_guests() -> None:
    event = _event(guests=100)
    config = _three_venues()

    service_instances = build_shift_instances(config, "service", WEEK_START, [event])
    kitchen_instances = build_shift_instances(config, "kitchen", WEEK_START, [event])

    service_event = next(i for i in service_instances if i.id == "e1:service")
    lead_event = next(i for i in service_instances if i.id == "e1:lead")
    kitchen_event = next(i for i in kitchen_instances if i.id == "e1:kitchen")

    assert kitchen_event.headcount == 2
    assert service_event.headcount == 2
    assert lead_event.headcount == 1


def test_single_venue_all_scope_no_events() -> None:
    instances = build_shift_instances(_single_venue(), "all", WEEK_START, [])
    assert len(instances) == 22
    assert sum(i.headcount for i in instances) == 34


# --- ids and midnight handling -------------------------------------------


def test_template_instance_id_format() -> None:
    instances = build_shift_instances(_three_venues(), "service", WEEK_START, [])
    assert any(i.id == "restaurant:lunch_station_1:2026-12-07" for i in instances)


def test_template_crossing_midnight_ends_next_day() -> None:
    config = _three_venues()
    instances = build_shift_instances(config, "kitchen", WEEK_START, [])
    dishwasher = next(i for i in instances if i.id == "restaurant:dishwasher_daily:2026-12-07")
    assert dishwasher.starts_at.date() == date(2026, 12, 7)
    assert dishwasher.ends_at.date() == date(2026, 12, 7)  # 14:00-23:00, same day

    event = _event(on_date=date(2026, 12, 12), start="22:00", end="01:00")
    instances = build_shift_instances(config, "kitchen", WEEK_START, [event])
    event_instance = next(i for i in instances if i.source == ShiftSource.event)
    assert event_instance.starts_at.date() == date(2026, 12, 12)
    assert event_instance.ends_at.date() == date(2026, 12, 13)


def test_instances_sorted_by_starts_at_then_id() -> None:
    instances = build_shift_instances(_three_venues(), "service", WEEK_START, [])
    keys = [(i.starts_at, i.id) for i in instances]
    assert keys == sorted(keys)


# --- PlanningDataError cases ----------------------------------------------


def test_unknown_scope_id_raises() -> None:
    with pytest.raises(PlanningDataError, match="unknown planning scope"):
        build_shift_instances(_three_venues(), "no_such_scope", WEEK_START, [])


def test_week_start_not_monday_raises() -> None:
    with pytest.raises(PlanningDataError, match="must be a Monday"):
        build_shift_instances(_three_venues(), "service", date(2026, 12, 8), [])


def test_unknown_event_venue_raises() -> None:
    event = _event(venue_id="no_such_venue")
    with pytest.raises(PlanningDataError, match="unknown venue id"):
        build_shift_instances(_three_venues(), "service", WEEK_START, [event])


def test_event_at_fixed_hours_venue_raises() -> None:
    event = _event(venue_id="restaurant")
    with pytest.raises(PlanningDataError, match="fixed_hours and cannot host events"):
        build_shift_instances(_three_venues(), "service", WEEK_START, [event])


def test_event_date_outside_week_raises() -> None:
    event = _event(on_date=date(2026, 12, 20))
    with pytest.raises(PlanningDataError, match="is outside week"):
        build_shift_instances(_three_venues(), "service", WEEK_START, [event])


def test_duplicate_event_ids_raises() -> None:
    event_a = _event(id="e1")
    event_b = _event(id="e1", on_date=date(2026, 12, 13))
    with pytest.raises(PlanningDataError, match="duplicate event id"):
        build_shift_instances(_three_venues(), "service", WEEK_START, [event_a, event_b])


def test_event_crossing_midnight_after_latest_end_raises() -> None:
    event = _event(start="22:00", end="02:30")
    with pytest.raises(PlanningDataError, match="after.*latest_end"):
        build_shift_instances(_three_venues(), "service", WEEK_START, [event])


def test_event_crossing_midnight_exactly_at_latest_end_accepted() -> None:
    event = _event(start="22:00", end="02:00")
    build_shift_instances(_three_venues(), "service", WEEK_START, [event])


def test_event_same_day_late_end_without_crossing_midnight_accepted() -> None:
    event = _event(start="12:00", end="23:00")
    build_shift_instances(_three_venues(), "service", WEEK_START, [event])
