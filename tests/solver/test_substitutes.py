from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from shift_planner.checker import check_rota
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.planning import Assignment, Rota, RotaStatus
from shift_planner.domain.staff import Absence, Employee
from shift_planner.solver import (
    SubstituteGroup,
    SubstituteResult,
    find_substitutes,
    replan_week,
    solve_week,
)
from shift_planner.solver.solve import SolveStatus
from shift_planner.solver.substitutes import EXTERNAL_REASON, format_minutes

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_START = date(2026, 12, 7)  # a Monday
SCOPE = "all"
S1 = "v1:s1:2026-12-07"
S2 = "v1:s2:2026-12-07"
S3 = "v1:s3:2026-12-08"


# --- helpers (copied from tests/solver/test_replan.py, not imported) -------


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


def _published(assignments: list[Assignment]) -> Rota:
    return Rota(
        scope_id=SCOPE,
        week_start=WEEK_START,
        assignments=assignments,
        status=RotaStatus.published,
        version=1,
    )


def _find(
    config: PlanningConfig, published: Rota, shift_id: str, **kwargs: object
) -> SubstituteResult:
    kwargs.setdefault("absences", [])
    kwargs.setdefault("events", [])
    return find_substitutes(config, published, shift_id, **kwargs)  # type: ignore[arg-type]


def _three_shift_config(*, s1_headcount: int = 1) -> PlanningConfig:
    return _config(
        [
            _template("s1", "mon", "10:00", "15:00", headcount=s1_headcount),
            _template("s2", "mon", "12:00", "20:00"),
            _template("s3", "tue", "10:00", "15:00"),
        ]
    )


def _monday_absence(employee_id: str) -> Absence:
    return Absence(
        employee_id=employee_id,
        start_date=WEEK_START,
        end_date=WEEK_START,
        kind="unavailable",
    )


# --- U1: order of groups and within groups, reasons, exclusions ------------


def test_u1_candidates_in_defined_order_with_reasons() -> None:
    config = _three_shift_config()
    employees = [
        _employee(id="ft1"),
        _employee(id="pt1", contract_type="part_time", contract_hours_per_month=80),
        _employee(id="ft3", hour_balance_min=1000),
        _employee(id="ft2"),
        _employee(id="ft4"),
        _employee(id="ft5", hour_balance_min=3000),
        _employee(id="ft6", hour_balance_min=3000),
        _employee(id="ft7"),
        _employee(id="ov1", allowed_venues=["v2"]),
        _employee(id="ck1", area="kitchen", qualifications=["cook"]),
        _employee(
            id="mj2",
            contract_type="mini_job",
            contract_hours_per_month=None,
            hourly_wage_eur=15.0,
        ),
        _employee(
            id="mj1",
            contract_type="mini_job",
            contract_hours_per_month=None,
            hourly_wage_eur=13.9,
        ),
    ]
    published = _published(
        [
            Assignment(shift_id=S1, employee_id="ft1"),
            Assignment(shift_id=S2, employee_id="ft7"),
            Assignment(shift_id=S3, employee_id="ft5"),
        ]
    )

    result = _find(config, published, S1, employees=employees, absences=[_monday_absence("ft1")])

    assert result.shift_id == S1
    assert result.open_slots == 1
    assert [(c.employee_id, c.group, c.rank_minutes, c.reason) for c in result.candidates] == [
        ("ft2", SubstituteGroup.permanent, 2215, "full-time, 36:55 h below weekly target"),
        ("ft4", SubstituteGroup.permanent, 2215, "full-time, 36:55 h below weekly target"),
        ("ft3", SubstituteGroup.permanent, 1215, "full-time, 20:15 h below weekly target"),
        ("pt1", SubstituteGroup.permanent, 1108, "part-time, 18:28 h below weekly target"),
        ("ft6", SubstituteGroup.permanent, 0, "full-time, on weekly target"),
        ("ft5", SubstituteGroup.permanent, -300, "full-time, 5:00 h above weekly target"),
        ("mj1", SubstituteGroup.mini_job, 600, "mini-job, 10:00 h left under the weekly cap"),
        ("mj2", SubstituteGroup.mini_job, 556, "mini-job, 9:16 h left under the weekly cap"),
        (None, SubstituteGroup.external, None, EXTERNAL_REASON),
    ]
    assert result.runtime_s >= 0.0


# --- U2: an external slot is an open slot (E2) ------------------------------


def test_u2_external_slot_is_open() -> None:
    config = _three_shift_config()
    ft2 = _employee(id="ft2")

    result = _find(
        config, _published([Assignment(shift_id=S1, employee_id=None)]), S1, employees=[ft2]
    )

    assert result.open_slots == 1
    assert [c.employee_id for c in result.candidates] == ["ft2", None]


# --- U3: a kept assignee of the shift is no candidate ----------------------


def test_u3_kept_assignee_is_no_candidate() -> None:
    config = _three_shift_config(s1_headcount=2)
    ft1 = _employee(id="ft1")
    ft2 = _employee(id="ft2")
    ft3 = _employee(id="ft3")
    published = _published(
        [Assignment(shift_id=S1, employee_id="ft1"), Assignment(shift_id=S1, employee_id="ft2")]
    )

    result = _find(
        config,
        published,
        S1,
        employees=[ft1, ft2, ft3],
        absences=[_monday_absence("ft1")],
    )

    assert result.open_slots == 1
    assert [c.employee_id for c in result.candidates] == ["ft3", None]


