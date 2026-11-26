from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus
from shift_planner.domain.staff import Absence, Employee
from shift_planner.solver import replan_week, solve_week
from shift_planner.solver.solve import SolveStatus
from shift_planner.store import (
    RotaRejectedError,
    RotaStore,
    RotaStoreError,
    RotaVersionError,
    WeekBoundaryError,
)
from shift_planner.store.rotas import _latest_ends

REPO_ROOT = Path(__file__).resolve().parents[2]
SCOPE = "all"
A = date(2026, 12, 7)  # a Monday
B = date(2026, 12, 14)  # the following Monday


# --- helpers (copied from tests/solver/test_replan.py, not imported) --------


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
        "available_weekdays": ["mon", "sun"],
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
                    "sun": {"open": "08:00", "close": "23:59"},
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


def _fixture_config() -> PlanningConfig:
    return _config(
        [
            _template("mon_early", "mon", "08:00", "12:00"),
            _template("sun_late", "sun", "18:00", "23:00"),
        ]
    )


def _fixture_employees() -> list[Employee]:
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    lead1 = _employee(id="lead1", qualifications=["service_lead"])
    return [ft1, ft2, lead1]


def _rota(week_start: date, mon: str | None, sun: str | None, version: int) -> Rota:
    monday = week_start
    sunday = week_start + timedelta(days=6)
    return Rota(
        scope_id=SCOPE,
        week_start=week_start,
        assignments=[
            Assignment(shift_id=f"v1:mon_early:{monday.isoformat()}", employee_id=mon),
            Assignment(shift_id=f"v1:sun_late:{sunday.isoformat()}", employee_id=sun),
        ],
        status=RotaStatus.proposed,
        version=version,
    )


def _publish(
    store: RotaStore,
    config: PlanningConfig,
    employees: list[Employee],
    rota: Rota,
    *,
    absences: list[Absence] | None = None,
    events: list[Event] | None = None,
) -> Rota:
    return store.publish(
        rota,
        config=config,
        employees=employees,
        absences=absences or [],
        events=events or [],
    )


# --- T1: round trip, survives restart ---------------------------------------


def test_round_trip_publish_and_restart(tmp_path: Path) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    db_path = tmp_path / "rotas.db"
    store = RotaStore(db_path)

    assert store.shifts(SCOPE, A) == []

    rota = _rota(A, "ft1", None, 1)
    published = _publish(store, config, employees, rota)

    assert published.status == RotaStatus.published
    assert published.version == 1
    assert store.latest(SCOPE, A) == published
    assert store.versions(SCOPE, A) == [1]
    assert store.next_version(SCOPE, A) == 2
    assert store.shifts(SCOPE, A) == build_shift_instances(config, SCOPE, A, [])

    restarted = RotaStore(db_path)
    assert restarted.latest(SCOPE, A) == published


# --- T2: a published rota is refused ------------------------------------------


def test_publish_refuses_non_proposed_rota(tmp_path: Path) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")
    rota = _rota(A, "ft1", None, 1).model_copy(update={"status": RotaStatus.published})

    with pytest.raises(RotaStoreError):
        _publish(store, config, employees, rota)

    assert store.versions(SCOPE, A) == []


# --- T3: wrong version number --------------------------------------------------


@pytest.mark.parametrize(
    ("pre_publish", "version", "expected_versions"),
    [
        (False, 2, []),
        (True, 1, [1]),
    ],
)
def test_publish_rejects_wrong_version(
    tmp_path: Path, pre_publish: bool, version: int, expected_versions: list[int]
) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")

    if pre_publish:
        _publish(store, config, employees, _rota(A, "ft1", None, 1))

    with pytest.raises(RotaVersionError):
        _publish(store, config, employees, _rota(A, "ft1", None, version))

    assert store.versions(SCOPE, A) == expected_versions


# --- T4: the checker gate ------------------------------------------------------


def _rota_lead1_unqualified() -> Rota:
    return _rota(A, "lead1", None, 1)


