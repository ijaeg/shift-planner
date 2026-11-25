from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Event, ShiftSource

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_START = date(2026, 12, 7)


def _three_venues():
    return load_config(REPO_ROOT / "config" / "three_venues.yaml")


def _single_venue():
    return load_config(REPO_ROOT / "config" / "single_venue.yaml")


def _fixed_hours_config() -> PlanningConfig:
    return PlanningConfig.model_validate(
        {
            "areas": [
                {"area": "kitchen", "roles": ["cook"]},
                {"area": "service", "roles": ["service_lead", "station"]},
                {"area": "dishwashing", "roles": ["dishwasher"]},
            ],
            "extra_qualifications": ["event_lead"],
            "venues": [
                {
                    "id": "restaurant",
                    "name": "Fixed-hours Restaurant",
                    "type": "fixed_hours",
                    "opening_hours": {"mon": {"open": "10:00", "close": "22:00"}},
                    "shift_templates": [
                        {
                            "id": "t1",
                            "weekdays": ["mon"],
                            "start": "10:00",
                            "end": "18:00",
                            "area": "service",
                            "role": "station",
                            "headcount": 1,
                        }
                    ],
                },
            ],
            "planning_scopes": [
                {"id": "service", "name": "Service", "areas": ["service"]},
                {"id": "kitchen", "name": "Kitchen", "areas": ["kitchen", "dishwashing"]},
            ],
            "event_staffing": {
                "areas": {
                    "kitchen": {"role": "cook", "guests_per_staff": 40},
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
                "breaks": [{"worked_more_than_min": 360, "break_min": 30}],
                "split_break_max_min": 180,
                "split_span_max_min": 540,
                "split_span_includes_break": False,
                "mini_job_monthly_cap_eur": 603,
            },
        }
    )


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
    assert sum(i.headcount for i in instances) == 54

    event_instances = {i.id: i for i in instances if i.source == ShiftSource.event}
    assert event_instances["e1:lead"].role == "service_lead"
    assert event_instances["e1:lead"].headcount == 1
    assert event_instances["e1:lead"].requires_qualification == "event_lead"
    assert event_instances["e1:service"].role == "station"
    assert event_instances["e1:service"].headcount == 4


def test_three_venues_kitchen_scope_with_120_guest_event() -> None:
    event = _event(guests=120)
    instances = build_shift_instances(_three_venues(), "kitchen", WEEK_START, [event])
    assert len(instances) == 31
    assert sum(i.headcount for i in instances) == 53

    event_instances = {i.id: i for i in instances if i.source == ShiftSource.event}
    assert event_instances["e1:kitchen"].role == "cook"
    assert event_instances["e1:kitchen"].headcount == 3
    assert event_instances["e1:dishwashing"].role == "dishwasher"
    assert event_instances["e1:dishwashing"].headcount == 1


def test_three_venues_second_event_at_mixed_venue_adds_to_demand() -> None:
    config = _three_venues()
    wedding = _event(guests=120)
    second = _event(
        id="e2", venue_id="restaurant", start="18:00", end="23:00", guests=60, kind="other"
    )

    service_instances = build_shift_instances(config, "service", WEEK_START, [wedding, second])
    kitchen_instances = build_shift_instances(config, "kitchen", WEEK_START, [wedding, second])

    assert len(service_instances) == 35
    assert sum(i.headcount for i in service_instances) == 57
    assert len(kitchen_instances) == 33
    assert sum(i.headcount for i in kitchen_instances) == 56


def test_three_venues_100_guest_event_headcounts() -> None:
    event = _event(guests=100)
    config = _three_venues()

    service_instances = build_shift_instances(config, "service", WEEK_START, [event])
    kitchen_instances = build_shift_instances(config, "kitchen", WEEK_START, [event])

    service_event = next(i for i in service_instances if i.id == "e1:service")
    lead_event = next(i for i in service_instances if i.id == "e1:lead")
    kitchen_event = next(i for i in kitchen_instances if i.id == "e1:kitchen")
    dishwashing_event = next(i for i in kitchen_instances if i.id == "e1:dishwashing")

    assert service_event.headcount == 4
    assert lead_event.headcount == 1
    assert kitchen_event.headcount == 3
    assert dishwashing_event.headcount == 1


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
        build_shift_instances(_fixed_hours_config(), "service", WEEK_START, [event])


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
