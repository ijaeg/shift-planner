"""Planning models: events, shift instances, assignments and rotas (spec §4, FR-21)."""

from __future__ import annotations

from datetime import date, datetime, time
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

from shift_planner.domain.models import Area, _parse_hhmm


class Event(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    venue_id: str
    on_date: date
    start: time
    end: time
    guests: int
    kind: str

    @model_validator(mode="before")
    @classmethod
    def _parse_times(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in ("start", "end"):
                if key in data:
                    data[key] = _parse_hhmm(data[key])
        return data

    @model_validator(mode="after")
    def _check(self) -> Event:
        if self.guests < 1:
            raise ValueError(f"event {self.id!r}: guests must be >= 1")
        if self.end == self.start:
            raise ValueError(f"event {self.id!r}: end must not equal start")
        return self


class ShiftSource(StrEnum):
    template = "template"
    event = "event"


class ShiftInstance(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    venue_id: str
    on_date: date
    starts_at: datetime
    ends_at: datetime
    area: Area
    role: str
    headcount: int
    requires_qualification: str | None = None
    source: ShiftSource
    event_id: str | None = None

    @model_validator(mode="after")
    def _check(self) -> ShiftInstance:
        if self.ends_at <= self.starts_at:
            raise ValueError(f"shift {self.id!r}: ends_at must be after starts_at")
        if self.headcount < 1:
            raise ValueError(f"shift {self.id!r}: headcount must be >= 1")
        if (self.event_id is not None) != (self.source == ShiftSource.event):
            raise ValueError(
                f"shift {self.id!r}: event_id must be set if and only if source is event"
            )
        return self


class Assignment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shift_id: str
    employee_id: str | None = None


class RotaStatus(StrEnum):
    proposed = "proposed"
    published = "published"


class Rota(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope_id: str
    week_start: date
    assignments: list[Assignment]
    status: RotaStatus
    version: int

    @model_validator(mode="after")
    def _check(self) -> Rota:
        if self.week_start.weekday() != 0:
            raise ValueError(f"rota week_start {self.week_start} must be a Monday")
        if self.version < 1:
            raise ValueError("rota version must be >= 1")
        return self