def _rota_missing_sun_assignment() -> Rota:
    return Rota(
        scope_id=SCOPE,
        week_start=A,
        assignments=[Assignment(shift_id=f"v1:mon_early:{A.isoformat()}", employee_id="ft1")],
        status=RotaStatus.proposed,
        version=1,
    )


@pytest.mark.parametrize(
    ("make_rota", "expected_rule_ids"),
    [
        (_rota_lead1_unqualified, ["HR-2", "HR-6"]),
        (_rota_missing_sun_assignment, ["HR-1"]),
    ],
)
def test_publish_rejects_checker_violations(
    tmp_path: Path, make_rota: object, expected_rule_ids: list[str]
) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")
    rota = make_rota()  # type: ignore[operator]

    with pytest.raises(RotaRejectedError) as exc_info:
        _publish(store, config, employees, rota)

    assert [violation.rule_id for violation in exc_info.value.violations] == expected_rule_ids
    assert store.latest(SCOPE, A) is None


# --- T5: previous_work_end -----------------------------------------------------


def test_previous_work_end(tmp_path: Path) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")

    _publish(store, config, employees, _rota(A, "ft1", "ft1", 1))
    assert store.previous_work_end(SCOPE, B) == {"ft1": datetime(2026, 12, 13, 23, 0)}
    assert store.previous_work_end(SCOPE, A) == {}

    _publish(store, config, employees, _rota(A, "ft1", None, 2))
    assert store.previous_work_end(SCOPE, B) == {"ft1": datetime(2026, 12, 7, 12, 0)}


# --- T6: the checker uses the previous week's end of work ---------------------


def test_publish_rejects_rest_violation_from_previous_week(tmp_path: Path) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")
    _publish(store, config, employees, _rota(A, "ft1", "ft1", 1))

    with pytest.raises(RotaRejectedError) as exc_info:
        _publish(store, config, employees, _rota(B, "ft1", None, 1))

    violations = exc_info.value.violations
    assert len(violations) == 1
    (violation,) = violations
    assert violation.rule_id == "HR-8"
    assert violation.employee_id == "ft1"
    assert violation.shift_id == f"v1:mon_early:{B.isoformat()}"
    assert "rest 9 h 00 min" in violation.message


def test_publish_accepts_when_previous_week_rest_is_sufficient(tmp_path: Path) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")
    _publish(store, config, employees, _rota(A, "ft1", "ft1", 1))

    published = _publish(store, config, employees, _rota(B, None, "ft1", 1))
    assert published.status == RotaStatus.published


# --- T7: week boundary, forward --------------------------------------------


def test_week_boundary_forward(tmp_path: Path) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")

    _publish(store, config, employees, _rota(A, "ft1", None, 1))
    _publish(store, config, employees, _rota(B, "ft1", None, 1))

    with pytest.raises(WeekBoundaryError) as exc_info:
        _publish(store, config, employees, _rota(A, "ft1", "ft1", 2))
    assert exc_info.value.employee_ids == ["ft1"]
    assert exc_info.value.next_week_start == B
    assert store.versions(SCOPE, A) == [1]

    _publish(store, config, employees, _rota(A, None, "ft2", 2))
    assert store.versions(SCOPE, A) == [1, 2]


# --- T8: week boundary, on the first publish of the earlier week --------------


def test_week_boundary_on_first_publish(tmp_path: Path) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")

    _publish(store, config, employees, _rota(B, "ft1", None, 1))

    with pytest.raises(WeekBoundaryError) as exc_info:
        _publish(store, config, employees, _rota(A, "ft1", None, 1))
    assert exc_info.value.employee_ids == ["ft1"]

    _publish(store, config, employees, _rota(A, None, "ft2", 1))
    assert store.versions(SCOPE, A) == [1]


def test_latest_ends_ignores_assignments_for_unknown_shifts() -> None:
    rota = Rota(
        scope_id=SCOPE,
        week_start=A,
        assignments=[Assignment(shift_id="unknown", employee_id="ft1")],
        status=RotaStatus.published,
        version=1,
    )
    assert _latest_ends(rota, {}) == {}


