"""Domain model: venues, shift templates, areas and the labour-law profile (spec §4).

Events, shift instances, assignments and rotas live in
shift_planner.domain.planning; employees, absences and contract types live
in shift_planner.domain.staff.
"""

from __future__ import annotations

from datetime import time
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

MINUTES_PER_DAY = 24 * 60


def _parse_hhmm(value: Any) -> Any:
    """Reject anything but a quoted "HH:MM" string (mode="before" validator).

    YAML 1.1 parses an unquoted 10:00 as the sexagesimal integer 600, so a
    plain int (or any other non-string) must fail loudly instead of silently
    becoming the wrong time.
    """
    if isinstance(value, time):
        return value
    if not isinstance(value, str):
        raise ValueError(f'time must be given as a quoted "HH:MM" string, got {value!r}')
    parts = value.split(":")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise ValueError(f'time must be given as a quoted "HH:MM" string, got {value!r}')
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f'time must be given as a quoted "HH:MM" string, got {value!r}')
    return time(hour=hour, minute=minute)


class Weekday(StrEnum):
    mon = "mon"
    tue = "tue"
    wed = "wed"
    thu = "thu"
    fri = "fri"
    sat = "sat"
    sun = "sun"

    @property
    def day_index(self) -> int:
        """0 = mon ... 6 = sun."""
        return _WEEKDAY_ORDER[self]


_WEEKDAY_ORDER = {day: i for i, day in enumerate(Weekday)}


class Area(StrEnum):
    kitchen = "kitchen"
    service = "service"
    dishwashing = "dishwashing"


class VenueType(StrEnum):
    fixed_hours = "fixed_hours"
    event_only = "event_only"
    mixed = "mixed"


class OpeningHours(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    open: time
    close: time

    @model_validator(mode="before")
    @classmethod
    def _parse_times(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in ("open", "close"):
                if key in data:
                    data[key] = _parse_hhmm(data[key])
        return data


class ShiftTemplate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    weekdays: list[Weekday]
    start: time
    end: time
    area: Area
    role: str
    headcount: int
    requires_qualification: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _parse_times(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in ("start", "end"):
                if key in data:
                    data[key] = _parse_hhmm(data[key])
        return data

    @model_validator(mode="after")
    def _check(self) -> ShiftTemplate:
        if not self.weekdays:
            raise ValueError(f"shift template {self.id!r}: weekdays must be non-empty")
        if len(set(self.weekdays)) != len(self.weekdays):
            raise ValueError(f"shift template {self.id!r}: weekdays must not contain duplicates")
        if self.end == self.start:
            raise ValueError(f"shift template {self.id!r}: end must not equal start")
        if self.headcount < 1:
            raise ValueError(f"shift template {self.id!r}: headcount must be >= 1")
        return self

    @property
    def duration_min(self) -> int:
        start_min = self.start.hour * 60 + self.start.minute
        end_min = self.end.hour * 60 + self.end.minute
        if end_min <= start_min:
            end_min += MINUTES_PER_DAY
        return end_min - start_min


class Venue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    type: VenueType
    opening_hours: dict[Weekday, OpeningHours]
    shift_templates: list[ShiftTemplate]


class AreaConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    area: Area
    roles: list[str]

    @model_validator(mode="after")
    def _check(self) -> AreaConfig:
        if not self.roles:
            raise ValueError(f"area {self.area!r}: roles must be non-empty")
        if len(set(self.roles)) != len(self.roles):
            raise ValueError(f"area {self.area!r}: roles must be unique")
        return self


class PlanningScope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    areas: list[Area]

    @model_validator(mode="after")
    def _check(self) -> PlanningScope:
        if not self.areas:
            raise ValueError(f"planning scope {self.id!r}: areas must be non-empty")
        return self


class EventAreaStaffing(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str
    guests_per_staff: int | None = None
    fixed_headcount: int | None = None

    @model_validator(mode="after")
    def _check(self) -> EventAreaStaffing:
        values_set = [v for v in (self.guests_per_staff, self.fixed_headcount) if v is not None]
        if len(values_set) != 1:
            raise ValueError(
                "event_staffing area entry: exactly one of guests_per_staff or "
                "fixed_headcount must be set"
            )
        if values_set[0] < 1:
            raise ValueError(
                "event_staffing area entry: guests_per_staff/fixed_headcount must be >= 1"
            )
        return self


class EventStaffing(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    areas: dict[Area, EventAreaStaffing]
    lead_area: Area
    lead_role: str
    lead_qualification: str
    lead_excluded_roles: list[str]
    latest_end: time

    @model_validator(mode="before")
    @classmethod
    def _parse_times(cls, data: Any) -> Any:
        if isinstance(data, dict) and "latest_end" in data:
            data["latest_end"] = _parse_hhmm(data["latest_end"])
        return data

    @model_validator(mode="after")
    def _check(self) -> EventStaffing:
        if not self.areas:
            raise ValueError("event_staffing.areas must be non-empty")
        if not self.lead_excluded_roles:
            raise ValueError("event_staffing.lead_excluded_roles must be non-empty")
        if len(set(self.lead_excluded_roles)) != len(self.lead_excluded_roles):
            raise ValueError("event_staffing.lead_excluded_roles must not contain duplicates")
        if self.lead_role in self.lead_excluded_roles:
            raise ValueError("event_staffing.lead_role must not be in lead_excluded_roles")
        return self


class BreakRule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    worked_more_than_min: int
    break_min: int

    @model_validator(mode="after")
    def _check(self) -> BreakRule:
        if self.worked_more_than_min <= 0:
            raise ValueError("break_rule.worked_more_than_min must be > 0")
        if self.break_min <= 0:
            raise ValueError("break_rule.break_min must be > 0")
        return self


class ShortenedRest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rest_min: int
    compensation_rest_min: int

    @model_validator(mode="after")
    def _check(self) -> ShortenedRest:
        if self.rest_min <= 0:
            raise ValueError("shortened_rest.rest_min must be > 0")
        if self.compensation_rest_min <= 0:
            raise ValueError("shortened_rest.compensation_rest_min must be > 0")
        return self


class LabourLawProfile(BaseModel):
    """Legal limits used by HR-7 to HR-9 (spec §4, §5.1).

    Values are (verify) per spec §13; the solver and the checker read the
    same values from this profile but implement the rules independently
    (FR-20, AGENTS.md rule 2).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    daily_max_min: int
    rest_min: int
    shortened_rest: ShortenedRest | None = None
    breaks: list[BreakRule]
    split_break_max_min: int
    split_span_max_min: int
    split_span_includes_break: bool
    mini_job_monthly_cap_eur: int

    @model_validator(mode="after")
    def _check(self) -> LabourLawProfile:
        for name in (
            "daily_max_min",
            "rest_min",
            "split_break_max_min",
            "split_span_max_min",
            "mini_job_monthly_cap_eur",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"labour_law.{name} must be > 0")
        thresholds = [b.worked_more_than_min for b in self.breaks]
        if thresholds != sorted(set(thresholds)):
            raise ValueError("labour_law.breaks thresholds must be strictly increasing")
        return self
