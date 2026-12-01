"""Swap checks with the independent checker (S-6, AC-6.2, AC-6.4, FR-8, D-42)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.models import Weekday
from shift_planner.domain.planning import Assignment, Rota, RotaStatus
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Absence, ContractType, Employee
from shift_planner.explanation import ShiftLine
from shift_planner.solver.replan import ShiftChange
from shift_planner.swap import PartnerGroup, SwapCheck, check_swap, find_swap_partners

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday
SCOPE = "all"
MON = "v1:mon:2026-12-07"
FRI = "v1:fri:2026-12-11"
FRI_LATE = "v1:fri_late:2026-12-11"
SAT = "v1:sat:2026-12-12"
SAT_EARLY = "v1:sat_early:2026-12-12"
TARGET_20H = 277  # SG-1: 20 h per month x 60 x 12 / 52 = 276.9 min per week, rounded


def _template(shift_id: str, weekday: str, start: str, end: str) -> dict[str, object]:
    return {
        "id": shift_id,
        "weekdays": [weekday],
        "start": start,
        "end": end,
        "area": "service",
        "role": "station",
        "headcount": 1,
    }


def _config() -> PlanningConfig:
    all_day = {"open": "06:00", "close": "23:59"}
    return PlanningConfig.model_validate(
        {
            "areas": [
                {"area": "kitchen", "roles": ["cook"]},
                {"area": "service", "roles": ["service_lead", "station", "bar", "runner"]},
                {"area": "dishwashing", "roles": ["dishwasher"]},
            ],
            "extra_qualifications": ["bar_strong", "event_lead"],
            "venues": [
                {
                    "id": "v1",
                    "name": "Fixture Venue",
                    "type": "fixed_hours",
                    "opening_hours": {"mon": all_day, "fri": all_day, "sat": all_day},
                    "shift_templates": [
                        _template("mon", "mon", "10:00", "15:00"),
                        _template("fri", "fri", "10:00", "15:00"),
                        _template("fri_late", "fri", "17:00", "23:00"),
                        _template("sat", "sat", "10:00", "15:00"),
                        _template("sat_early", "sat", "07:00", "12:00"),
                    ],
                }
            ],
            "planning_scopes": [
                {"id": "all", "name": "All", "areas": ["kitchen", "service", "dishwashing"]}
            ],
            "event_staffing": {
                "areas": {
                    "kitchen": {"role": "cook", "fixed_headcount": 1},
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
                "breaks": [
                    {"worked_more_than_min": 360, "break_min": 30},
                    {"worked_more_than_min": 540, "break_min": 45},
                ],
                "split_break_max_min": 180,
                "split_span_max_min": 540,
                "split_span_includes_break": False,
                "mini_job_monthly_cap_eur": 603,
            },
        }
    )


def _employee(employee_id: str, pseudonym: str, **overrides: Any) -> Employee:
    data: dict[str, Any] = {
        "id": employee_id,
        "pseudonym": pseudonym,
        "area": "service",
        "qualifications": ["station"],
        "allowed_venues": ["v1"],
        "contract_type": "full_time",
        "contract_hours_per_month": 20,
        "hourly_wage_eur": None,
        "hour_balance_min": 0,
        "available_weekdays": ["mon", "fri", "sat"],
        "wishes": [],
    }
    data.update(overrides)
    return Employee.model_validate(data)


A = _employee("a", "Anna A.")
B = _employee("b", "Ben B.")


def _published(config: PlanningConfig, filled: dict[str, str]) -> Rota:
    """Every slot external except the employee given per shift."""
    assignments = [
        Assignment(shift_id=shift.id, employee_id=filled.get(shift.id))
        for shift in build_shift_instances(config, SCOPE, WEEK_START, [])
    ]
    return Rota(
        scope_id=SCOPE,
        week_start=WEEK_START,
        assignments=assignments,
        status=RotaStatus.published,
        version=1,
    )


def _check(
    published: Rota,
    shifts_a: list[str],
    shifts_b: list[str],
    *,
    employees: list[Employee] | None = None,
    **kwargs: Any,
) -> SwapCheck:
    kwargs.setdefault("absences", [])
    return check_swap(
        _config(),
        published,
        employee_a="a",
        shifts_a=shifts_a,
        employee_b="b",
        shifts_b=shifts_b,
        employees=employees or [A, B],
        events=[],
        **kwargs,
    )


def _line(shift_id: str, day: str, time_range: str) -> ShiftLine:
    return ShiftLine(
        shift_id=shift_id, day=day, venue="Fixture Venue", time_range=time_range, role="station"
    )


# --- check_swap --------------------------------------------------------------------


def test_allowed_swap_returns_the_swapped_rota_as_next_version() -> None:
    published = _published(_config(), {FRI: "a", SAT: "b"})

    result = _check(published, [FRI], [SAT])

    assert result.allowed
    assert result.new_violations == []
    assert result.existing_violations == []
    assert result.boundary_employee_ids == []
    assert result.given_by_a == [_line(FRI, "Fri 11.12.", "10:00–15:00")]
    assert result.given_by_b == [_line(SAT, "Sat 12.12.", "10:00–15:00")]
    assert result.changes == [
        ShiftChange(shift_id=FRI, removed=["a"], added=["b"]),
        ShiftChange(shift_id=SAT, removed=["b"], added=["a"]),
    ]
    assert result.rota is not None
    assert result.rota.status == RotaStatus.proposed
    assert result.rota.version == 2
    by_shift = {a.shift_id: a.employee_id for a in result.rota.assignments}
    assert by_shift[FRI] == "b"
    assert by_shift[SAT] == "a"
    assert [a.shift_id for a in result.rota.assignments] == [
        a.shift_id for a in published.assignments
    ]


def test_hour_effects_of_a_takeover_against_the_weekly_target() -> None:
    published = _published(_config(), {MON: "a", FRI: "a", SAT: "b"})

    result = _check(published, [FRI], [])

    assert result.allowed
    effect_a, effect_b = result.hour_effects
    assert (effect_a.employee_id, effect_b.employee_id) == ("a", "b")
    assert effect_a.contract_type == ContractType.full_time
    assert (effect_a.planned_before_min, effect_a.planned_after_min) == (600, 300)
    assert effect_a.target_min == TARGET_20H
    assert (effect_a.difference_before_min, effect_a.difference_after_min) == (323, 23)
    assert (effect_b.planned_before_min, effect_b.planned_after_min) == (300, 600)
    assert (effect_b.difference_before_min, effect_b.difference_after_min) == (23, 323)
    assert effect_a.earnings_before_eur is None
    assert effect_a.weekly_cap_eur is None


def test_hour_effect_of_a_mini_jobber_shows_earnings_against_the_weekly_cap() -> None:
    mini = _employee(
        "b",
        "Mia M.",
        contract_type="mini_job",
        contract_hours_per_month=None,
        hourly_wage_eur=13.0,
    )
    published = _published(_config(), {FRI: "a", SAT: "b"})

    result = _check(published, [FRI], [], employees=[A, mini])

    effect_b = result.hour_effects[1]
    assert effect_b.contract_type == ContractType.mini_job
    assert effect_b.target_min is None
    assert effect_b.difference_before_min is None
    assert (effect_b.earnings_before_eur, effect_b.earnings_after_eur) == (65.0, 130.0)
    assert effect_b.weekly_cap_eur == 139.15


def test_swap_against_availability_is_refused_with_the_checker_reason() -> None:
    b_no_friday = _employee("b", "Ben B.", available_weekdays=["mon", "sat"])
    published = _published(_config(), {FRI: "a", SAT: "b"})

    result = _check(published, [FRI], [SAT], employees=[A, b_no_friday])

    assert not result.allowed
    assert result.rota is None
    assert [(v.rule_id, v.employee_id) for v in result.new_violations] == [("HR-3", "b")]
    assert result.new_violations[0].shift == _line(FRI, "Fri 11.12.", "10:00–15:00")
    assert result.changes == [
        ShiftChange(shift_id=FRI, removed=["a"], added=["b"]),
        ShiftChange(shift_id=SAT, removed=["b"], added=["a"]),
    ]


def test_swap_that_shortens_the_rest_names_actual_and_required_values() -> None:
    published = _published(_config(), {MON: "a", SAT_EARLY: "a", FRI_LATE: "b"})

    result = _check(published, [MON], [FRI_LATE])

    assert not result.allowed
    assert [(v.rule_id, v.message) for v in result.new_violations] == [
        ("HR-8", "employee 'a' daily working time 11 h 00 min, maximum 10 h 00 min"),
        ("HR-8", "employee 'a' rest 8 h 00 min, requires at least 11 h 00 min"),
    ]
    assert result.new_violations[1].shift == _line(SAT_EARLY, "Sat 12.12.", "07:00–12:00")


def test_swap_against_a_stored_manager_rule_is_refused_with_hr10() -> None:
    rule = ManagerRule(
        kind=ManagerRuleKind.not_on_weekdays,
        employee_id="b",
        weekdays=[Weekday.fri],
        text="Ben never works on Fridays",
        created_on=date(2026, 12, 1),
    )
    published = _published(_config(), {FRI: "a", SAT: "b"})

    result = _check(published, [FRI], [SAT], manager_rules=[rule])

    assert not result.allowed
    assert [(v.rule_id, v.employee_id) for v in result.new_violations] == [("HR-10", "b")]


def test_existing_violations_are_reported_separately_and_block_the_swap() -> None:
    sick_monday = Absence(
        employee_id="a",
        start_date=date(2026, 12, 7),
        end_date=date(2026, 12, 7),
        kind="unavailable",
    )
    published = _published(_config(), {MON: "a", FRI: "a", SAT: "b"})

    result = _check(published, [FRI], [SAT], absences=[sick_monday])

    assert not result.allowed
    assert result.new_violations == []
    assert [(v.rule_id, v.employee_id) for v in result.existing_violations] == [("HR-3", "a")]


def test_takeover_of_a_shift_the_absence_rules_out_repairs_the_rota() -> None:
    sick_monday = Absence(
        employee_id="a",
        start_date=date(2026, 12, 7),
        end_date=date(2026, 12, 7),
        kind="unavailable",
    )
    published = _published(_config(), {MON: "a", SAT: "b"})

    result = _check(published, [MON], [], absences=[sick_monday])

    assert result.allowed
    assert result.existing_violations == []


def test_later_end_of_work_before_a_published_following_week_is_refused() -> None:
    published = _published(_config(), {MON: "a", FRI: "a", SAT: "b"})

    refused = _check(published, [FRI], [SAT], following_week_employee_ids={"a", "b"})
    without_a = _check(published, [FRI], [SAT], following_week_employee_ids={"b"})

    assert not refused.allowed
    assert refused.new_violations == []
    assert refused.boundary_employee_ids == ["a"]
    assert refused.rota is None
    assert without_a.allowed
    assert without_a.boundary_employee_ids == []


@pytest.mark.parametrize(
    ("shifts_a", "shifts_b", "message"),
    [
        ([], [], "at least one shift"),
        ([SAT], [], "does not work shift"),
        ([FRI, FRI], [], "duplicates"),
        (["v1:nope:2026-12-11"], [], "unknown shift id"),
        ([MON], [], "already works shift"),
    ],
)
def test_invalid_swaps_raise(shifts_a: list[str], shifts_b: list[str], message: str) -> None:
    published = _published(_config(), {MON: "a", FRI: "a", SAT: "b"})
    published = published.model_copy(
        update={
            "assignments": [
                *published.assignments,
                Assignment(shift_id=MON, employee_id="b"),
            ]
        }
    )

    with pytest.raises(PlanningDataError, match=message):
        _check(published, shifts_a, shifts_b)


def test_swap_needs_a_published_rota_and_two_people_of_the_scope() -> None:
    published = _published(_config(), {FRI: "a", SAT: "b"})
    proposed = published.model_copy(update={"status": RotaStatus.proposed})

    with pytest.raises(PlanningDataError, match="published rota"):
        _check(proposed, [FRI], [SAT])
    with pytest.raises(PlanningDataError, match="unknown employee id 'x'"):
        check_swap(
            _config(),
            published,
            employee_a="a",
            shifts_a=[FRI],
            employee_b="x",
            shifts_b=[],
            employees=[A, B],
            absences=[],
            events=[],
        )
    with pytest.raises(PlanningDataError, match="two different employees"):
        check_swap(
            _config(),
            published,
            employee_a="a",
            shifts_a=[FRI],
            employee_b="a",
            shifts_b=[],
            employees=[A, B],
            absences=[],
            events=[],
        )


# --- find_swap_partners (AC-6.4) ---------------------------------------------------


def test_partners_list_takeovers_and_return_shifts_in_substitute_order() -> None:
    c_no_friday = _employee("c", "Cleo C.", available_weekdays=["mon", "sat"])
    d_busy = _employee("d", "Dan D.")
    mini = _employee(
        "m",
        "Mia M.",
        contract_type="mini_job",
        contract_hours_per_month=None,
        hourly_wage_eur=13.0,
    )
    employees = [A, B, c_no_friday, d_busy, mini]
    published = _published(_config(), {FRI: "a", SAT: "b", MON: "d", SAT_EARLY: "c"})

    result = find_swap_partners(
        _config(),
        published,
        employee_id="a",
        shift_id=FRI,
        employees=employees,
        absences=[],
        events=[],
    )

    assert result.employee_id == "a"
    assert result.shift == _line(FRI, "Fri 11.12.", "10:00–15:00")
    assert [p.employee_id for p in result.partners] == ["b", "d", "m"]
    b, d, m = result.partners
    assert (b.group, b.rank_minutes, b.reason) == (
        PartnerGroup.permanent,
        TARGET_20H - 300,
        "full-time, 0:23 h above weekly target",
    )
    assert b.can_take_over
    assert b.return_shifts == [_line(SAT, "Sat 12.12.", "10:00–15:00")]
    assert d.can_take_over
    assert d.return_shifts == [_line(MON, "Mon 07.12.", "10:00–15:00")]
    assert (m.group, m.can_take_over, m.return_shifts) == (PartnerGroup.mini_job, True, [])
    assert m.reason == "mini-job, 10:42 h left under the weekly cap"


def test_partners_need_the_employee_on_the_shift() -> None:
    published = _published(_config(), {FRI: "a", SAT: "b"})

    with pytest.raises(PlanningDataError, match="does not work shift"):
        find_swap_partners(
            _config(),
            published,
            employee_id="a",
            shift_id=SAT,
            employees=[A, B],
            absences=[],
            events=[],
        )
