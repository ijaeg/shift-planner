"""Weekly shift demand from templates and events (spec §4, §9, D-16)."""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.models import Area, VenueType, Weekday
from shift_planner.domain.planning import Event, ShiftInstance, ShiftSource

_WEEKDAYS_BY_INDEX = list(Weekday)


class PlanningDataError(Exception):
    """Raised when the scope, week or events given to the demand builder are invalid."""


def _largest_remainder_split(total: int, shares: dict[Area, float]) -> dict[Area, int]:
    exact = {area: total * share for area, share in shares.items()}
    floors = {area: math.floor(value) for area, value in exact.items()}
    remainder = total - sum(floors.values())

    area_order = {area: index for index, area in enumerate(Area)}
    ranked = sorted(
        exact,
        key=lambda area: (-(exact[area] - floors[area]), area_order[area]),
    )

    result = dict(floors)
    for area in ranked[:remainder]:
        result[area] += 1
    return result


def _combine_with_overnight(on_date: date, start: time, end: time) -> tuple[datetime, datetime]:
    starts_at = datetime.combine(on_date, start)
    ends_at = datetime.combine(on_date, end)
    if end <= start:
        ends_at += timedelta(days=1)
    return starts_at, ends_at


def build_shift_instances(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    events: list[Event],
) -> list[ShiftInstance]:
    scope = next((s for s in config.planning_scopes if s.id == scope_id), None)
    if scope is None:
        raise PlanningDataError(f"unknown planning scope id {scope_id!r}")
    if week_start.weekday() != 0:
        raise PlanningDataError(f"week_start {week_start} must be a Monday")

    week_dates = [week_start + timedelta(days=i) for i in range(7)]
    week_date_set = set(week_dates)
    venues_by_id = {venue.id: venue for venue in config.venues}

    problems: list[str] = []
    seen_event_ids: set[str] = set()
    for event in events:
        if event.id in seen_event_ids:
            problems.append(f"duplicate event id {event.id!r}")
        seen_event_ids.add(event.id)

        venue = venues_by_id.get(event.venue_id)
        if venue is None:
            problems.append(f"event {event.id!r}: unknown venue id {event.venue_id!r}")
            continue
        if venue.type == VenueType.fixed_hours:
            problems.append(
                f"event {event.id!r}: venue {event.venue_id!r} is fixed_hours and cannot "
                "host events"
            )
        if event.on_date not in week_date_set:
            problems.append(
                f"event {event.id!r}: date {event.on_date} is outside week starting {week_start}"
            )
        if event.end <= event.start and event.end > config.event_staffing.latest_end:
            problems.append(
                f"event {event.id!r}: crosses midnight and ends at {event.end}, after "
                f"latest_end {config.event_staffing.latest_end}"
            )
    if problems:
        raise PlanningDataError("\n".join(problems))

    instances: list[ShiftInstance] = []

    for venue in config.venues:
        for template in venue.shift_templates:
            if template.area not in scope.areas:
                continue
            for on_date in week_dates:
                weekday = _WEEKDAYS_BY_INDEX[on_date.weekday()]
                if weekday not in template.weekdays:
                    continue
                starts_at, ends_at = _combine_with_overnight(on_date, template.start, template.end)
                instances.append(
                    ShiftInstance(
                        id=f"{venue.id}:{template.id}:{on_date.isoformat()}",
                        venue_id=venue.id,
                        on_date=on_date,
                        starts_at=starts_at,
                        ends_at=ends_at,
                        area=template.area,
                        role=template.role,
                        headcount=template.headcount,
                        requires_qualification=template.requires_qualification,
                        source=ShiftSource.template,
                        event_id=None,
                    )
                )

    for event in events:
        starts_at, ends_at = _combine_with_overnight(event.on_date, event.start, event.end)
        total_staff = math.ceil(event.guests / config.event_staffing.guests_per_staff)
        staff_by_area = _largest_remainder_split(total_staff, config.event_staffing.area_shares)

        for area in scope.areas:
            staff = staff_by_area.get(area, 0)
            if staff <= 0:
                continue
            instances.append(
                ShiftInstance(
                    id=f"{event.id}:{area.value}",
                    venue_id=event.venue_id,
                    on_date=event.on_date,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    area=area,
                    role=config.event_staffing.staff_roles[area],
                    headcount=staff,
                    requires_qualification=None,
                    source=ShiftSource.event,
                    event_id=event.id,
                )
            )

        if config.event_staffing.lead_area in scope.areas:
            instances.append(
                ShiftInstance(
                    id=f"{event.id}:lead",
                    venue_id=event.venue_id,
                    on_date=event.on_date,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    area=config.event_staffing.lead_area,
                    role=config.event_staffing.lead_role,
                    headcount=1,
                    requires_qualification=None,
                    source=ShiftSource.event,
                    event_id=event.id,
                )
            )

    return sorted(instances, key=lambda instance: (instance.starts_at, instance.id))
