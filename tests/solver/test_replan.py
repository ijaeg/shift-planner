from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest

from shift_planner.checker import check_rota
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus
from shift_planner.domain.staff import Absence, Employee
from shift_planner.solver import ReplanResult, ShiftChange, replan_week, solve_week
from shift_planner.solver.solve import SolveStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_START = date(2026, 12, 7)  # a Monday
SCOPE = "all"


# --- helpers (copied from tests/solver/test_solve.py, not imported) --------


def _employee(**overrides: object) -> Employee:
    base: dict[str, object] = {
        "id": "ft1",
        "pseudonym": "Full T.",
        "area": "service",
        "qualifications": ["station"],
        "allowed_venues": ["v1"],
        "contract_type": "full_time",
        "contract_hours_per_month": 160,
        "hourly_wage_eur": None,
        "hour_balance_min": 0,
        "available_weekdays": ["mon", "tue"],
        "wishes": [],
    }
    base.update(overrides)
    return Employee.model_validate(base)


def _config(shift_templates: list[dict[str, object]], **overrides: object) -> PlanningConfig:
    base: dict[str, object] = {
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
                "opening_hours": {
                    "mon": {"open": "08:00", "close": "23:59"},
                    "tue": {"open": "08:00", "close": "23:59"},
                },
                "shift_templates": shift_templates,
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
    base.update(overrides)
    return PlanningConfig.model_validate(base)


def _template(
    shift_id: str,
    weekday: str,
    start: str,
    end: str,
    *,
    headcount: int = 1,
    area: str = "service",
    role: str = "station",
) -> dict[str, object]:
    return {
        "id": shift_id,
        "weekdays": [weekday],
        "start": start,
        "end": end,
        "area": area,
        "role": role,
        "headcount": headcount,
    }


def _one_shift_config() -> PlanningConfig:
    return _config([_template("s1", "mon", "10:00", "15:00")])


def _published(assignments: list[Assignment], *, version: int = 1) -> Rota:
    return Rota(
        scope_id=SCOPE,
        week_start=WEEK_START,
        assignments=assignments,
        status=RotaStatus.published,
        version=version,
    )


def _assignment_map(rota: Rota) -> dict[str, list[str | None]]:
    result: dict[str, list[str | None]] = {}
    for assignment in rota.assignments:
        result.setdefault(assignment.shift_id, []).append(assignment.employee_id)
    return result


def _replan(config: PlanningConfig, published: Rota, **kwargs: object) -> ReplanResult:
    kwargs.setdefault("absences", [])
    kwargs.setdefault("events", [])
    kwargs.setdefault("time_limit_s", 10.0)
    kwargs.setdefault("num_workers", 1)
    kwargs.setdefault("random_seed", 0)
    return replan_week(config, published, **kwargs)  # type: ignore[arg-type]


# --- T1: absence moves the assignment -------------------------------------


def test_t1_absence_moves_assignment_to_available_employee() -> None:
    config = _one_shift_config()
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    absence = Absence(
        employee_id="ft1",
        start_date=date(2026, 12, 7),
        end_date=date(2026, 12, 7),
        kind="unavailable",
    )
    published = _published([Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1")])

    result = _replan(config, published, employees=[ft1, ft2], absences=[absence])

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert _assignment_map(rota) == {"v1:s1:2026-12-07": ["ft2"]}
    assert result.affected_shift_ids == ["v1:s1:2026-12-07"]
    assert result.changes == [
        ShiftChange(shift_id="v1:s1:2026-12-07", removed=["ft1"], added=["ft2"])
    ]
    assert result.affected_employee_ids == ["ft1", "ft2"]
    assert (
        check_rota(rota, config=config, employees=[ft1, ft2], absences=[absence], events=[]) == []
    )


# --- T2: lock keeps an unaffected shift external ----------------------------


def test_t2_lock_keeps_unaffected_shift_external() -> None:
    config = _config(
        [
            _template("s1", "mon", "10:00", "15:00"),
            _template("s2", "tue", "10:00", "15:00"),
        ]
    )
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    absence = Absence(
        employee_id="ft1",
        start_date=date(2026, 12, 8),
        end_date=date(2026, 12, 8),
        kind="unavailable",
    )
    published = _published(
        [
            Assignment(shift_id="v1:s1:2026-12-07", employee_id=None),
            Assignment(shift_id="v1:s2:2026-12-08", employee_id="ft1"),
        ]
    )

    result = _replan(config, published, employees=[ft1, ft2], absences=[absence])

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert _assignment_map(rota) == {
        "v1:s1:2026-12-07": [None],
        "v1:s2:2026-12-08": ["ft2"],
    }
    assert result.affected_shift_ids == ["v1:s2:2026-12-08"]
    assert result.changes == [
        ShiftChange(shift_id="v1:s2:2026-12-08", removed=["ft1"], added=["ft2"])
    ]
    assert result.affected_employee_ids == ["ft1", "ft2"]
    assert (
        check_rota(rota, config=config, employees=[ft1, ft2], absences=[absence], events=[]) == []
    )


# --- T3: an accepted substitute replaces the absent person ------------------


def test_t3_accepted_assignment_overrides_absence() -> None:
    config = _one_shift_config()
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    ft3 = _employee(id="ft3")
    absence = Absence(
        employee_id="ft1",
        start_date=date(2026, 12, 7),
        end_date=date(2026, 12, 7),
        kind="unavailable",
    )
    published = _published([Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1")])

    result = _replan(
        config,
        published,
        employees=[ft1, ft2, ft3],
        absences=[absence],
        accepted_assignments=[Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft3")],
    )

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert _assignment_map(rota) == {"v1:s1:2026-12-07": ["ft3"]}
    assert result.affected_shift_ids == ["v1:s1:2026-12-07"]
    assert result.changes == [
        ShiftChange(shift_id="v1:s1:2026-12-07", removed=["ft1"], added=["ft3"])
    ]
    assert result.affected_employee_ids == ["ft1", "ft3"]
    assert (
        check_rota(rota, config=config, employees=[ft1, ft2, ft3], absences=[absence], events=[])
        == []
    )


# --- T4: an accepted substitute conflicts with another fixed assignment ----


def test_t4_accepted_assignment_conflicts_with_other_fixed() -> None:
    config = _config(
        [
            _template("s1", "mon", "10:00", "15:00"),
            _template("s2", "mon", "12:00", "14:00"),
        ]
    )
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    absence = Absence(
        employee_id="ft1",
        start_date=date(2026, 12, 7),
        end_date=date(2026, 12, 7),
        kind="unavailable",
    )
    published = _published(
        [
            Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1"),
            Assignment(shift_id="v1:s2:2026-12-07", employee_id="ft2"),
        ]
    )

    result = _replan(
        config,
        published,
        employees=[ft1, ft2],
        absences=[absence],
        accepted_assignments=[Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft2")],
    )

    assert result.solve_result.status == SolveStatus.infeasible
    assert result.solve_result.rota is None
    assert result.solve_result.conflict_rule_ids == ["HR-11"]
    assert {(a.shift_id, a.employee_id) for a in result.solve_result.conflict_assignments} == {
        ("v1:s1:2026-12-07", "ft2"),
        ("v1:s2:2026-12-07", "ft2"),
    }
    assert result.affected_shift_ids == ["v1:s1:2026-12-07"]
    assert result.changes == []
    assert result.affected_employee_ids == []


# --- T5: an accepted substitute targets a structurally invalid person ------


def test_t5_accepted_assignment_on_absent_person_is_infeasible() -> None:
    config = _one_shift_config()
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    absence = Absence(
        employee_id="ft1",
        start_date=date(2026, 12, 7),
        end_date=date(2026, 12, 7),
        kind="unavailable",
    )
    published = _published([Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1")])

    result = _replan(
        config,
        published,
        employees=[ft1, ft2],
        absences=[absence],
        accepted_assignments=[Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1")],
    )

    assert result.solve_result.status == SolveStatus.infeasible
    assert result.solve_result.rota is None
    assert result.solve_result.conflict_rule_ids == ["HR-3"]
    assert result.solve_result.conflict_assignments == [
        Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1")
    ]
    assert result.affected_shift_ids == ["v1:s1:2026-12-07"]
    assert result.changes == []
    assert result.affected_employee_ids == []


# --- T6: headcount down releases the whole shift ----------------------------


def test_t6_headcount_down_releases_whole_shift() -> None:
    config = _config([_template("s1", "mon", "10:00", "15:00", headcount=1)])
    ft1 = _employee(id="ft1", hour_balance_min=3000)
    ft2 = _employee(id="ft2", hour_balance_min=3000)
    published = _published(
        [
            Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1"),
            Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft2"),
        ]
    )

    result = _replan(config, published, employees=[ft1, ft2])

    # hour_balance_min=3000 drives the weekly target to 0 for both (D-19
    # SG-1): working the shift only adds "plus" cost, so the sg1-minimal
    # solution leaves it external rather than keeping either employee.
    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert _assignment_map(rota) == {"v1:s1:2026-12-07": [None]}
    assert result.affected_shift_ids == ["v1:s1:2026-12-07"]
    assert result.changes == [
        ShiftChange(shift_id="v1:s1:2026-12-07", removed=["ft1", "ft2"], added=[None])
    ]
    assert result.affected_employee_ids == ["ft1", "ft2"]
    assert check_rota(rota, config=config, employees=[ft1, ft2], absences=[], events=[]) == []


# --- T7: headcount up adds a new assignment ---------------------------------


def test_t7_headcount_up_adds_new_assignment() -> None:
    config = _config([_template("s1", "mon", "10:00", "15:00", headcount=3)])
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    ft3 = _employee(id="ft3")
    published = _published(
        [
            Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1"),
            Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft2"),
        ]
    )

    result = _replan(config, published, employees=[ft1, ft2, ft3])

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert _assignment_map(rota) == {"v1:s1:2026-12-07": ["ft1", "ft2", "ft3"]}
    assert result.affected_shift_ids == ["v1:s1:2026-12-07"]
    assert result.changes == [ShiftChange(shift_id="v1:s1:2026-12-07", removed=[], added=["ft3"])]
    assert result.affected_employee_ids == ["ft3"]
    assert check_rota(rota, config=config, employees=[ft1, ft2, ft3], absences=[], events=[]) == []


# --- T8: a new shift gets solved, an existing one stays locked external ----


def test_t8_new_shift_gets_assignment_existing_stays_external() -> None:
    config = _config(
        [
            _template("s1", "mon", "10:00", "15:00"),
            _template("s2", "tue", "10:00", "15:00"),
        ]
    )
    ft1 = _employee(id="ft1", available_weekdays=["mon"])
    ft2 = _employee(id="ft2")
    published = _published([Assignment(shift_id="v1:s1:2026-12-07", employee_id=None)])

    result = _replan(config, published, employees=[ft1, ft2])

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert _assignment_map(rota) == {
        "v1:s1:2026-12-07": [None],
        "v1:s2:2026-12-08": ["ft2"],
    }
    assert result.affected_shift_ids == ["v1:s2:2026-12-08"]
    assert result.changes == [ShiftChange(shift_id="v1:s2:2026-12-08", removed=[], added=["ft2"])]
    assert result.affected_employee_ids == ["ft2"]
    assert check_rota(rota, config=config, employees=[ft1, ft2], absences=[], events=[]) == []


# --- T9: a removed shift's assignments are dropped --------------------------


def test_t9_removed_shift_assignments_drop() -> None:
    config = _one_shift_config()
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    published = _published(
        [
            Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1"),
            Assignment(shift_id="v1:s2:2026-12-08", employee_id="ft2"),
        ]
    )

    result = _replan(config, published, employees=[ft1, ft2])

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert _assignment_map(rota) == {"v1:s1:2026-12-07": ["ft1"]}
    assert result.affected_shift_ids == []
    assert result.changes == [ShiftChange(shift_id="v1:s2:2026-12-08", removed=["ft2"], added=[])]
    assert result.affected_employee_ids == ["ft2"]
    assert check_rota(rota, config=config, employees=[ft1, ft2], absences=[], events=[]) == []


# --- T10: an explicit release frees an external slot ------------------------


def test_t10_release_frees_external_slot() -> None:
    config = _one_shift_config()
    ft1 = _employee(id="ft1")
    published = _published([Assignment(shift_id="v1:s1:2026-12-07", employee_id=None)])

    result = _replan(config, published, employees=[ft1], release_shift_ids=["v1:s1:2026-12-07"])

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert _assignment_map(rota) == {"v1:s1:2026-12-07": ["ft1"]}
    assert result.affected_shift_ids == ["v1:s1:2026-12-07"]
    assert result.changes == [
        ShiftChange(shift_id="v1:s1:2026-12-07", removed=[None], added=["ft1"])
    ]
    assert result.affected_employee_ids == ["ft1"]
    assert check_rota(rota, config=config, employees=[ft1], absences=[], events=[]) == []


# --- T11: nothing changes ----------------------------------------------------


def test_t11_no_change_keeps_published_assignments() -> None:
    config = _config(
        [
            _template("s1", "mon", "10:00", "15:00"),
            _template("s2", "tue", "10:00", "15:00"),
        ]
    )
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    published = _published(
        [
            Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1"),
            Assignment(shift_id="v1:s2:2026-12-08", employee_id=None),
        ]
    )

    result = _replan(config, published, employees=[ft1, ft2])

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert result.affected_shift_ids == []
    assert result.changes == []
    assert result.affected_employee_ids == []
    assert Counter((a.shift_id, a.employee_id) for a in rota.assignments) == Counter(
        (a.shift_id, a.employee_id) for a in published.assignments
    )
    assert check_rota(rota, config=config, employees=[ft1, ft2], absences=[], events=[]) == []


# --- T12: errors --------------------------------------------------------------


def test_t12_published_must_have_published_status() -> None:
    config = _one_shift_config()
    ft1 = _employee(id="ft1")
    published = Rota(
        scope_id=SCOPE,
        week_start=WEEK_START,
        assignments=[Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1")],
        status=RotaStatus.proposed,
        version=1,
    )
    with pytest.raises(PlanningDataError):
        _replan(config, published, employees=[ft1])


def test_t12_unknown_release_shift_id_raises() -> None:
    config = _one_shift_config()
    ft1 = _employee(id="ft1")
    published = _published([Assignment(shift_id="v1:s1:2026-12-07", employee_id="ft1")])
    with pytest.raises(PlanningDataError):
        _replan(config, published, employees=[ft1], release_shift_ids=["unknown"])


def test_t12_solve_week_rejects_unknown_locked_shift_id() -> None:
    config = _one_shift_config()
    ft1 = _employee(id="ft1")
    with pytest.raises(PlanningDataError):
        solve_week(
            config,
            SCOPE,
            WEEK_START,
            employees=[ft1],
            absences=[],
            events=[],
            locked_shift_ids={"unknown"},
            time_limit_s=10.0,
            num_workers=1,
            random_seed=0,
        )


# --- Integration: generated dev data ----------------------------------------


def _load_three_venues() -> tuple[PlanningConfig, list[Employee], list[Absence]]:
    config = load_config(REPO_ROOT / "config" / "three_venues.yaml")
    base = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"
    employees = FileEmployeeSource(base / "employees.json").list_employees()
    absences = FileAbsenceSource(base / "absences.json").list_absences(
        WEEK_START, WEEK_START + timedelta(days=6)
    )
    return config, employees, absences


def _three_venues_events() -> list[Event]:
    return [
        Event(
            id="wedding",
            venue_id="event_venue",
            on_date=date(2026, 12, 12),
            start="18:00",
            end="02:00",
            guests=120,
            kind="wedding",
        ),
        Event(
            id="restaurant_party",
            venue_id="restaurant",
            on_date=date(2026, 12, 12),
            start="18:00",
            end="23:00",
            guests=60,
            kind="party",
        ),
    ]


def _initial_published_rota(
    config: PlanningConfig, employees: list[Employee], absences: list[Absence], events: list[Event]
) -> Rota:
    initial = solve_week(
        config,
        "service",
        WEEK_START,
        employees=employees,
        absences=absences,
        events=events,
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )
    assert initial.status == SolveStatus.optimal
    assert initial.rota is not None
    return initial.rota.model_copy(update={"status": RotaStatus.published, "version": 1})


def test_replan_i1_absence_after_publish() -> None:
    config, employees, absences = _load_three_venues()
    events = _three_venues_events()
    published = _initial_published_rota(config, employees, absences, events)

    friday = date(2026, 12, 11)
    shifts_by_id = {s.id: s for s in build_shift_instances(config, "service", WEEK_START, events)}
    friday_shift_ids_by_employee: dict[str, list[str]] = {}
    for assignment in published.assignments:
        if assignment.employee_id is None:
            continue
        shift = shifts_by_id.get(assignment.shift_id)
        if shift is not None and shift.on_date == friday:
            friday_shift_ids_by_employee.setdefault(assignment.employee_id, []).append(
                assignment.shift_id
            )

    person = next(e.id for e in employees if e.id in friday_shift_ids_by_employee)
    friday_shift_ids = set(friday_shift_ids_by_employee[person])

    new_absences = [
        *absences,
        Absence(employee_id=person, start_date=friday, end_date=friday, kind="unavailable"),
    ]

    result = replan_week(
        config,
        published,
        employees=employees,
        absences=new_absences,
        events=events,
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert set(result.affected_shift_ids) == friday_shift_ids
    for change in result.changes:
        assert change.shift_id in result.affected_shift_ids

    published_by_shift: dict[str, list[str | None]] = {}
    for assignment in published.assignments:
        published_by_shift.setdefault(assignment.shift_id, []).append(assignment.employee_id)
    new_by_shift: dict[str, list[str | None]] = {}
    for assignment in rota.assignments:
        new_by_shift.setdefault(assignment.shift_id, []).append(assignment.employee_id)

    for shift_id in shifts_by_id:
        if shift_id in result.affected_shift_ids:
            continue
        assert Counter(new_by_shift.get(shift_id, [])) == Counter(
            published_by_shift.get(shift_id, [])
        )

    assert person in result.affected_employee_ids
    person_friday_assignments_after = [
        a
        for a in rota.assignments
        if a.employee_id == person
        and shifts_by_id.get(a.shift_id) is not None
        and shifts_by_id[a.shift_id].on_date == friday
    ]
    assert person_friday_assignments_after == []

    assert (
        check_rota(rota, config=config, employees=employees, absences=new_absences, events=events)
        == []
    )


def test_replan_i2_no_changes() -> None:
    config, employees, absences = _load_three_venues()
    events = _three_venues_events()
    published = _initial_published_rota(config, employees, absences, events)

    result = replan_week(
        config,
        published,
        employees=employees,
        absences=absences,
        events=events,
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )

    assert result.solve_result.status == SolveStatus.optimal
    rota = result.solve_result.rota
    assert rota is not None
    assert rota.version == 2
    assert rota.status == RotaStatus.proposed
    assert result.changes == []
    assert result.affected_employee_ids == []
    assert Counter((a.shift_id, a.employee_id) for a in rota.assignments) == Counter(
        (a.shift_id, a.employee_id) for a in published.assignments
    )
