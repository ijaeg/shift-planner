"""Explanations from planning data and the independent checker (S-3, S-4, AC-3.1,
AC-3.2, AC-4.4, D-37), including the fixed test case of spec §10: an event until
02:00 with the event lead on the early shift the next day."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Employee
from shift_planner.explanation import (
    ConflictDetail,
    RotaExplainer,
    RuleReason,
    ShiftLine,
    conflict_details,
)

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday
EVENT_LEAD = "ev1:lead"
FRIDAY_RUNNER = "venue2:runner_fri:2026-12-11"
MONDAY_STATION = "venue2:station_mon:2026-12-07"
REST_8_OF_11 = "employee 'lead1' rest 8 h 00 min, requires at least 11 h 00 min"
DAILY_12_30_OF_10 = "employee 'lead1' daily working time 12 h 30 min, maximum 10 h 00 min"


def _employee(employee_id: str, pseudonym: str, **overrides: Any) -> Employee:
    data: dict[str, Any] = {
        "id": employee_id,
        "pseudonym": pseudonym,
        "area": "service",
        "qualifications": ["runner", "station"],
        "allowed_venues": ["evhall", "venue2"],
        "contract_type": "full_time",
        "contract_hours_per_month": 20,
        "hourly_wage_eur": None,
        "hour_balance_min": 0,
        "available_weekdays": ["mon", "thu", "fri"],
        "wishes": [],
    }
    data.update(overrides)
    return Employee.model_validate(data)


def _rota(config: PlanningConfig, events: list[Event], filled: dict[str, list[str]]) -> Rota:
    """Every slot external except the employees given per shift."""
    assignments: list[Assignment] = []
    for shift in build_shift_instances(config, "service", WEEK_START, events):
        employee_ids = filled.get(shift.id, [])
        assignments.extend(Assignment(shift_id=shift.id, employee_id=e) for e in employee_ids)
        assignments.extend(
            Assignment(shift_id=shift.id, employee_id=None)
            for _ in range(shift.headcount - len(employee_ids))
        )
    return Rota(
        scope_id="service",
        week_start=WEEK_START,
        assignments=assignments,
        status=RotaStatus.proposed,
        version=1,
    )


# --- fixed test case spec §10 / AC-4.4 -------------------------------------------


def test_fixed_case_explains_why_the_lead_is_not_on_the_friday_early_shift(
    ac44_config: PlanningConfig, ac44_event: Event, ac44_lead: Employee
) -> None:
    config = ac44_config
    lead = ac44_lead
    rota = _rota(config, [ac44_event], {EVENT_LEAD: ["lead1"]})
    explainer = RotaExplainer(
        rota, config=config, employees=[lead], absences=[], events=[ac44_event]
    )

    explanation = explainer.explain_shift(FRIDAY_RUNNER)

    assert explanation.shift == ShiftLine(
        shift_id=FRIDAY_RUNNER,
        day="Fri 11.12.",
        venue="Fixture Venue",
        time_range="10:00–15:00",
        role="runner",
    )
    assert (explanation.headcount, explanation.assigned, explanation.external_slots) == (1, [], 1)
    [check] = explanation.others
    assert (check.employee_id, check.pseudonym, check.allowed) == ("lead1", "Lead One", False)
    assert check.reasons == [
        RuleReason(rule_id="HR-8", message=DAILY_12_30_OF_10),
        RuleReason(rule_id="HR-8", message=REST_8_OF_11),
    ]


def test_fixed_case_conflict_details_name_person_rule_and_values(
    ac44_config: PlanningConfig, ac44_event: Event, ac44_lead: Employee
) -> None:
    config = ac44_config
    fixed = [
        Assignment(shift_id=EVENT_LEAD, employee_id="lead1"),
        Assignment(shift_id=FRIDAY_RUNNER, employee_id="lead1"),
    ]

    details = conflict_details(
        config,
        "service",
        WEEK_START,
        fixed,
        employees=[ac44_lead],
        absences=[],
        events=[ac44_event],
    )

    friday = ShiftLine(
        shift_id=FRIDAY_RUNNER,
        day="Fri 11.12.",
        venue="Fixture Venue",
        time_range="10:00–15:00",
        role="runner",
    )
    lead_line = ShiftLine(
        shift_id=EVENT_LEAD,
        day="Thu 10.12.",
        venue="Fixture Event Hall",
        time_range="18:00–02:00",
        role="service lead",
    )
    assert details == [
        ConflictDetail(
            rule_id="HR-8",
            employee_id="lead1",
            pseudonym="Lead One",
            shift=lead_line,
            message=DAILY_12_30_OF_10,
        ),
        ConflictDetail(
            rule_id="HR-8",
            employee_id="lead1",
            pseudonym="Lead One",
            shift=friday,
            message=REST_8_OF_11,
        ),
    ]


def test_conflict_details_ignore_people_outside_the_core(
    ac44_config: PlanningConfig, ac44_event: Event, ac44_lead: Employee
) -> None:
    config = ac44_config
    details = conflict_details(
        config,
        "service",
        WEEK_START,
        [Assignment(shift_id=EVENT_LEAD, employee_id="lead1")],
        employees=[ac44_lead],
        absences=[],
        events=[ac44_event],
    )
    assert details == []


# --- shift view -------------------------------------------------------------------


def test_shift_view_allowed_person_and_assigned_people(ac44_config: PlanningConfig) -> None:
    config = ac44_config
    anna = _employee("a1", "Anna A.")
    ben = _employee("b1", "Ben B.")
    rota = _rota(config, [], {FRIDAY_RUNNER: ["a1"]})
    explainer = RotaExplainer(rota, config=config, employees=[anna, ben], absences=[], events=[])

    explanation = explainer.explain_shift(FRIDAY_RUNNER)

    assert (explanation.assigned, explanation.external_slots) == (["Anna A."], 0)
    [check] = explanation.others
    assert (check.employee_id, check.allowed, check.reasons) == ("b1", True, [])


def test_shift_view_names_manager_rule_and_availability(ac44_config: PlanningConfig) -> None:
    config = ac44_config
    anna = _employee("a1", "Anna A.", available_weekdays=["mon"])
    ben = _employee("b1", "Ben B.")
    rule = ManagerRule(
        kind=ManagerRuleKind.not_on_weekdays,
        employee_id="b1",
        weekdays=["fri"],
        text="Ben B. never works on Fridays.",
        created_on=date(2026, 11, 30),
    )
    rota = _rota(config, [], {})
    explainer = RotaExplainer(
        rota,
        config=config,
        employees=[anna, ben],
        absences=[],
        events=[],
        manager_rules=[rule],
    )

    checks = {c.employee_id: c for c in explainer.explain_shift(FRIDAY_RUNNER).others}

    assert [r.rule_id for r in checks["a1"].reasons] == ["HR-3"]
    assert [r.rule_id for r in checks["b1"].reasons] == ["HR-10"]


def test_shift_view_unknown_shift_id(ac44_config: PlanningConfig) -> None:
    config = ac44_config
    explainer = RotaExplainer(
        _rota(config, [], {}), config=config, employees=[], absences=[], events=[]
    )
    with pytest.raises(PlanningDataError, match="unknown shift id 'nope' in week 50/2026"):
        explainer.explain_shift("nope")


# --- employee view (AC-3.2) -------------------------------------------------------


def test_employee_view_unmet_wish_with_alternative_and_plus_hours(
    ac44_config: PlanningConfig,
) -> None:
    config = ac44_config
    anna = _employee("a1", "Anna A.", wishes=[{"kind": "day_off", "on_date": "2026-12-07"}])
    ben = _employee("b1", "Ben B.")
    rota = _rota(config, [], {MONDAY_STATION: ["a1"]})
    explainer = RotaExplainer(rota, config=config, employees=[anna, ben], absences=[], events=[])

    explanation = explainer.explain_employee("a1")

    assert [line.shift_id for line in explanation.shifts] == [MONDAY_STATION]
    # 20 h per month × 12 / 52 = 277 min target; the 5 h shift needs no break
    assert (explanation.planned_min, explanation.target_min, explanation.difference_min) == (
        300,
        277,
        23,
    )
    [wish] = explanation.day_off_wishes
    assert (wish.on_date, wish.met, wish.alternatives) == (date(2026, 12, 7), False, ["Ben B."])
    assert [line.shift_id for line in wish.shifts] == [MONDAY_STATION]
    assert [line.shift_id for line in explanation.allowed_open_shifts] == [FRIDAY_RUNNER]
    assert explanation.blocked_shifts_by_rule == {}


def test_employee_view_unavoidable_minus_hours(ac44_config: PlanningConfig) -> None:
    config = ac44_config
    anna = _employee("a1", "Anna A.", available_weekdays=["tue"])
    rota = _rota(config, [], {})
    explainer = RotaExplainer(rota, config=config, employees=[anna], absences=[], events=[])

    explanation = explainer.explain_employee("a1")

    assert explanation.shifts == []
    assert (explanation.planned_min, explanation.target_min, explanation.difference_min) == (
        0,
        277,
        -277,
    )
    assert explanation.allowed_open_shifts == []
    assert explanation.blocked_shifts_by_rule == {"HR-3": 2}
    assert explanation.day_off_wishes == []


def test_employee_view_weekend_and_evening_spread(
    ac44_config: PlanningConfig, ac44_event: Event, ac44_lead: Employee
) -> None:
    config = ac44_config
    lead = ac44_lead
    other_lead = _employee(
        "lead2",
        "Lead Two",
        qualifications=["service_lead", "runner", "event_lead"],
        available_weekdays=["thu", "fri"],
    )
    rota = _rota(config, [ac44_event], {EVENT_LEAD: ["lead1"]})
    explainer = RotaExplainer(
        rota, config=config, employees=[lead, other_lead], absences=[], events=[ac44_event]
    )

    explanation = explainer.explain_employee("lead1")

    assert (
        explanation.weekend_evening_shifts,
        explanation.group_min,
        explanation.group_max,
    ) == (1, 0, 1)
    assert explanation.blocked_shifts_by_rule == {"HR-7": 1, "HR-8": 1}


def test_employee_view_mini_jobber_has_no_target(ac44_config: PlanningConfig) -> None:
    config = ac44_config
    mini = _employee(
        "m1",
        "Mia M.",
        contract_type="mini_job",
        contract_hours_per_month=None,
        hourly_wage_eur=13.9,
    )
    explainer = RotaExplainer(
        _rota(config, [], {}), config=config, employees=[mini], absences=[], events=[]
    )

    explanation = explainer.explain_employee("m1")

    assert (explanation.target_min, explanation.difference_min) == (None, None)
    assert explanation.weekend_evening_shifts is None


def test_employee_view_unknown_employee(ac44_config: PlanningConfig) -> None:
    config = ac44_config
    explainer = RotaExplainer(
        _rota(config, [], {}), config=config, employees=[], absences=[], events=[]
    )
    with pytest.raises(
        PlanningDataError, match="unknown employee id 'x9' in planning scope 'service'"
    ):
        explainer.explain_employee("x9")
