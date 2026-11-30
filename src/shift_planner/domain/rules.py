"""Manager rules: structured constraints from S-5, applied as HR-10 (spec §4, §5.1, D-35)."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, model_validator

from shift_planner.domain.models import Weekday


class ManagerRuleKind(StrEnum):
    no_split_shift = "no_split_shift"
    only_venues = "only_venues"
    not_on_weekdays = "not_on_weekdays"


class ManagerRule(BaseModel):
    """One stored constraint for one person (S-5, HR-10).

    no_split_shift = at most one shift starting on the same date;
    only_venues = shifts only in the listed venues;
    not_on_weekdays = no shift starting on the listed weekdays.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: ManagerRuleKind
    employee_id: str
    venue_ids: list[str] = []
    weekdays: list[Weekday] = []
    text: str
    created_on: date

    @model_validator(mode="after")
    def _check(self) -> ManagerRule:
        if not self.text.strip():
            raise ValueError("manager rule: text must not be empty")
        if len(set(self.venue_ids)) != len(self.venue_ids):
            raise ValueError("manager rule: venue_ids must not contain duplicates")
        if len(set(self.weekdays)) != len(self.weekdays):
            raise ValueError("manager rule: weekdays must not contain duplicates")
        if self.kind == ManagerRuleKind.only_venues:
            if not self.venue_ids:
                raise ValueError("manager rule only_venues: venue_ids must be non-empty")
        elif self.venue_ids:
            raise ValueError(f"manager rule {self.kind.value}: venue_ids must be empty")
        if self.kind == ManagerRuleKind.not_on_weekdays:
            if not self.weekdays:
                raise ValueError("manager rule not_on_weekdays: weekdays must be non-empty")
        elif self.weekdays:
            raise ValueError(f"manager rule {self.kind.value}: weekdays must be empty")
        return self


class StoredManagerRule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int
    rule: ManagerRule


__all__ = [
    "ManagerRule",
    "ManagerRuleKind",
    "StoredManagerRule",
]
