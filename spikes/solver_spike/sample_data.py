"""Hard-coded fictional sample setup for the CP-SAT solver spike (WP-02).

Per the work package instructions this data is hard-coded directly in the
spike rather than produced by the generator script (AGENTS.md rule 5 is
written for the shipped product's sample data; the spike is throwaway and
never touches src/ or tests/). All names are fictional pseudonyms. "venue"
identifiers below ("restaurant", "bistro", "event_venue") are generic venue
*types* as already used in PRODUCT_SPEC.md section 4, not proper names.

Open assumptions this file resolves for the spike only (see RESULTS.md):
- A-1: event staff split kitchen/service fixed at 2/3 (2 kitchen, 3 service).
- Q-7: only the service lead is qualified as event lead.
- HR-9 stand-in cap: mini-job weekly hours instead of the real monthly
  earnings cap, value not verified against the current minimum wage.
- Hour balance carry-over (SG-1) is out of scope; each week starts at zero
  and only the weekly target matters.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MINUTES_PER_DAY = 1440
MONDAY, TUESDAY, WEDNESDAY, THURSDAY, FRIDAY, SATURDAY, SUNDAY = range(7)
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

RESTAURANT = "restaurant"
BISTRO = "bistro"
EVENT_VENUE = "event_venue"

KITCHEN, SERVICE, DISHWASHING = "kitchen", "service", "dishwashing"

HEAD_CHEF, COOK = "head_chef", "cook"
SERVICE_LEAD, SERVICE_STAFF, DISHWASHER = "service_lead", "service", "dishwasher"


def at(day: int, hour: int, minute: int = 0) -> int:
    """Absolute minute-of-week for a given weekday/hour/minute."""
    return day * MINUTES_PER_DAY + hour * 60 + minute


@dataclass(frozen=True)
class ShiftInstance:
    id: str
    venue: str
    day: int  # attribution day = the day the shift STARTS (change 3)
    start_min: int
    end_min: int  # may exceed (day+1)*1440 for shifts crossing midnight
    area: str
    role: str
    headcount: int
    requires_bar_strong: bool = False
    external_allowed: bool = True

    @property
    def duration_min(self) -> int:
        return self.end_min - self.start_min

    @property
    def is_weekend_or_evening(self) -> bool:
        is_weekend = self.day in (SATURDAY, SUNDAY)
        start_hour_of_day = (self.start_min % MINUTES_PER_DAY) // 60
        is_evening = start_hour_of_day >= 17
        return is_weekend or is_evening


@dataclass(frozen=True)
class Employee:
    id: str
    area: str
    qualifications: frozenset[str]
    allowed_venues: frozenset[str]
    contract_type: str  # full_time | part_time | mini_job
    bar_strong: bool = False
    unavailable_days: frozenset[int] = field(default_factory=frozenset)
    weekly_target_min: int = 0  # SG-1 target; 0 for mini_job (not tracked)
    mini_job_weekly_cap_min: int | None = None  # HR-9


# --- Labour-law profile (config parameters, values marked (verify) in spec) ---

DAILY_MAX_MIN = 10 * 60  # HR-8, ArbZG daily cap (verify)
REST_MIN_DEFAULT = 11 * 60  # HR-8, ArbZG rest period (verify)
REST_MIN_SHORTENED = 10 * 60  # R3: hospitality shortened-rest variant (verify)
SPLIT_BREAK_MAX_MIN = 3 * 60  # HR-7 (verify collective agreement)
SPLIT_SPAN_MAX_MIN = 9 * 60  # HR-7 / A-4 (verify collective agreement)
MINI_JOB_WEEKLY_CAP_MIN = 11 * 60  # HR-9 stand-in for monthly earnings cap (verify)

FULL_TIME_WEEKLY_TARGET_MIN = 37 * 60  # ~160 h/month / 4.33 weeks (assumption)
PART_TIME_WEEKLY_TARGET_MIN = 18 * 60  # ~80 h/month / 4.33 weeks (assumption)


def build_employees() -> list[Employee]:
    employees: list[Employee] = []

    employees.append(
        Employee(
            id="HC1",
            area=KITCHEN,
            qualifications=frozenset({HEAD_CHEF, COOK}),
            allowed_venues=frozenset({RESTAURANT, BISTRO, EVENT_VENUE}),
            contract_type="full_time",
            weekly_target_min=FULL_TIME_WEEKLY_TARGET_MIN,
        )
    )
    for i in range(1, 9):
        unavailable = frozenset({WEDNESDAY, THURSDAY}) if i == 3 else frozenset()
        employees.append(
            Employee(
                id=f"COOK{i}",
                area=KITCHEN,
                qualifications=frozenset({COOK}),
                allowed_venues=frozenset({RESTAURANT, BISTRO, EVENT_VENUE}),
                contract_type="full_time",
                unavailable_days=unavailable,
                weekly_target_min=FULL_TIME_WEEKLY_TARGET_MIN,
            )
        )

    employees.append(
        Employee(
            id="SVCLEAD1",
            area=SERVICE,
            qualifications=frozenset({SERVICE_LEAD}),
            allowed_venues=frozenset({RESTAURANT, BISTRO, EVENT_VENUE}),
            contract_type="full_time",
            weekly_target_min=FULL_TIME_WEEKLY_TARGET_MIN,
        )
    )

    bar_strong_ft = {"SVC_FT1", "SVC_FT2"}
    for i in range(1, 7):
        emp_id = f"SVC_FT{i}"
        allowed = (
            frozenset({RESTAURANT}) if i == 3 else frozenset({RESTAURANT, BISTRO, EVENT_VENUE})
        )
        employees.append(
            Employee(
                id=emp_id,
                area=SERVICE,
                qualifications=frozenset({SERVICE_STAFF}),
                allowed_venues=allowed,
                contract_type="full_time",
                bar_strong=emp_id in bar_strong_ft,
                weekly_target_min=FULL_TIME_WEEKLY_TARGET_MIN,
            )
        )

    bar_strong_pt = {"SVC_PT1"}
    for i in range(1, 4):
        emp_id = f"SVC_PT{i}"
        unavailable = frozenset({MONDAY, TUESDAY}) if i == 2 else frozenset()
        employees.append(
            Employee(
                id=emp_id,
                area=SERVICE,
                qualifications=frozenset({SERVICE_STAFF}),
                allowed_venues=frozenset({RESTAURANT, BISTRO, EVENT_VENUE}),
                contract_type="part_time",
                bar_strong=emp_id in bar_strong_pt,
                unavailable_days=unavailable,
                weekly_target_min=PART_TIME_WEEKLY_TARGET_MIN,
            )
        )

    for i in range(1, 6):
        employees.append(
            Employee(
                id=f"SVC_MJ{i}",
                area=SERVICE,
                qualifications=frozenset({SERVICE_STAFF}),
                allowed_venues=frozenset({RESTAURANT, BISTRO, EVENT_VENUE}),
                contract_type="mini_job",
                mini_job_weekly_cap_min=MINI_JOB_WEEKLY_CAP_MIN,
            )
        )

    for i in range(1, 4):
        unavailable = frozenset({SUNDAY}) if i == 2 else frozenset()
        employees.append(
            Employee(
                id=f"DW{i}",
                area=DISHWASHING,
                qualifications=frozenset({DISHWASHER}),
                allowed_venues=frozenset({RESTAURANT}),
                contract_type="full_time",
                unavailable_days=unavailable,
                weekly_target_min=FULL_TIME_WEEKLY_TARGET_MIN,
            )
        )

    return employees


def _restaurant_lunch_instances() -> list[ShiftInstance]:
    instances = []
    for day in range(MONDAY, SATURDAY):  # Mon-Fri
        for idx, start_hour, start_min in [(1, 10, 0), (2, 11, 30), (3, 12, 0)]:
            instances.append(
                ShiftInstance(
                    id=f"lunch_svc_{DAY_NAMES[day]}_{idx}",
                    venue=RESTAURANT,
                    day=day,
                    start_min=at(day, start_hour, start_min),
                    end_min=at(day, start_hour, start_min) + 5 * 60,
                    area=SERVICE,
                    role=SERVICE_STAFF,
                    headcount=1,
                )
            )
        for idx, start_hour in [(1, 10), (2, 11)]:
            instances.append(
                ShiftInstance(
                    id=f"lunch_kit_{DAY_NAMES[day]}_{idx}",
                    venue=RESTAURANT,
                    day=day,
                    start_min=at(day, start_hour, 0),
                    end_min=at(day, start_hour, 0) + 5 * 60,
                    area=KITCHEN,
                    role=COOK,
                    headcount=1,
                )
            )
    return instances


_DINNER_DEMAND = {
    MONDAY: (3, 3),
    TUESDAY: (3, 3),
    WEDNESDAY: (3, 3),
    THURSDAY: (4, 4),
    FRIDAY: (6, 5),
    SATURDAY: (6, 5),
    SUNDAY: (4, 4),
}


def _restaurant_dinner_instances() -> list[ShiftInstance]:
    instances = []
    for day, (service_n, kitchen_n) in _DINNER_DEMAND.items():
        start = at(day, 18, 0)
        end = start + 6 * 60
        if day in (THURSDAY, FRIDAY, SATURDAY, SUNDAY):
            instances.append(
                ShiftInstance(
                    id=f"dinner_bar_{DAY_NAMES[day]}",
                    venue=RESTAURANT,
                    day=day,
                    start_min=start,
                    end_min=end,
                    area=SERVICE,
                    role=SERVICE_STAFF,
                    headcount=1,
                    requires_bar_strong=True,
                )
            )
            rest_of_service = service_n - 1
        else:
            rest_of_service = service_n
        if rest_of_service > 0:
            instances.append(
                ShiftInstance(
                    id=f"dinner_svc_{DAY_NAMES[day]}",
                    venue=RESTAURANT,
                    day=day,
                    start_min=start,
                    end_min=end,
                    area=SERVICE,
                    role=SERVICE_STAFF,
                    headcount=rest_of_service,
                )
            )
        instances.append(
            ShiftInstance(
                id=f"dinner_kit_{DAY_NAMES[day]}",
                venue=RESTAURANT,
                day=day,
                start_min=start,
                end_min=end,
                area=KITCHEN,
                role=COOK,
                headcount=kitchen_n,
            )
        )
    return instances


def _dishwasher_instances() -> list[ShiftInstance]:
    return [
        ShiftInstance(
            id=f"dish_{DAY_NAMES[day]}",
            venue=RESTAURANT,
            day=day,
            start_min=at(day, 14, 0),
            end_min=at(day, 23, 0),
            area=DISHWASHING,
            role=DISHWASHER,
            headcount=1,
        )
        for day in range(7)
    ]


def _bistro_instances() -> list[ShiftInstance]:
    instances = []
    for day in range(MONDAY, SATURDAY):
        start = at(day, 10, 30)
        end = at(day, 16, 0)
        instances.append(
            ShiftInstance(
                id=f"bistro_svc_{DAY_NAMES[day]}",
                venue=BISTRO,
                day=day,
                start_min=start,
                end_min=end,
                area=SERVICE,
                role=SERVICE_STAFF,
                headcount=1,
            )
        )
        instances.append(
            ShiftInstance(
                id=f"bistro_kit_{DAY_NAMES[day]}",
                venue=BISTRO,
                day=day,
                start_min=start,
                end_min=end,
                area=KITCHEN,
                role=COOK,
                headcount=1,
            )
        )
    return instances


def _event_instances(*, external_allowed_for_lead: bool = True) -> list[ShiftInstance]:
    start = at(SATURDAY, 18, 0)
    end = start + 8 * 60  # 18:00 Sat -> 02:00 Sun (A-2)
    return [
        ShiftInstance(
            id="event_lead",
            venue=EVENT_VENUE,
            day=SATURDAY,
            start_min=start,
            end_min=end,
            area=SERVICE,
            role=SERVICE_LEAD,
            headcount=1,
            external_allowed=external_allowed_for_lead,
        ),
        ShiftInstance(
            id="event_service",
            venue=EVENT_VENUE,
            day=SATURDAY,
            start_min=start,
            end_min=end,
            area=SERVICE,
            role=SERVICE_STAFF,
            headcount=3,  # A-1: fixed 2/3 kitchen/service split of 5 event staff
        ),
        ShiftInstance(
            id="event_kitchen",
            venue=EVENT_VENUE,
            day=SATURDAY,
            start_min=start,
            end_min=end,
            area=KITCHEN,
            role=COOK,
            headcount=2,
        ),
    ]


def _r4_fixed_sunday_shift() -> ShiftInstance:
    """A manager-fixed commitment, not a demand-driven slot: no external fallback."""
    start = at(SUNDAY, 8, 0)
    return ShiftInstance(
        id="fixed_sunday_opening",
        venue=RESTAURANT,
        day=SUNDAY,
        start_min=start,
        end_min=start + 8 * 60,
        area=SERVICE,
        role=SERVICE_LEAD,
        headcount=1,
        external_allowed=False,
    )


def build_instances(*, include_event: bool, r4_fixtures: bool = False) -> list[ShiftInstance]:
    instances = (
        _restaurant_lunch_instances()
        + _restaurant_dinner_instances()
        + _dishwasher_instances()
        + _bistro_instances()
    )
    if include_event:
        instances += _event_instances(external_allowed_for_lead=not r4_fixtures)
    if r4_fixtures:
        instances.append(_r4_fixed_sunday_shift())
    return instances
