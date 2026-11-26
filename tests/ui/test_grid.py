from __future__ import annotations

from datetime import date

import pytest

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.planning import Assignment, Rota, RotaStatus
from shift_planner.domain.staff import Employee
from shift_planner.solver.solve import SolveStatus
from shift_planner.ui.grid import (
    ExternalSlotWarning,
    GridRow,
    GridRowKind,
    MiniJobWarning,
    UnmetWishWarning,
    build_venue_grid,
    build_warnings,
    plan_status_label,
)

SCOPE = "all"
WEEK_START = date(2026, 12, 7)  # a Monday
SUNDAY = date(2026, 12, 13)

# --- helpers (copied from tests/store/test_rota_store.py, not imported) --------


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
        "available_weekdays": ["mon"],
        "wishes": [],
    }
    base.update(overrides)
    return Employee.model_validate(base)


def _config() -> PlanningConfig:
    return PlanningConfig.model_validate(
        {
            "areas": [
                {"area": "kitchen", "roles": ["cook"]},
                {"area": "service", "roles": ["station", "bar"]},
                {"area": "dishwashing", "roles": ["dishwasher"]},
            ],
            "extra_qualifications": ["event_lead"],
            "venues": [
                {
                    "id": "v1",
                    "name": "Fixture Venue",
                    "type": "fixed_hours",
                    "opening_hours": {
                        "mon": {"open": "07:00", "close": "23:59"},
                        "sun": {"open": "07:00", "close": "23:59"},
                    },
                    "shift_templates": [
                        {
                            "id": "lunch",
                            "weekdays": ["mon"],
                            "start": "10:00",
                            "end": "15:00",
                            "area": "service",
                            "role": "station",
                            "headcount": 2,
                        },
                        {
                            "id": "bar_eve",
                            "weekdays": ["mon"],
                            "start": "18:00",
                            "end": "23:00",
                            "area": "service",
                            "role": "bar",
                            "headcount": 1,
                        },
                        {
                            "id": "dish",
                            "weekdays": ["mon"],
                            "start": "14:00",
                            "end": "23:00",
                            "area": "dishwashing",
                            "role": "dishwasher",
                            "headcount": 1,
                        },
                        {
                            "id": "late",
                            "weekdays": ["sun"],
                            "start": "20:00",
                            "end": "02:00",
                            "area": "service",
                            "role": "bar",
                            "headcount": 1,
                        },
                    ],
                },
                {
                    "id": "v2",
                    "name": "Second Venue",
                    "type": "fixed_hours",
                    "opening_hours": {
                        "mon": {"open": "07:00", "close": "23:59"},
                        "sun": {"open": "07:00", "close": "23:59"},
                    },
                    "shift_templates": [
                        {
                            "id": "v2_lunch",
                            "weekdays": ["mon"],
                            "start": "11:00",
                            "end": "15:00",
                            "area": "service",
                            "role": "station",
                            "headcount": 1,
                        }
                    ],
                },
            ],
            "planning_scopes": [
                {"id": "all", "name": "All", "areas": ["service", "kitchen", "dishwashing"]}
            ],
            "event_staffing": {
                "areas": {"service": {"role": "station", "fixed_headcount": 1}},
                "lead_area": "service",
                "lead_role": "bar",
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


def _fixture_employees(*, mj1_hourly_wage_eur: float = 26.00) -> list[Employee]:
    ft1 = _employee(
        id="ft1",
        pseudonym="Full T.",
        area="service",
        qualifications=["station", "bar"],
        allowed_venues=["v1", "v2"],
        wishes=[{"on_date": WEEK_START, "kind": "day_off"}],
    )
    mj1 = _employee(
        id="mj1",
        pseudonym="Mini J.",
        area="service",
        qualifications=["station"],
        allowed_venues=["v1"],
        contract_type="mini_job",
        contract_hours_per_month=None,
        hourly_wage_eur=mj1_hourly_wage_eur,
    )
    dw1 = _employee(
        id="dw1",
        pseudonym="Dish W.",
        area="dishwashing",
        qualifications=["dishwasher"],
        allowed_venues=["v1"],
        wishes=[{"on_date": date(2026, 12, 8), "kind": "day_off"}],
    )
    ft2 = _employee(
        id="ft2",
        pseudonym="Spare S.",
        area="service",
        qualifications=["station"],
        allowed_venues=["v1"],
    )
    return [ft1, mj1, dw1, ft2]


def _base_rota(version: int = 1) -> Rota:
    return Rota(
        scope_id=SCOPE,
        week_start=WEEK_START,
        assignments=[
            Assignment(shift_id="v1:lunch:2026-12-07", employee_id="ft1"),
            Assignment(shift_id="v1:lunch:2026-12-07", employee_id="mj1"),
            Assignment(shift_id="v1:bar_eve:2026-12-07", employee_id=None),
            Assignment(shift_id="v1:dish:2026-12-07", employee_id="dw1"),
            Assignment(shift_id=f"v1:late:{SUNDAY.isoformat()}", employee_id=None),
            Assignment(shift_id="v2:v2_lunch:2026-12-07", employee_id=None),
        ],
        status=RotaStatus.proposed,
        version=version,
    )


def _shifts(config: PlanningConfig) -> list:
    return build_shift_instances(config, SCOPE, WEEK_START, [])


def _empty_week() -> list[list[str]]:
    return [[] for _ in range(7)]


# --- 1: v1 grid rows ---------------------------------------------------------


def test_build_venue_grid_v1() -> None:
    config = _config()
    employees = _fixture_employees()
    shifts = _shifts(config)
    rota = _base_rota()

    rows = build_venue_grid(rota, shifts, employees, config, "v1")

    full_t_cells = _empty_week()
    full_t_cells[0] = ["10:00–15:00 · station"]
    mini_j_cells = _empty_week()
    mini_j_cells[0] = ["10:00–15:00 · station"]
    external_cells = _empty_week()
    external_cells[0] = ["1× 18:00–23:00 · bar"]
    external_cells[6] = ["1× 20:00–02:00 · bar"]
    dish_w_cells = _empty_week()
    dish_w_cells[0] = ["14:00–23:00"]

    assert rows == [
        GridRow(kind=GridRowKind.area, label="Service", cells=[]),
        GridRow(kind=GridRowKind.person, label="Full T.", cells=full_t_cells),
        GridRow(kind=GridRowKind.person, label="Mini J.", cells=mini_j_cells),
        GridRow(kind=GridRowKind.external, label="External – book", cells=external_cells),
        GridRow(kind=GridRowKind.area, label="Dishwashing", cells=[]),
        GridRow(kind=GridRowKind.person, label="Dish W.", cells=dish_w_cells),
    ]


# --- 2: v2 grid ---------------------------------------------------------------


def test_build_venue_grid_v2() -> None:
    config = _config()
    employees = _fixture_employees()
    shifts = _shifts(config)
    rota = _base_rota()

    rows = build_venue_grid(rota, shifts, employees, config, "v2")

    external_cells = _empty_week()
    external_cells[0] = ["1× 11:00–15:00 · station"]

    assert rows == [
        GridRow(kind=GridRowKind.area, label="Service", cells=[]),
        GridRow(kind=GridRowKind.external, label="External – book", cells=external_cells),
    ]


# --- 3: two shifts of one person on a day, given in reverse order -----------


def test_build_venue_grid_sorts_same_day_shifts_by_start_time() -> None:
    config = _config()
    employees = _fixture_employees()
    shifts = _shifts(config)
    rota = Rota(
        scope_id=SCOPE,
        week_start=WEEK_START,
        assignments=[
            Assignment(shift_id="v1:bar_eve:2026-12-07", employee_id="ft1"),
            Assignment(shift_id="v1:lunch:2026-12-07", employee_id="ft1"),
            Assignment(shift_id="v1:lunch:2026-12-07", employee_id="mj1"),
        ],
        status=RotaStatus.proposed,
        version=1,
    )

    rows = build_venue_grid(rota, shifts, employees, config, "v1")

    full_t_row = next(row for row in rows if row.label == "Full T.")
    assert full_t_row.cells[0] == ["10:00–15:00 · station", "18:00–23:00 · bar"]


# --- 4: external warnings -----------------------------------------------------


def test_build_warnings_external_order() -> None:
    config = _config()
    employees = _fixture_employees()
    shifts = _shifts(config)
    rota = _base_rota()

    warnings = build_warnings(rota, shifts, employees, config)

    assert [(w.shift_id, w.time_range, w.role, w.count) for w in warnings.external] == [
        ("v1:bar_eve:2026-12-07", "18:00–23:00", "bar", 1),
        (f"v1:late:{SUNDAY.isoformat()}", "20:00–02:00", "bar", 1),
        ("v2:v2_lunch:2026-12-07", "11:00–15:00", "station", 1),
    ]
    assert warnings.external[0] == ExternalSlotWarning(
        shift_id="v1:bar_eve:2026-12-07",
        venue_id="v1",
        on_date=WEEK_START,
        time_range="18:00–23:00",
        role="bar",
        count=1,
    )


# --- 5: unmet wishes -----------------------------------------------------------


def test_build_warnings_unmet_wishes() -> None:
    config = _config()
    employees = _fixture_employees()
    shifts = _shifts(config)
    rota = _base_rota()

    warnings = build_warnings(rota, shifts, employees, config)

    assert warnings.unmet_wishes == [
        UnmetWishWarning(employee_id="ft1", pseudonym="Full T.", on_date=WEEK_START)
    ]


# --- 6: mini-job cap -----------------------------------------------------------


@pytest.mark.parametrize(
    ("wage", "expect_warning"),
    [
        (26.00, True),
        (25.00, False),
    ],
)
def test_build_warnings_mini_job_cap(wage: float, expect_warning: bool) -> None:
    config = _config()
    employees = _fixture_employees(mj1_hourly_wage_eur=wage)
    shifts = _shifts(config)
    rota = _base_rota()

    warnings = build_warnings(rota, shifts, employees, config)

    if expect_warning:
        assert warnings.mini_job == [
            MiniJobWarning(
                employee_id="mj1", pseudonym="Mini J.", earnings_eur=130.00, cap_eur=139.15
            )
        ]
    else:
        assert warnings.mini_job == []


# --- 7: plan_status_label ------------------------------------------------------


def test_plan_status_label_optimal() -> None:
    assert (
        plan_status_label(RotaStatus.proposed, 1, SolveStatus.optimal)
        == "Optimal plan · proposed v1"
    )


def test_plan_status_label_feasible() -> None:
    assert (
        plan_status_label(RotaStatus.proposed, 2, SolveStatus.feasible)
        == "Good plan (time limit reached) · proposed v2"
    )


def test_plan_status_label_published_without_solve_status() -> None:
    assert plan_status_label(RotaStatus.published, 3) == "Published v3"


def test_plan_status_label_proposed_without_solve_status_raises() -> None:
    with pytest.raises(ValueError, match="no plan status label"):
        plan_status_label(RotaStatus.proposed, 1)
