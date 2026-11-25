from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from shift_planner.checker import check_rota
from shift_planner.checker.structural import (
    check_hr1,
    check_hr2,
    check_hr3,
    check_hr4,
    check_hr5,
    check_hr6,
    check_hr11,
)
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.models import Area
from shift_planner.domain.planning import Assignment, Event, Rota, ShiftInstance, ShiftSource
from shift_planner.domain.staff import Absence, Employee

REPO_ROOT = Path(__file__).resolve().parents[2]


def _shift(**overrides: object) -> ShiftInstance:
    base: dict[str, object] = {
        "id": "s1",
        "venue_id": "v1",
        "on_date": date(2026, 12, 7),  # a Monday
        "starts_at": datetime(2026, 12, 7, 10, 0),
        "ends_at": datetime(2026, 12, 7, 18, 0),
        "area": Area.service,
        "role": "station",
        "headcount": 1,
        "requires_qualification": None,
        "source": ShiftSource.template,
        "event_id": None,
    }
    base.update(overrides)
    return ShiftInstance.model_validate(base)


def _employee(**overrides: object) -> Employee:
    base: dict[str, object] = {
        "id": "e1",
        "pseudonym": "Anna K.",
        "area": Area.service,
        "qualifications": ["station"],
        "allowed_venues": ["v1"],
        "contract_type": "full_time",
        "contract_hours_per_month": 160,
        "hourly_wage_eur": None,
        "hour_balance_min": 0,
        "available_weekdays": ["mon"],
        "wishes": [],
    }
    base.update(overrides)
    return Employee.model_validate(base)


def _assignment(**overrides: object) -> Assignment:
    base: dict[str, object] = {"shift_id": "s1", "employee_id": "e1"}
    base.update(overrides)
    return Assignment.model_validate(base)


def _rota(assignments: list[Assignment], **overrides: object) -> Rota:
    base: dict[str, object] = {
        "scope_id": "all",
        "week_start": date(2026, 12, 7),
        "assignments": assignments,
        "status": "proposed",
        "version": 1,
    }
    base.update(overrides)
    return Rota.model_validate(base)


