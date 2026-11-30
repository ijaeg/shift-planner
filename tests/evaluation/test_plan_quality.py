from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.planning import Assignment, Rota, RotaStatus, ShiftInstance, ShiftSource
from shift_planner.domain.staff import Absence, ContractType, Employee
from shift_planner.evaluation import plan_quality
from shift_planner.evaluation.plan_quality import (
    Ev2CaseResult,
    Ev2Report,
    build_report,
    is_weekend_or_evening,
    main,
    minus_minutes,
    plus_minutes,
    report_markdown,
    run_ev2,
    weekend_evening_spread,
)
from shift_planner.evaluation.rule_compliance import load_ev1_cases
from shift_planner.solver.model import weekly_target_minutes
from shift_planner.solver.solve import SolveResult, SolveStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_PATH = REPO_ROOT / "evals" / "cases" / "ev1.yaml"
WEEK_START = date(2026, 12, 7)  # a Monday

_EXPECTED_BASELINE = {
    ("three_venues", "service", 50): (3768, 8, 4, 3256),
    ("three_venues", "service", 51): (4720, 7, 2, 3406),
    ("three_venues", "service", 52): (4720, 7, 2, 3406),
    ("three_venues", "service", 53): (4731, 9, 3, 4036),
    ("three_venues", "kitchen", 50): (2094, 4, 6, 1370),
    ("three_venues", "kitchen", 51): (2170, 5, 8, 1736),
    ("three_venues", "kitchen", 52): (2405, 4, 6, 1365),
    ("three_venues", "kitchen", 53): (2121, 5, 11, 926),
    ("single_venue", "all", 50): (2735, 6, 9, 757),
    ("single_venue", "all", 51): (3340, 6, 8, 757),
    ("single_venue", "all", 52): (3340, 6, 8, 757),
    ("single_venue", "all", 53): (2849, 6, 13, 65),
}


def _shift(
    on_date: date,
    starts_at: datetime,
    ends_at: datetime,
    *,
    area: str = "service",
) -> ShiftInstance:
    return ShiftInstance(
        id=f"v1:tmpl:{on_date.isoformat()}",
        venue_id="v1",
        on_date=on_date,
        starts_at=starts_at,
        ends_at=ends_at,
        area=area,  # type: ignore[arg-type]
        role="station",
        headcount=1,
        source=ShiftSource.template,
    )


# --- is_weekend_or_evening ---------------------------------------------------


def test_saturday_day_shift_is_weekend_or_evening() -> None:
    saturday = date(2026, 12, 12)
    shift = _shift(saturday, datetime(2026, 12, 12, 10, 0), datetime(2026, 12, 12, 15, 0))
    assert is_weekend_or_evening(shift) is True


def test_weekday_shift_ending_at_20_00_is_not_unpopular() -> None:
    weekday = date(2026, 12, 9)  # Wednesday
    shift = _shift(weekday, datetime(2026, 12, 9, 15, 0), datetime(2026, 12, 9, 20, 0))
    assert is_weekend_or_evening(shift) is False


def test_weekday_shift_ending_at_20_30_is_unpopular() -> None:
    weekday = date(2026, 12, 9)  # Wednesday
    shift = _shift(weekday, datetime(2026, 12, 9, 15, 30), datetime(2026, 12, 9, 20, 30))
    assert is_weekend_or_evening(shift) is True


def test_shift_ending_after_midnight_is_unpopular() -> None:
    weekday = date(2026, 12, 9)  # Wednesday
    shift = _shift(weekday, datetime(2026, 12, 9, 22, 0), datetime(2026, 12, 10, 2, 0))
    assert is_weekend_or_evening(shift) is True


# --- all-external rota --------------------------------------------------------


def _load_single_venue_test_data() -> tuple[PlanningConfig, list[Employee], list[Absence]]:
    config = load_config(REPO_ROOT / "config" / "single_venue.yaml")
    base = REPO_ROOT / "data" / "generated" / "single_venue" / "test"
    employees = FileEmployeeSource(base / "employees.json").list_employees()
    absences = FileAbsenceSource(base / "absences.json").list_absences(
        WEEK_START, WEEK_START + timedelta(days=6)
    )
    return config, employees, absences


