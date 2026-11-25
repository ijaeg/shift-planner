"""Domain model: employees, absences and wishes (spec §4, D-15)."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

from shift_planner.domain.models import Area, Weekday


class ContractType(StrEnum):
    full_time = "full_time"
    part_time = "part_time"
    mini_job = "mini_job"
    external = "external"


class AbsenceKind(StrEnum):
    holiday = "holiday"
    unavailable = "unavailable"


class WishKind(StrEnum):
    day_off = "day_off"


class Wish(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    on_date: date
    kind: WishKind


def _check_non_empty_unique(values: list[Any], field: str) -> None:
    if not values:
        raise ValueError(f"{field} must be non-empty")
    if len(set(values)) != len(values):
        raise ValueError(f"{field} must not contain duplicates")


class Employee(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    pseudonym: str
    area: Area
    qualifications: list[str]
    allowed_venues: list[str]
    contract_type: ContractType
    contract_hours_per_month: int | None
    hourly_wage_eur: float | None
    hour_balance_min: int
    available_weekdays: list[Weekday]
    wishes: list[Wish]

    @model_validator(mode="after")
    def _check(self) -> Employee:
        if self.contract_type == ContractType.external:
            raise ValueError(
                f"employee {self.id!r}: contract_type external is not allowed "
                "(agency staff are never stored as employees, D-15)"
            )

        if self.contract_type in (ContractType.full_time, ContractType.part_time):
            if self.contract_hours_per_month is None or self.contract_hours_per_month <= 0:
                raise ValueError(
                    f"employee {self.id!r}: contract_hours_per_month must be > 0 for "
                    f"{self.contract_type!r}"
                )
            if self.hourly_wage_eur is not None:
                raise ValueError(
                    f"employee {self.id!r}: hourly_wage_eur must be None for {self.contract_type!r}"
                )
        elif self.contract_type == ContractType.mini_job:
            if self.hourly_wage_eur is None or self.hourly_wage_eur <= 0:
                raise ValueError(f"employee {self.id!r}: hourly_wage_eur must be > 0 for mini_job")
            if self.contract_hours_per_month is not None:
                raise ValueError(
                    f"employee {self.id!r}: contract_hours_per_month must be None for mini_job"
                )
            if self.hour_balance_min != 0:
                raise ValueError(f"employee {self.id!r}: hour_balance_min must be 0 for mini_job")

        _check_non_empty_unique(self.qualifications, f"employee {self.id!r}: qualifications")
        _check_non_empty_unique(self.allowed_venues, f"employee {self.id!r}: allowed_venues")
        _check_non_empty_unique(
            self.available_weekdays, f"employee {self.id!r}: available_weekdays"
        )

        wish_dates = [wish.on_date for wish in self.wishes]
        if len(set(wish_dates)) != len(wish_dates):
            raise ValueError(f"employee {self.id!r}: wishes must not contain duplicate dates")
        return self


class Absence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    start_date: date
    end_date: date
    kind: AbsenceKind

    @model_validator(mode="after")
    def _check(self) -> Absence:
        if self.end_date < self.start_date:
            raise ValueError(
                f"absence for employee {self.employee_id!r}: end_date must not be before start_date"
            )
        return self