def test_publish_raises_rota_version_error_on_concurrent_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _fixture_config()
    employees = _fixture_employees()
    store = RotaStore(tmp_path / "rotas.db")
    _publish(store, config, employees, _rota(A, "ft1", None, 1))

    # Simulate another process publishing version 1 between this call's version
    # check and its insert: force next_version to report the already-used version
    # so step 2 passes and the insert itself hits the primary key.
    monkeypatch.setattr(store, "next_version", lambda scope_id, week_start: 1)

    with pytest.raises(RotaVersionError):
        _publish(store, config, employees, _rota(A, "ft1", None, 1))


# --- T9: non-Monday week_start --------------------------------------------------


@pytest.mark.parametrize("method_name", ["next_version", "previous_work_end"])
def test_non_monday_week_start_raises(tmp_path: Path, method_name: str) -> None:
    store = RotaStore(tmp_path / "rotas.db")
    method = getattr(store, method_name)
    with pytest.raises(PlanningDataError):
        method(SCOPE, date(2026, 12, 8))


# --- Integration: generated dev data, publish then replan and publish again ---


def _load_three_venues() -> tuple[PlanningConfig, list[Employee], list[Absence]]:
    config = load_config(REPO_ROOT / "config" / "three_venues.yaml")
    base = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"
    employees = FileEmployeeSource(base / "employees.json").list_employees()
    absences = FileAbsenceSource(base / "absences.json").list_absences(A, A + timedelta(days=6))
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


def test_integration_publish_then_replan_and_publish_again(tmp_path: Path) -> None:
    config, employees, absences = _load_three_venues()
    events = _three_venues_events()
    store = RotaStore(tmp_path / "rotas.db")

    initial = solve_week(
        config,
        "service",
        A,
        employees=employees,
        absences=absences,
        events=events,
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )
    assert initial.status == SolveStatus.optimal
    assert initial.rota is not None

    version = store.next_version("service", A)
    assert version == 1
    rota_v1 = initial.rota.model_copy(update={"version": version})
    published_v1 = store.publish(
        rota_v1, config=config, employees=employees, absences=absences, events=events
    )

    shifts = store.shifts("service", A)
    assert len(shifts) == 35
    assert len(published_v1.assignments) == 57

    shifts_by_id = {shift.id: shift for shift in shifts}
    expected_ends: dict[str, datetime] = {}
    for assignment in published_v1.assignments:
        if assignment.employee_id is None:
            continue
        shift = shifts_by_id[assignment.shift_id]
        current = expected_ends.get(assignment.employee_id)
        if current is None or shift.ends_at > current:
            expected_ends[assignment.employee_id] = shift.ends_at

    assert store.previous_work_end("service", B) == expected_ends

    friday = date(2026, 12, 11)
    friday_shift_ids = {shift.id for shift in shifts if shift.on_date == friday}
    friday_workers = {
        assignment.employee_id
        for assignment in published_v1.assignments
        if assignment.employee_id is not None and assignment.shift_id in friday_shift_ids
    }
    person = next(employee.id for employee in employees if employee.id in friday_workers)

    new_absences = [
        *absences,
        Absence(employee_id=person, start_date=friday, end_date=friday, kind="unavailable"),
    ]

    latest_rota = store.latest("service", A)
    assert latest_rota is not None

    replan_result = replan_week(
        config,
        latest_rota,
        employees=employees,
        absences=new_absences,
        events=events,
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )
    assert replan_result.solve_result.status == SolveStatus.optimal
    replan_rota = replan_result.solve_result.rota
    assert replan_rota is not None
    assert replan_rota.version == 2
    assert store.next_version("service", A) == 2

    published_v2 = store.publish(
        replan_rota, config=config, employees=employees, absences=new_absences, events=events
    )
    assert published_v2.status == RotaStatus.published
    assert published_v2.version == 2

    assert store.versions("service", A) == [1, 2]
    latest_v2 = store.latest("service", A)
    assert latest_v2 is not None
    assert Counter((a.shift_id, a.employee_id) for a in latest_v2.assignments) == Counter(
        (a.shift_id, a.employee_id) for a in replan_rota.assignments
    )