def test_all_external_rota_metrics() -> None:
    config, employees, absences = _load_single_venue_test_data()
    shifts = build_shift_instances(config, "all", WEEK_START, [])
    rota = Rota(
        scope_id="all",
        week_start=WEEK_START,
        assignments=[Assignment(shift_id=s.id, employee_id=None) for s in shifts],
        status=RotaStatus.proposed,
        version=1,
    )

    scope = next(s for s in config.planning_scopes if s.id == "all")
    permanent = [
        e
        for e in employees
        if e.area in scope.areas
        and e.contract_type in (ContractType.full_time, ContractType.part_time)
    ]
    expected_minus = 0
    for employee in permanent:
        target = weekly_target_minutes(employee, absences, WEEK_START)
        assert target is not None
        expected_minus += target

    assert (
        minus_minutes(rota, config=config, employees=employees, absences=absences, events=[])
        == expected_minus
    )
    assert plus_minutes(rota, config=config, employees=employees, absences=absences, events=[]) == 0
    assert (
        weekend_evening_spread(
            rota, config=config, employees=employees, absences=absences, events=[]
        )
        == 0
    )


# --- full run of the committed case file (module-scoped, run once) ----------


@pytest.fixture(scope="module")
def ev2_report() -> Ev2Report:
    cases = load_ev1_cases(CASES_PATH)
    return run_ev2(cases, repo_root=REPO_ROOT)


def test_full_run_passes(ev2_report: Ev2Report) -> None:
    assert ev2_report.passed
    assert len(ev2_report.cases) == 12


def test_full_run_baseline_values_match_the_prototype_table(ev2_report: Ev2Report) -> None:
    for case in ev2_report.cases:
        key = (case.config, case.scope_id, case.iso_week)
        expected_minus, expected_spread, expected_external, expected_plus = _EXPECTED_BASELINE[key]
        assert case.baseline_minus_min == expected_minus
        assert case.baseline_spread == expected_spread
        assert case.baseline_external_slots == expected_external
        assert case.baseline_plus_min == expected_plus


def test_full_run_solver_spread_equals_solver_sg3(ev2_report: Ev2Report) -> None:
    for case in ev2_report.cases:
        assert case.solver_spread == case.solver_sg3


def test_full_run_all_violations_are_zero(ev2_report: Ev2Report) -> None:
    for case in ev2_report.cases:
        assert case.solver_violations == 0
        assert case.baseline_violations == 0


def test_full_run_baseline_totals(ev2_report: Ev2Report) -> None:
    assert ev2_report.baseline_minus_min_total == 38993
    assert ev2_report.baseline_spread_total == 73


# --- build_report -------------------------------------------------------------


def _case(**overrides: object) -> Ev2CaseResult:
    base: dict[str, object] = {
        "config": "single_venue",
        "scope_id": "all",
        "iso_week": 50,
        "solver_status": SolveStatus.optimal,
        "solver_minus_min": 100,
        "baseline_minus_min": 200,
        "solver_spread": 1,
        "baseline_spread": 2,
        "solver_sg3": 1,
        "solver_plus_min": 0,
        "baseline_plus_min": 0,
        "solver_external_slots": 1,
        "baseline_external_slots": 1,
        "solver_violations": 0,
        "baseline_violations": 0,
        "solver_runtime_s": 0.1,
        "baseline_runtime_s": 0.1,
    }
    base.update(overrides)
    return Ev2CaseResult.model_validate(base)


def test_build_report_fails_when_solver_minus_exceeds_baseline_minus() -> None:
    report = build_report([_case(solver_minus_min=300, baseline_minus_min=200)])

    assert not report.solver_never_worse
    assert not report.passed