def _event_staffing_config(**overrides: object) -> PlanningConfig:
    base: dict[str, object] = {
        "areas": [
            {"area": "kitchen", "roles": ["cook"]},
            {"area": "service", "roles": ["service_lead", "station"]},
            {"area": "dishwashing", "roles": ["dishwasher"]},
        ],
        "extra_qualifications": ["bar_strong", "event_lead"],
        "venues": [
            {
                "id": "v1",
                "name": "Venue One",
                "type": "fixed_hours",
                "opening_hours": {"mon": {"open": "08:00", "close": "22:00"}},
                "shift_templates": [
                    {
                        "id": "t1",
                        "weekdays": ["mon"],
                        "start": "10:00",
                        "end": "18:00",
                        "area": "service",
                        "role": "station",
                        "headcount": 1,
                    }
                ],
            }
        ],
        "planning_scopes": [
            {"id": "all", "name": "All", "areas": ["kitchen", "service", "dishwashing"]},
        ],
        "event_staffing": {
            "areas": {
                "kitchen": {"role": "cook", "guests_per_staff": 40},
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
            # generous on purpose: this fixture is used by check_rota in the sort-order
            # test below, which is not about working-time rules (HR-7/HR-8) and must not
            # trip them for its intentionally overlapping HR-11 fixture shifts.
            "daily_max_min": 1440,
            "rest_min": 660,
            "shortened_rest": None,
            "breaks": [{"worked_more_than_min": 360, "break_min": 30}],
            "split_break_max_min": 180,
            "split_span_max_min": 1440,
            "split_span_includes_break": True,
            "mini_job_monthly_cap_eur": 603,
        },
    }
    base.update(overrides)
    return PlanningConfig.model_validate(base)


# --- HR-1: demand coverage -------------------------------------------------


def test_hr1_exact_coverage_passes() -> None:
    shift = _shift(headcount=1)
    rota = _rota([_assignment(shift_id="s1")])
    assert check_hr1(rota, {"s1": shift}) == []


def test_hr1_under_coverage_fires() -> None:
    shift = _shift(headcount=2)
    rota = _rota([_assignment(shift_id="s1")])
    violations = check_hr1(rota, {"s1": shift})
    assert len(violations) == 1
    assert violations[0].rule_id == "HR-1"
    assert "1 assignment" in violations[0].message
    assert "requires 2" in violations[0].message


def test_hr1_over_coverage_fires() -> None:
    shift = _shift(headcount=1)
    rota = _rota(
        [_assignment(shift_id="s1", employee_id="e1"), _assignment(shift_id="s1", employee_id="e2")]
    )
    violations = check_hr1(rota, {"s1": shift})
    assert len(violations) == 1
    assert "2 assignment" in violations[0].message
    assert "requires 1" in violations[0].message


def test_hr1_assignment_to_unknown_shift_fires() -> None:
    rota = _rota([_assignment(shift_id="ghost-shift")])
    violations = check_hr1(rota, {})
    assert len(violations) == 1
    assert violations[0].shift_id == "ghost-shift"


# --- HR-2: qualification, venue, area --------------------------------------


def test_hr2_qualified_allowed_same_area_passes() -> None:
    shift = _shift(area=Area.service, role="station", venue_id="v1")
    employee = _employee(area=Area.service, qualifications=["station"], allowed_venues=["v1"])
    rota = _rota([_assignment()])
    assert check_hr2(rota, {"s1": shift}, {"e1": employee}) == []


def test_hr2_role_not_qualified_fires() -> None:
    shift = _shift(area=Area.service, role="station", venue_id="v1")
    employee = _employee(area=Area.service, qualifications=["service_lead"], allowed_venues=["v1"])
    violations = check_hr2(_rota([_assignment()]), {"s1": shift}, {"e1": employee})
    assert len(violations) == 1
    assert "not qualified" in violations[0].message


def test_hr2_venue_not_allowed_fires() -> None:
    shift = _shift(area=Area.service, role="station", venue_id="v1")
    employee = _employee(area=Area.service, qualifications=["station"], allowed_venues=["v2"])
    violations = check_hr2(_rota([_assignment()]), {"s1": shift}, {"e1": employee})
    assert len(violations) == 1
    assert "not allowed at venue" in violations[0].message


def test_hr2_area_mismatch_fires() -> None:
    shift = _shift(area=Area.service, role="station", venue_id="v1")
    # qualifications hand-crafted to isolate the area check from the role check.
    employee = _employee(area=Area.kitchen, qualifications=["station"], allowed_venues=["v1"])
    violations = check_hr2(_rota([_assignment()]), {"s1": shift}, {"e1": employee})
    assert len(violations) == 1
    assert "has area" in violations[0].message


def test_hr2_service_to_dishwashing_is_not_double_counted() -> None:
    shift = _shift(area=Area.dishwashing, role="dishwasher", venue_id="v1")
    employee = _employee(area=Area.service, qualifications=["dishwasher"], allowed_venues=["v1"])
    assert check_hr2(_rota([_assignment()]), {"s1": shift}, {"e1": employee}) == []


def test_hr2_unknown_employee_fires() -> None:
    rota = _rota([_assignment(employee_id="ghost")])
    violations = check_hr2(rota, {"s1": _shift()}, {})
    assert len(violations) == 1
    assert "is unknown" in violations[0].message


def test_hr2_known_employee_unknown_shift_is_skipped() -> None:
    # HR-1 reports the unknown shift id; HR-2 has nothing to check without a shift.
    rota = _rota([_assignment(shift_id="ghost-shift")])
    employee = _employee()
    assert check_hr2(rota, {}, {"e1": employee}) == []


# --- HR-3: absence and availability ----------------------------------------


def test_hr3_available_no_absence_passes() -> None:
    shift = _shift(on_date=date(2026, 12, 7))  # Monday
    employee = _employee(available_weekdays=["mon"])
    assert check_hr3(_rota([_assignment()]), {"s1": shift}, {"e1": employee}, []) == []


def test_hr3_absence_covering_date_fires() -> None:
    shift = _shift(on_date=date(2026, 12, 7))
    employee = _employee(available_weekdays=["mon"])
    absence = Absence.model_validate(
        {
            "employee_id": "e1",
            "start_date": "2026-12-06",
            "end_date": "2026-12-08",
            "kind": "unavailable",
        }
    )
    violations = check_hr3(_rota([_assignment()]), {"s1": shift}, {"e1": employee}, [absence])
    assert len(violations) == 1
    assert "absence" in violations[0].message


def test_hr3_weekday_not_available_fires() -> None:
    shift = _shift(on_date=date(2026, 12, 7))  # Monday
    employee = _employee(available_weekdays=["tue"])
    violations = check_hr3(_rota([_assignment()]), {"s1": shift}, {"e1": employee}, [])
    assert len(violations) == 1
    assert "not available" in violations[0].message


def test_hr3_known_employee_unknown_shift_is_skipped() -> None:
    rota = _rota([_assignment(shift_id="ghost-shift")])
    employee = _employee()
    assert check_hr3(rota, {}, {"e1": employee}, []) == []


# --- HR-4: service staff never on dishwashing -------------------------------


def test_hr4_service_on_service_shift_passes() -> None:
    shift = _shift(area=Area.service)
    employee = _employee(area=Area.service)
    assert check_hr4(_rota([_assignment()]), {"s1": shift}, {"e1": employee}) == []


def test_hr4_service_on_dishwashing_shift_fires() -> None:
    shift = _shift(area=Area.dishwashing, role="dishwasher")
    employee = _employee(area=Area.service, qualifications=["dishwasher"])
    violations = check_hr4(_rota([_assignment()]), {"s1": shift}, {"e1": employee})
    assert len(violations) == 1
    assert violations[0].rule_id == "HR-4"


def test_hr4_known_employee_unknown_shift_is_skipped() -> None:
    rota = _rota([_assignment(shift_id="ghost-shift")])
    employee = _employee()
    assert check_hr4(rota, {}, {"e1": employee}) == []


# --- HR-5: required qualification on a shift --------------------------------


def test_hr5_qualified_employee_satisfies() -> None:
    shift = _shift(requires_qualification="bar_strong")
    employee = _employee(qualifications=["station", "bar_strong"])
    assert check_hr5(_rota([_assignment()]), {"s1": shift}, {"e1": employee}) == []


def test_hr5_external_placeholder_satisfies() -> None:
    shift = _shift(requires_qualification="bar_strong")
    rota = _rota([_assignment(employee_id=None)])
    assert check_hr5(rota, {"s1": shift}, {}) == []


def test_hr5_unqualified_employee_fires() -> None:
    shift = _shift(requires_qualification="bar_strong")
    employee = _employee(qualifications=["station"])
    violations = check_hr5(_rota([_assignment()]), {"s1": shift}, {"e1": employee})
    assert len(violations) == 1
    assert "requires qualification" in violations[0].message


# --- HR-6: event lead never on an excluded role -----------------------------


def test_hr6_non_lead_on_excluded_role_passes() -> None:
    config = _event_staffing_config()
    shift = _shift(role="station")
    employee = _employee(qualifications=["station"])
    assert check_hr6(_rota([_assignment()]), {"s1": shift}, {"e1": employee}, config) == []


def test_hr6_lead_qualified_on_excluded_role_fires() -> None:
    config = _event_staffing_config()
    shift = _shift(role="station")
    employee = _employee(qualifications=["service_lead", "station"])
    violations = check_hr6(_rota([_assignment()]), {"s1": shift}, {"e1": employee}, config)
    assert len(violations) == 1
    assert violations[0].rule_id == "HR-6"


def test_hr6_known_employee_unknown_shift_is_skipped() -> None:
    config = _event_staffing_config()
    rota = _rota([_assignment(shift_id="ghost-shift")])
    employee = _employee()
    assert check_hr6(rota, {}, {"e1": employee}, config) == []


# --- HR-11: double-booking ---------------------------------------------------


def test_hr11_single_assignment_passes() -> None:
    shift = _shift()
    assert check_hr11(_rota([_assignment()]), {"s1": shift}) == []


def test_hr11_same_employee_twice_on_one_shift_fires() -> None:
    rota = _rota([_assignment(shift_id="s1"), _assignment(shift_id="s1")])
    violations = check_hr11(rota, {"s1": _shift()})
    assert len(violations) == 1
    assert "2 times" in violations[0].message


def test_hr11_overlapping_shifts_fire() -> None:
    shift_a = _shift(
        id="s1", starts_at=datetime(2026, 12, 7, 10, 0), ends_at=datetime(2026, 12, 7, 18, 0)
    )
    shift_b = _shift(
        id="s2", starts_at=datetime(2026, 12, 7, 12, 0), ends_at=datetime(2026, 12, 7, 20, 0)
    )
    rota = _rota([_assignment(shift_id="s1"), _assignment(shift_id="s2")])
    violations = check_hr11(rota, {"s1": shift_a, "s2": shift_b})
    assert len(violations) == 1
    assert violations[0].rule_id == "HR-11"


def test_hr11_non_overlapping_shifts_pass() -> None:
    shift_a = _shift(
        id="s1", starts_at=datetime(2026, 12, 7, 10, 0), ends_at=datetime(2026, 12, 7, 14, 0)
    )
    shift_b = _shift(
        id="s2", starts_at=datetime(2026, 12, 7, 14, 0), ends_at=datetime(2026, 12, 7, 20, 0)
    )
    rota = _rota([_assignment(shift_id="s1"), _assignment(shift_id="s2")])
    assert check_hr11(rota, {"s1": shift_a, "s2": shift_b}) == []


# --- check_rota: violations are sorted numerically by rule id --------------


def test_check_rota_sorts_hr2_before_hr11() -> None:
    venue = {
        "id": "v1",
        "name": "Venue One",
        "type": "fixed_hours",
        "opening_hours": {"mon": {"open": "08:00", "close": "22:00"}},
        "shift_templates": [
            {
                "id": "t1",
                "weekdays": ["mon"],
                "start": "10:00",
                "end": "18:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "t2",
                "weekdays": ["mon"],
                "start": "12:00",
                "end": "20:00",
                "area": "service",
                "role": "station",
                "headcount": 1,
            },
            {
                "id": "t3",
                "weekdays": ["mon"],
                "start": "10:00",
                "end": "18:00",
                "area": "kitchen",
                "role": "cook",
                "headcount": 1,
            },
        ],
    }
    config = _event_staffing_config(venues=[venue])
    employee = _employee()  # area=service, qualifications=["station"], allowed_venues=["v1"]

    rota = Rota(
        scope_id="all",
        week_start=date(2026, 12, 7),
        assignments=[
            # overlapping shifts for the same employee: HR-11
            Assignment(shift_id="v1:t1:2026-12-07", employee_id="e1"),
            Assignment(shift_id="v1:t2:2026-12-07", employee_id="e1"),
            # unknown employee: HR-2
            Assignment(shift_id="v1:t3:2026-12-07", employee_id="ghost"),
        ],
        status="proposed",
        version=1,
    )

    violations = check_rota(rota, config=config, employees=[employee], absences=[], events=[])

    rule_ids = [v.rule_id for v in violations]
    assert rule_ids == ["HR-2", "HR-11"]


# --- integration: three_venues dev data, 120-guest event --------------------

WEEK_START = date(2026, 12, 7)


def _dev_employees() -> list[Employee]:
    path = REPO_ROOT / "data" / "generated" / "three_venues" / "dev" / "employees.json"
    return FileEmployeeSource(path).list_employees()


def _dev_absences() -> list[Absence]:
    path = REPO_ROOT / "data" / "generated" / "three_venues" / "dev" / "absences.json"
    return FileAbsenceSource(path).list_absences(WEEK_START, WEEK_START)


def _fully_staffed_rota(config: PlanningConfig, scope_id: str, events: list[Event]) -> Rota:
    shifts = build_shift_instances(config, scope_id, WEEK_START, events)
    assignments = [
        Assignment(shift_id=shift.id, employee_id=None)
        for shift in shifts
        for _ in range(shift.headcount)
    ]
    return Rota(
        scope_id=scope_id,
        week_start=WEEK_START,
        assignments=assignments,
        status="proposed",
        version=1,
    )


def test_integration_external_placeholders_have_no_violations() -> None:
    config = load_config(REPO_ROOT / "config" / "three_venues.yaml")
    employees = _dev_employees()
    absences = _dev_absences()
    events = [
        Event(
            id="wedding",
            venue_id="event_venue",
            on_date=date(2026, 12, 12),
            start="18:00",
            end="02:00",
            guests=120,
            kind="wedding",
        )
    ]

    for scope_id in ("service", "kitchen"):
        rota = _fully_staffed_rota(config, scope_id, events)
        violations = check_rota(
            rota, config=config, employees=employees, absences=absences, events=events
        )
        assert violations == []


def test_integration_service_employee_on_dishwasher_slot() -> None:
    """Deviation from the work-package prompt, reported at the halt: assigning a
    service employee to a dishwashing shift also fires HR-2 (role not in
    qualifications) in addition to HR-4 (service staff never on dishwashing),
    because the only role of the dishwashing area is "dishwasher" and no
    service employee in the sample data holds that qualification. The HR-2
    "area differs" check alone is suppressed for this pair (see
    test_hr2_service_to_dishwashing_is_not_double_counted), but the role check
    is a separate HR-2 clause with no such exception in the spec.
    """
    config = load_config(REPO_ROOT / "config" / "three_venues.yaml")
    employees = _dev_employees()
    absences = _dev_absences()
    events = [
        Event(
            id="wedding",
            venue_id="event_venue",
            on_date=date(2026, 12, 12),
            start="18:00",
            end="02:00",
            guests=120,
            kind="wedding",
        )
    ]

    rota = _fully_staffed_rota(config, "kitchen", events)
    dishwasher_shift_id = "restaurant:dishwasher_daily:2026-12-07"
    assert any(a.shift_id == dishwasher_shift_id for a in rota.assignments)

    mutated_assignments = [
        Assignment(shift_id=dishwasher_shift_id, employee_id="service-01")
        if assignment.shift_id == dishwasher_shift_id
        else assignment
        for assignment in rota.assignments
    ]
    mutated_rota = rota.model_copy(update={"assignments": mutated_assignments})

    violations = check_rota(
        mutated_rota, config=config, employees=employees, absences=absences, events=events
    )

    # slot count is unchanged (a swap, not an addition), so there is no HR-1
    # over-coverage; HR-4 fires as expected, plus HR-2 for the role mismatch.
    assert {(v.rule_id, v.shift_id, v.employee_id) for v in violations} == {
        ("HR-2", dishwasher_shift_id, "service-01"),
        ("HR-4", dishwasher_shift_id, "service-01"),
    }
