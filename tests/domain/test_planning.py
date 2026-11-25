from __future__ import annotations

from datetime import date, datetime

import pytest
from pydantic import ValidationError

from shift_planner.domain.planning import (
    Assignment,
    Event,
    Rota,
    RotaStatus,
    ShiftInstance,
    ShiftSource,
)


def _event(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "e1",
        "venue_id": "event_venue",
        "on_date": date(2026, 12, 12),
        "start": "18:00",
        "end": "23:00",
        "guests": 80,
        "kind": "wedding",
    }
    base.update(overrides)
    return base


def test_event_valid() -> None:
    event = Event.model_validate(_event())
    assert event.guests == 80


def test_event_end_equal_start_rejected() -> None:
    with pytest.raises(ValidationError, match="must not equal start"):
        Event.model_validate(_event(start="18:00", end="18:00"))


def test_event_end_before_start_allowed_crosses_midnight() -> None:
    event = Event.model_validate(_event(start="22:00", end="02:00"))
    assert event.end < event.start


def test_event_guests_below_one_rejected() -> None:
    with pytest.raises(ValidationError, match="guests must be >= 1"):
        Event.model_validate(_event(guests=0))


def _shift(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "s1",
        "venue_id": "restaurant",
        "on_date": date(2026, 12, 12),
        "starts_at": datetime(2026, 12, 12, 17, 30),
        "ends_at": datetime(2026, 12, 12, 23, 0),
        "area": "service",
        "role": "station",
        "headcount": 1,
        "source": "template",
    }
    base.update(overrides)
    return base


def test_shift_instance_valid() -> None:
    shift = ShiftInstance.model_validate(_shift())
    assert shift.event_id is None


def test_shift_instance_ends_before_starts_rejected() -> None:
    with pytest.raises(ValidationError, match="ends_at must be after starts_at"):
        ShiftInstance.model_validate(
            _shift(
                starts_at=datetime(2026, 12, 12, 23, 0),
                ends_at=datetime(2026, 12, 12, 17, 30),
            )
        )


def test_shift_instance_headcount_below_one_rejected() -> None:
    with pytest.raises(ValidationError, match="headcount must be >= 1"):
        ShiftInstance.model_validate(_shift(headcount=0))


def test_shift_instance_event_id_required_for_event_source() -> None:
    with pytest.raises(ValidationError, match="event_id must be set"):
        ShiftInstance.model_validate(_shift(source="event", event_id=None))


def test_shift_instance_event_id_forbidden_for_template_source() -> None:
    with pytest.raises(ValidationError, match="event_id must be set"):
        ShiftInstance.model_validate(_shift(source="template", event_id="e1"))


def test_shift_instance_event_source_with_event_id_accepted() -> None:
    shift = ShiftInstance.model_validate(_shift(source="event", event_id="e1", id="e1:service"))
    assert shift.source == ShiftSource.event
    assert shift.event_id == "e1"


def _rota(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "scope_id": "service",
        "week_start": date(2026, 12, 7),
        "assignments": [],
        "status": "proposed",
        "version": 1,
    }
    base.update(overrides)
    return base


def test_rota_valid() -> None:
    rota = Rota.model_validate(_rota())
    assert rota.status == RotaStatus.proposed


def test_rota_week_start_not_monday_rejected() -> None:
    with pytest.raises(ValidationError, match="must be a Monday"):
        Rota.model_validate(_rota(week_start=date(2026, 12, 8)))


def test_rota_version_below_one_rejected() -> None:
    with pytest.raises(ValidationError, match="version must be >= 1"):
        Rota.model_validate(_rota(version=0))


def test_assignment_external_placeholder_has_no_employee_id() -> None:
    assignment = Assignment.model_validate({"shift_id": "s1", "employee_id": None})
    assert assignment.employee_id is None


def test_assignment_with_employee() -> None:
    assignment = Assignment.model_validate({"shift_id": "s1", "employee_id": "service-01"})
    assert assignment.employee_id == "service-01"