# --- U4: rest before the week rules a candidate out (HR-8) -----------------


def test_u4_previous_work_end_rules_out_candidate() -> None:
    config = _three_shift_config()
    ft2 = _employee(id="ft2")
    ft3 = _employee(id="ft3")
    published = _published([Assignment(shift_id=S1, employee_id=None)])

    result = _find(
        config,
        published,
        S1,
        employees=[ft2, ft3],
        previous_work_end={"ft2": datetime(2026, 12, 7, 2, 0)},  # 8 h before s1
    )

    assert [c.employee_id for c in result.candidates] == ["ft3", None]


# --- U5: errors ----------------------------------------------------------


def test_u5_requires_published_rota() -> None:
    config = _three_shift_config()
    proposed = _published([Assignment(shift_id=S1, employee_id=None)]).model_copy(
        update={"status": RotaStatus.proposed}
    )
    with pytest.raises(PlanningDataError):
        _find(config, proposed, S1, employees=[_employee(id="ft2")])


def test_u5_unknown_shift_id_raises() -> None:
    config = _three_shift_config()
    published = _published([Assignment(shift_id=S1, employee_id=None)])
    with pytest.raises(PlanningDataError):
        _find(config, published, "v1:unknown:2026-12-07", employees=[_employee(id="ft2")])


def test_u5_shift_without_open_slot_raises() -> None:
    config = _three_shift_config()
    published = _published([Assignment(shift_id=S1, employee_id="ft2")])
    with pytest.raises(PlanningDataError):
        _find(config, published, S1, employees=[_employee(id="ft2")])


def test_format_minutes() -> None:
    assert format_minutes(0) == "0:00 h"
    assert format_minutes(270) == "4:30 h"
    assert format_minutes(2215) == "36:55 h"


# --- Integration: generated dev data (S-2, AC-2.2, AC-2.4) ------------------

FRIDAY = date(2026, 12, 11)
LUNCH = "restaurant:lunch_station_2:2026-12-11"
EVENING = "restaurant:evening_station_fri_sat:2026-12-11"


def _dev_week() -> tuple[PlanningConfig, list[Employee], list[Absence], Rota]:
    config = load_config(REPO_ROOT / "config" / "three_venues.yaml")
    base = REPO_ROOT / "data" / "generated" / "three_venues" / "dev"
    employees = FileEmployeeSource(base / "employees.json").list_employees()
    absences = FileAbsenceSource(base / "absences.json").list_absences(
        WEEK_START, WEEK_START + timedelta(days=6)
    )
    initial = solve_week(
        config,
        "service",
        WEEK_START,
        employees=employees,
        absences=absences,
        events=[],
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )
    assert initial.status == SolveStatus.optimal
    assert initial.rota is not None
    published = initial.rota.model_copy(update={"status": RotaStatus.published})
    friday_absence = Absence(
        employee_id="service-04", start_date=FRIDAY, end_date=FRIDAY, kind="unavailable"
    )
    return config, employees, [*absences, friday_absence], published


def test_i1_substitutes_after_friday_absence() -> None:
    config, employees, absences, published = _dev_week()

    lunch = find_substitutes(
        config, published, LUNCH, employees=employees, absences=absences, events=[]
    )
    evening = find_substitutes(
        config, published, EVENING, employees=employees, absences=absences, events=[]
    )

    assert lunch.open_slots == 1
    assert [(c.employee_id, c.reason) for c in lunch.candidates] == [
        ("service-08", "part-time, 0:02 h above weekly target"),
        ("service-05", "full-time, 0:05 h above weekly target"),
        ("service-14", "mini-job, 4:30 h left under the weekly cap"),
        (None, EXTERNAL_REASON),
    ]
    assert evening.open_slots == 2
    assert [(c.employee_id, c.reason) for c in evening.candidates] == [
        ("service-07", "part-time, 0:02 h above weekly target"),
        (None, EXTERNAL_REASON),
    ]


def test_i2_accepted_substitute_replans_with_fewest_changes() -> None:
    config, employees, absences, published = _dev_week()

    result = replan_week(
        config,
        published,
        employees=employees,
        absences=absences,
        events=[],
        accepted_assignments=[Assignment(shift_id=LUNCH, employee_id="service-08")],
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )

    assert result.solve_result.status == SolveStatus.optimal
    assert [(c.shift_id, c.removed, c.added) for c in result.changes] == [
        (LUNCH, ["service-04"], ["service-08"]),
        (EVENING, ["service-04"], [None]),
    ]
    assert result.affected_employee_ids == ["service-04", "service-08"]
    rota = result.solve_result.rota
    assert rota is not None
    assert check_rota(rota, config=config, employees=employees, absences=absences, events=[]) == []


def test_i3_every_listed_candidate_can_be_accepted() -> None:
    config, employees, absences, published = _dev_week()

    for shift_id in (LUNCH, EVENING):
        result = find_substitutes(
            config, published, shift_id, employees=employees, absences=absences, events=[]
        )
        for candidate in result.candidates:
            if candidate.employee_id is None:
                continue
            replan = replan_week(
                config,
                published,
                employees=employees,
                absences=absences,
                events=[],
                accepted_assignments=[
                    Assignment(shift_id=shift_id, employee_id=candidate.employee_id)
                ],
                time_limit_s=20.0,
                num_workers=1,
                random_seed=0,
            )
            assert replan.solve_result.rota is not None, (shift_id, candidate.employee_id)
