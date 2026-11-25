"""Parametrised sample-data generator (FR-13, spec §9).

Regenerates every profile in data/profiles/ for the dev and test split, using
only random.Random(seed) so that regeneration is byte-identical (AGENTS.md
rule 5). Run with: uv run python -m shift_planner.data.generator
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import random
import string
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from shift_planner.config.loader import ConfigError, load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.consistency import check_staff_data
from shift_planner.domain.models import Area, VenueType, Weekday
from shift_planner.domain.staff import Absence, AbsenceKind, ContractType, Employee, Wish, WishKind

_FIRST_NAMES = [
    "Anna", "Max", "Mara", "Lukas", "Lea", "Jonas", "Mia", "Finn", "Nina", "Paul",
    "Clara", "Felix", "Sara", "Tom", "Lena", "Julia", "Leon", "Emma", "Noah", "Hanna",
]  # fmt: skip
_INITIALS = list(string.ascii_uppercase)

_MAX_PLACEMENT_ATTEMPTS = 2000


class Split(StrEnum):
    dev = "dev"
    test = "test"


class SeedPair(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dev: int
    test: int


class Horizon(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    start: date
    weeks: int

    @model_validator(mode="after")
    def _check(self) -> Horizon:
        if self.weeks <= 0:
            raise ValueError("horizon.weeks must be > 0")
        if self.start.weekday() != 0:
            raise ValueError(f"horizon.start {self.start} must be a Monday")
        return self

    @property
    def dates(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range(self.weeks * 7)]


class ContractHoursPerMonth(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    full_time: int
    part_time: int

    @model_validator(mode="after")
    def _check(self) -> ContractHoursPerMonth:
        if self.full_time <= 0 or self.part_time <= 0:
            raise ValueError("contract_hours_per_month values must be > 0")
        return self


def _check_range(bounds: tuple[int, int], field: str, low: int, high: int) -> None:
    lo, hi = bounds
    if not (low <= lo <= hi <= high):
        raise ValueError(f"{field} must satisfy {low} <= min <= max <= {high}, got {bounds}")


class AvailableWeekdaysRange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    full_time: tuple[int, int]
    part_time: tuple[int, int]
    mini_job: tuple[int, int]

    @model_validator(mode="after")
    def _check(self) -> AvailableWeekdaysRange:
        for field in ("full_time", "part_time", "mini_job"):
            _check_range(getattr(self, field), f"available_weekdays.{field}", 1, 7)
        return self


class AbsencesProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    holiday_blocks: int
    holiday_days: tuple[int, int]
    unavailable_blocks: int
    unavailable_days: tuple[int, int]

    @model_validator(mode="after")
    def _check(self) -> AbsencesProfile:
        if self.holiday_blocks < 0 or self.unavailable_blocks < 0:
            raise ValueError("absences block counts must be >= 0")
        _check_range(self.holiday_days, "absences.holiday_days", 1, 365)
        _check_range(self.unavailable_days, "absences.unavailable_days", 1, 365)
        return self


class AssumedEventsPerWeek(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    count: int
    guests: int
    hours: int

    @model_validator(mode="after")
    def _check(self) -> AssumedEventsPerWeek:
        if self.count < 0 or self.guests <= 0 or self.hours <= 0:
            raise ValueError("assumed_events_per_week values must be count>=0, guests>0, hours>0")
        return self


class StaffGroupEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    contract: ContractType
    count: int
    qualifications: list[str]

    @model_validator(mode="after")
    def _check(self) -> StaffGroupEntry:
        if self.contract == ContractType.external:
            raise ValueError("staff group contract must not be external")
        if self.count <= 0:
            raise ValueError("staff group count must be > 0")
        if not self.qualifications:
            raise ValueError("staff group qualifications must be non-empty")
        if len(set(self.qualifications)) != len(self.qualifications):
            raise ValueError("staff group qualifications must not contain duplicates")
        return self


class GeneratorProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    seeds: SeedPair
    horizon: Horizon
    contract_hours_per_month: ContractHoursPerMonth
    mini_job_hourly_wage_eur: float
    hour_balance_range_h: tuple[int, int]
    available_weekdays: AvailableWeekdaysRange
    single_venue_share: float
    absences: AbsencesProfile
    wishes_per_week: int
    assumed_events_per_week: AssumedEventsPerWeek
    staff_groups: dict[Area, list[StaffGroupEntry]]

    @model_validator(mode="after")
    def _check(self) -> GeneratorProfile:
        if self.mini_job_hourly_wage_eur <= 0:
            raise ValueError("mini_job_hourly_wage_eur must be > 0")
        if not (0.0 <= self.single_venue_share <= 1.0):
            raise ValueError("single_venue_share must be within 0..1")
        if self.wishes_per_week < 0:
            raise ValueError("wishes_per_week must be >= 0")
        lo, hi = self.hour_balance_range_h
        if lo > hi:
            raise ValueError("hour_balance_range_h must satisfy min <= max")
        for area in Area:
            if area not in self.staff_groups or not self.staff_groups[area]:
                raise ValueError(f"staff_groups[{area!r}] must be non-empty")
        return self

    def contract_hours_for(self, contract_type: ContractType) -> int:
        return int(getattr(self.contract_hours_per_month, contract_type.value))

    def weekday_range_for(self, contract_type: ContractType) -> tuple[int, int]:
        return getattr(self.available_weekdays, contract_type.value)  # type: ignore[no-any-return]


@dataclass
class _EmployeeDraft:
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


def _allowed_venues(
    area: Area, config: PlanningConfig, rng: random.Random, single_venue_share: float
) -> list[str]:
    with_templates = [
        venue.id
        for venue in config.venues
        if any(template.area == area for template in venue.shift_templates)
    ]
    event_bonus = [
        venue.id
        for venue in config.venues
        if venue.type != VenueType.fixed_hours
        and (area in config.event_staffing.areas or config.event_staffing.lead_area == area)
    ]
    if rng.random() < single_venue_share and len(with_templates) > 1:
        return [rng.choice(with_templates)]

    ordered: list[str] = []
    for venue_id in with_templates + event_bonus:
        if venue_id not in ordered:
            ordered.append(venue_id)
    return ordered


def _generate_drafts(
    profile: GeneratorProfile, config: PlanningConfig, rng: random.Random
) -> list[_EmployeeDraft]:
    name_pool = list(itertools.product(_FIRST_NAMES, _INITIALS))
    rng.shuffle(name_pool)
    name_iter = iter(name_pool)

    drafts: list[_EmployeeDraft] = []
    counters: dict[Area, int] = {}

    for area in Area:
        for group in profile.staff_groups.get(area, []):
            for _ in range(group.count):
                counters[area] = counters.get(area, 0) + 1
                employee_id = f"{area.value}-{counters[area]:02d}"
                first_name, initial = next(name_iter)
                pseudonym = f"{first_name} {initial}."

                allowed_venues = _allowed_venues(area, config, rng, profile.single_venue_share)

                weekday_lo, weekday_hi = profile.weekday_range_for(group.contract)
                weekday_count = rng.randint(weekday_lo, weekday_hi)
                available_weekdays = sorted(
                    rng.sample(list(Weekday), weekday_count), key=lambda w: w.day_index
                )

                if group.contract == ContractType.mini_job:
                    contract_hours_per_month = None
                    hourly_wage_eur = profile.mini_job_hourly_wage_eur
                    hour_balance_min = 0
                else:
                    contract_hours_per_month = profile.contract_hours_for(group.contract)
                    hourly_wage_eur = None
                    balance_lo, balance_hi = profile.hour_balance_range_h
                    hour_balance_min = rng.randint(balance_lo, balance_hi) * 60

                drafts.append(
                    _EmployeeDraft(
                        id=employee_id,
                        pseudonym=pseudonym,
                        area=area,
                        qualifications=list(group.qualifications),
                        allowed_venues=allowed_venues,
                        contract_type=group.contract,
                        contract_hours_per_month=contract_hours_per_month,
                        hourly_wage_eur=hourly_wage_eur,
                        hour_balance_min=hour_balance_min,
                        available_weekdays=available_weekdays,
                    )
                )
    return drafts


def _overlaps(start: date, end: date, existing: list[Absence]) -> bool:
    return any(start <= absence.end_date and end >= absence.start_date for absence in existing)


def _generate_absences(
    rng: random.Random,
    drafts: list[_EmployeeDraft],
    profile: GeneratorProfile,
    horizon_dates: list[date],
) -> list[Absence]:
    absences: list[Absence] = []
    by_employee: dict[str, list[Absence]] = {draft.id: [] for draft in drafts}

    def _place(kind: AbsenceKind, day_range: tuple[int, int], blocks: int) -> None:
        placed = 0
        attempts = 0
        while placed < blocks and attempts < _MAX_PLACEMENT_ATTEMPTS:
            attempts += 1
            draft = rng.choice(drafts)
            length = rng.randint(day_range[0], day_range[1])
            max_start_index = len(horizon_dates) - length
            if max_start_index < 0:
                continue
            start_index = rng.randint(0, max_start_index)
            start = horizon_dates[start_index]
            end = horizon_dates[start_index + length - 1]
            if _overlaps(start, end, by_employee[draft.id]):
                continue
            absence = Absence(employee_id=draft.id, start_date=start, end_date=end, kind=kind)
            by_employee[draft.id].append(absence)
            absences.append(absence)
            placed += 1
        if placed < blocks:
            raise RuntimeError(f"could not place all {placed}/{blocks} {kind} blocks")

    _place(AbsenceKind.holiday, profile.absences.holiday_days, profile.absences.holiday_blocks)
    _place(
        AbsenceKind.unavailable,
        profile.absences.unavailable_days,
        profile.absences.unavailable_blocks,
    )
    return absences


def _generate_wishes(
    rng: random.Random,
    drafts: list[_EmployeeDraft],
    profile: GeneratorProfile,
    horizon_dates: list[date],
    absences: list[Absence],
) -> dict[str, list[Wish]]:
    absence_dates: dict[str, set[date]] = {draft.id: set() for draft in drafts}
    for absence in absences:
        day = absence.start_date
        while day <= absence.end_date:
            absence_dates[absence.employee_id].add(day)
            day += timedelta(days=1)

    wish_dates: dict[str, set[date]] = {draft.id: set() for draft in drafts}
    total_wishes = profile.wishes_per_week * profile.horizon.weeks
    placed = 0
    attempts = 0
    while placed < total_wishes and attempts < _MAX_PLACEMENT_ATTEMPTS:
        attempts += 1
        draft = rng.choice(drafts)
        day = rng.choice(horizon_dates)
        if day in absence_dates[draft.id] or day in wish_dates[draft.id]:
            continue
        wish_dates[draft.id].add(day)
        placed += 1
    if placed < total_wishes:
        raise RuntimeError(f"could not place all {placed}/{total_wishes} wishes")

    return {
        draft.id: [Wish(on_date=day, kind=WishKind.day_off) for day in sorted(wish_dates[draft.id])]
        for draft in drafts
    }


def generate(
    profile: GeneratorProfile, config: PlanningConfig, split: Split
) -> tuple[list[Employee], list[Absence]]:
    seed = profile.seeds.dev if split == Split.dev else profile.seeds.test
    rng = random.Random(seed)

    drafts = _generate_drafts(profile, config, rng)
    horizon_dates = profile.horizon.dates
    absences = _generate_absences(rng, drafts, profile, horizon_dates)
    wishes_by_employee = _generate_wishes(rng, drafts, profile, horizon_dates, absences)

    employees = sorted(
        (
            Employee(
                id=draft.id,
                pseudonym=draft.pseudonym,
                area=draft.area,
                qualifications=draft.qualifications,
                allowed_venues=draft.allowed_venues,
                contract_type=draft.contract_type,
                contract_hours_per_month=draft.contract_hours_per_month,
                hourly_wage_eur=draft.hourly_wage_eur,
                hour_balance_min=draft.hour_balance_min,
                available_weekdays=draft.available_weekdays,
                wishes=wishes_by_employee[draft.id],
            )
            for draft in drafts
        ),
        key=lambda employee: employee.id,
    )
    absences = sorted(absences, key=lambda absence: (absence.start_date, absence.employee_id))

    check_staff_data(config, employees, absences)
    return employees, absences


class ScopeBalance(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope_id: str
    demand_h: float
    permanent_h: float
    ratio: float
    mini_job_capacity_h: float


def balance_report(profile: GeneratorProfile, config: PlanningConfig) -> list[ScopeBalance]:
    rows: list[ScopeBalance] = []
    for scope in config.planning_scopes:
        demand_h = sum(
            template.headcount * (template.duration_min / 60) * len(template.weekdays)
            for venue in config.venues
            for template in venue.shift_templates
            if template.area in scope.areas
        )

        scope_event_staff = 0.0
        for area in scope.areas:
            entry = config.event_staffing.areas.get(area)
            if entry is None:
                continue
            if entry.guests_per_staff is not None:
                scope_event_staff += math.ceil(
                    profile.assumed_events_per_week.guests / entry.guests_per_staff
                )
            else:
                assert entry.fixed_headcount is not None
                scope_event_staff += entry.fixed_headcount
        if config.event_staffing.lead_area in scope.areas:
            scope_event_staff += 1
        demand_h += (
            scope_event_staff
            * profile.assumed_events_per_week.hours
            * profile.assumed_events_per_week.count
        )

        permanent_h = 0.0
        mini_job_count = 0
        for area in scope.areas:
            for group in profile.staff_groups.get(area, []):
                if group.contract == ContractType.mini_job:
                    mini_job_count += group.count
                else:
                    monthly_hours = profile.contract_hours_for(group.contract)
                    permanent_h += group.count * monthly_hours * 12 / 52

        ratio = permanent_h / demand_h if demand_h else 0.0
        mini_job_capacity_h = (
            mini_job_count
            * (config.labour_law.mini_job_monthly_cap_eur / profile.mini_job_hourly_wage_eur)
            * 12
            / 52
        )

        rows.append(
            ScopeBalance(
                scope_id=scope.id,
                demand_h=demand_h,
                permanent_h=permanent_h,
                ratio=ratio,
                mini_job_capacity_h=mini_job_capacity_h,
            )
        )
    return rows


def _write_json(path: Path, items: list[Employee] | list[Absence]) -> None:
    payload = [item.model_dump(mode="json") for item in items]
    path.write_text(json.dumps(payload, indent=2) + "\n")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate sample employee/absence data for every profile."
    )
    parser.add_argument("--profiles-dir", type=Path, default=Path("data/profiles"))
    parser.add_argument("--config-dir", type=Path, default=Path("config"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/generated"))
    args = parser.parse_args(argv)

    profile_paths = sorted(args.profiles_dir.glob("*.yaml"))
    if not profile_paths:
        print(f"no profiles found in {args.profiles_dir}", file=sys.stderr)
        return 1

    for profile_path in profile_paths:
        stem = profile_path.stem
        profile = GeneratorProfile.model_validate(yaml.safe_load(profile_path.read_text()))

        config_path = args.config_dir / f"{stem}.yaml"
        try:
            config = load_config(config_path)
        except ConfigError as exc:
            print(exc, file=sys.stderr)
            return 1

        for split in Split:
            employees, absences = generate(profile, config, split)
            out_dir = args.out_dir / stem / split.value
            out_dir.mkdir(parents=True, exist_ok=True)
            _write_json(out_dir / "employees.json", employees)
            _write_json(out_dir / "absences.json", absences)

        print(f"{stem}:")
        for row in balance_report(profile, config):
            print(
                f"  {row.scope_id}: demand={row.demand_h:.1f}h permanent={row.permanent_h:.1f}h "
                f"ratio={row.ratio:.2f} mini_job_capacity={row.mini_job_capacity_h:.1f}h"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