def test_build_report_fails_when_every_case_ties() -> None:
    report = build_report(
        [_case(solver_minus_min=200, baseline_minus_min=200, solver_spread=2, baseline_spread=2)]
    )

    assert report.solver_never_worse
    assert not report.passed


def test_build_report_fails_when_one_case_has_no_solver_rota() -> None:
    report = build_report(
        [
            _case(),
            _case(
                solver_status=SolveStatus.infeasible,
                solver_minus_min=None,
                solver_spread=None,
                solver_sg3=None,
                solver_plus_min=None,
                solver_external_slots=None,
            ),
        ]
    )

    assert not report.solver_never_worse
    assert not report.passed


# --- run_ev2 with an infeasible solver ---------------------------------------


def test_run_ev2_with_infeasible_solver_leaves_solver_fields_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_result = SolveResult(
        status=SolveStatus.infeasible, rota=None, stage_values={}, runtime_s=0.0
    )
    monkeypatch.setattr(plan_quality, "solve_week", lambda *args, **kwargs: fake_result)

    cases = load_ev1_cases(CASES_PATH)
    single_week_cases = cases.model_copy(
        update={
            "week_count": 1,
            "scopes": [s for s in cases.scopes if s.config == "single_venue"],
        }
    )

    report = run_ev2(single_week_cases, repo_root=REPO_ROOT)

    assert len(report.cases) == 1
    case = report.cases[0]
    assert case.solver_minus_min is None
    assert case.solver_spread is None
    assert case.solver_sg3 is None
    assert case.solver_plus_min is None
    assert case.solver_external_slots is None
    assert case.solver_violations == 0
    assert not report.passed

    markdown = report_markdown(report)
    assert (
        "| single_venue | all | 50 | infeasible | – | 45.6 | – | 6 | – | 12.6 | – | 9 |" in markdown
    )


# --- report_markdown -----------------------------------------------------------


def test_report_markdown_header_and_row() -> None:
    report = build_report([_case()])

    markdown = report_markdown(report)

    assert markdown.startswith("# EV-2 plan quality\n")
    assert "- Rotas compared: 1\n" in markdown
    assert "- Minus hours of permanent staff: solver 1.7 h, baseline 3.3 h\n" in markdown
    assert "- Weekend and evening spread: solver 1, baseline 2\n" in markdown
    assert "- Solver never worse than baseline: yes\n" in markdown
    assert "- Hard-rule violations: solver 0, baseline 0\n" in markdown
    assert "- Result: passed\n" in markdown
    assert (
        "| single_venue | all | 50 | optimal | 1.7 | 3.3 | 1 | 2 | 0.0 | 0.0 | 1 | 1 |" in markdown
    )


# --- main ----------------------------------------------------------------------


def test_main_writes_reports_and_returns_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(REPO_ROOT)
    passing_report = build_report([_case()])
    monkeypatch.setattr(plan_quality, "run_ev2", lambda *args, **kwargs: passing_report)
    out_dir = tmp_path / "out"

    exit_code = main(["--cases", str(CASES_PATH), "--out-dir", str(out_dir)])

    assert exit_code == 0
    report_data = json.loads((out_dir / "ev2.json").read_text())
    assert report_data["passed"] is True
    assert (out_dir / "ev2.md").read_text().startswith("# EV-2 plan quality\n")


def test_main_returns_one_when_not_passed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPO_ROOT)
    failing_report = build_report(
        [_case(solver_minus_min=200, baseline_minus_min=200, solver_spread=2, baseline_spread=2)]
    )
    monkeypatch.setattr(plan_quality, "run_ev2", lambda *args, **kwargs: failing_report)

    exit_code = main(["--cases", str(CASES_PATH), "--out-dir", str(tmp_path / "out")])

    assert exit_code == 1


def test_main_returns_two_for_a_missing_case_file(tmp_path: Path) -> None:
    exit_code = main(
        ["--cases", str(tmp_path / "missing.yaml"), "--out-dir", str(tmp_path / "out")]
    )

    assert exit_code == 2
