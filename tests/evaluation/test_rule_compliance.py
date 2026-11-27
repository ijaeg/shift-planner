from __future__ import annotations

import json
from datetime import date, time
from pathlib import Path

import pytest

from shift_planner.checker.violations import Violation
from shift_planner.domain.planning import Assignment, Rota, RotaStatus
from shift_planner.evaluation import rule_compliance
from shift_planner.evaluation.rule_compliance import (
    Ev1CaseKind,
    Ev1CaseResult,
    Ev1Cases,
    Ev1ControlKind,
    Ev1Error,
    Ev1Week,
    _first_absent_employee,
    _week_events,
    build_report,
    load_ev1_cases,
    main,
    report_markdown,
    run_ev1,
)
from shift_planner.solver.replan import ReplanResult
from shift_planner.solver.solve import SolveResult, SolveStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_PATH = REPO_ROOT / "evals" / "cases" / "ev1.yaml"

_MINIMAL_CASES_YAML = (
    "split: test\n"
    "first_week: {{iso_year: 2026, iso_week: 50}}\n"
    "week_count: {week_count}\n"
    "scopes: [{{config: single_venue, scope_id: all}}]\n"
)


def _cases(week_count: int, **overrides: object) -> Ev1Cases:
    base: dict[str, object] = {
        "split": "test",
        "first_week": {"iso_year": 2026, "iso_week": 50},
        "week_count": week_count,
        "scopes": [{"config": "single_venue", "scope_id": "all"}],
        "events": {},
    }
    base.update(overrides)
    return Ev1Cases.model_validate(base)


def test_load_ev1_cases_loads_the_case_file() -> None:
    cases = load_ev1_cases(CASES_PATH)

    assert cases.split == "test"
    assert cases.first_week == Ev1Week(iso_year=2026, iso_week=50)
    assert cases.week_count == 4
    assert [(s.config, s.scope_id) for s in cases.scopes] == [
        ("three_venues", "service"),
        ("three_venues", "kitchen"),
        ("single_venue", "all"),
    ]
    assert [t.kind for t in cases.events["three_venues"]] == ["wedding", "restaurant_party"]
    assert [t.kind for t in cases.events["single_venue"]] == ["birthday"]


def test_week_events_places_the_template_on_the_right_date() -> None:
    cases = load_ev1_cases(CASES_PATH)
    wedding = cases.events["three_venues"][0]

    events = _week_events([wedding], date(2026, 12, 7))

    assert len(events) == 1
    event = events[0]
    assert event.id == "ev1-event_venue-2026-12-12"
    assert event.on_date == date(2026, 12, 12)
    assert event.start == time(18, 0)
    assert event.end == time(2, 0)


def test_first_absent_employee_skips_external_slots_and_other_dates() -> None:
    rota = Rota(
        scope_id="all",
        week_start=date(2026, 12, 7),
        assignments=[
            Assignment(shift_id="tue", employee_id="kitchen-02"),
            Assignment(shift_id="wed-1", employee_id=None),
            Assignment(shift_id="wed-2", employee_id="service-07"),
            Assignment(shift_id="wed-3", employee_id="dishwashing-01"),
        ],
        status=RotaStatus.published,
        version=1,
    )
    shift_dates = {
        "tue": date(2026, 12, 8),
        "wed-1": date(2026, 12, 9),
        "wed-2": date(2026, 12, 9),
        "wed-3": date(2026, 12, 9),
    }

    assert _first_absent_employee(rota, shift_dates, date(2026, 12, 9)) == "service-07"
    assert _first_absent_employee(rota, shift_dates, date(2026, 12, 10)) is None


def test_load_ev1_cases_missing_file(tmp_path: Path) -> None:
    with pytest.raises(Ev1Error, match="could not read"):
        load_ev1_cases(tmp_path / "missing.yaml")


def test_load_ev1_cases_invalid_week_count(tmp_path: Path) -> None:
    path = tmp_path / "ev1.yaml"
    path.write_text(_MINIMAL_CASES_YAML.format(week_count=0))

    with pytest.raises(Ev1Error, match="invalid EV-1 cases"):
        load_ev1_cases(path)


def test_load_ev1_cases_invalid_yaml(tmp_path: Path) -> None:
    path = tmp_path / "ev1.yaml"
    path.write_text("split: [unclosed\n")

    with pytest.raises(Ev1Error, match="could not read"):
        load_ev1_cases(path)


def test_full_run_of_the_committed_case_file_passes() -> None:
    cases = load_ev1_cases(CASES_PATH)

    report = run_ev1(cases, repo_root=REPO_ROOT)

    assert report.passed
    assert report.total_violations == 0
    assert report.detection_rate == 1.0
    assert len(report.cases) == 24
    assert len(report.controls) == 24

    expected_slots = {"service": 57, "kitchen": 55, "all": 39}
    for case in report.cases:
        assert case.status in (SolveStatus.optimal, SolveStatus.feasible)
        assert case.slots == expected_slots[case.scope_id]
        assert (case.absent_employee_id is not None) == (case.kind == Ev1CaseKind.replan)

    for control in report.controls:
        assert control.detected
        assert control.expected_rule_id in ("HR-1", "HR-3")


def test_fake_check_rota_violation_stops_the_week(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_check_rota(rota: object, **kwargs: object) -> list[Violation]:
        return [Violation(rule_id="HR-8", message="rest too short")]

    monkeypatch.setattr(rule_compliance, "check_rota", fake_check_rota)

    report = run_ev1(_cases(week_count=1), repo_root=REPO_ROOT)

    assert [(c.kind, c.violations, c.violation_rule_ids) for c in report.cases] == [
        (Ev1CaseKind.plan, 1, ["HR-8"])
    ]
    assert report.controls == []
    assert report.total_violations == 1
    assert not report.passed


def test_fake_infeasible_solve_week_records_no_rota_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_result = SolveResult(
        status=SolveStatus.infeasible, rota=None, stage_values={}, runtime_s=0.0
    )
    monkeypatch.setattr(rule_compliance, "solve_week", lambda *args, **kwargs: fake_result)

    report = run_ev1(_cases(week_count=2), repo_root=REPO_ROOT)

    assert [(c.iso_week, c.status, c.violations) for c in report.cases] == [
        (50, SolveStatus.infeasible, 0),
        (51, SolveStatus.infeasible, 0),
    ]
    assert report.controls == []
    assert not report.passed


def test_fake_infeasible_replan_week_records_the_replan_case(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_solve_result = SolveResult(
        status=SolveStatus.infeasible, rota=None, stage_values={}, runtime_s=0.0
    )
    fake_replan_result = ReplanResult(
        solve_result=fake_solve_result,
        affected_shift_ids=[],
        changes=[],
        affected_employee_ids=[],
    )
    monkeypatch.setattr(rule_compliance, "replan_week", lambda *args, **kwargs: fake_replan_result)

    report = run_ev1(_cases(week_count=1), repo_root=REPO_ROOT)

    assert [(c.kind, c.status) for c in report.cases] == [
        (Ev1CaseKind.plan, SolveStatus.optimal),
        (Ev1CaseKind.replan, SolveStatus.infeasible),
    ]
    assert report.cases[1].changed_shifts == 0
    assert not report.passed


def test_fake_first_absent_employee_none_skips_the_replan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rule_compliance, "_first_absent_employee", lambda *args, **kwargs: None)

    report = run_ev1(_cases(week_count=1), repo_root=REPO_ROOT)

    assert [c.kind for c in report.cases] == [Ev1CaseKind.plan]
    assert [c.control for c in report.controls] == [Ev1ControlKind.dropped_slot]
    assert report.passed


def test_report_markdown_of_a_single_week_run() -> None:
    report = run_ev1(_cases(week_count=1), repo_root=REPO_ROOT)

    markdown = report_markdown(report)

    assert "- Rotas checked: 2\n" in markdown
    assert "- Hard-rule violations: 0 (target 0)\n" in markdown
    assert "- Broken rotas detected: 2 of 2 (100%, target 100%)\n" in markdown
    assert "- Result: passed\n" in markdown
    assert "| single_venue | all | 50 | plan | optimal | 34 |" in markdown


def test_report_markdown_shows_violation_rule_ids_in_parens() -> None:
    case = Ev1CaseResult(
        config="single_venue",
        scope_id="all",
        iso_week=50,
        kind=Ev1CaseKind.plan,
        status=SolveStatus.optimal,
        slots=34,
        external_slots=6,
        violations=2,
        violation_rule_ids=["HR-3", "HR-8"],
        runtime_s=0.1,
    )
    report = build_report([case], [])

    markdown = report_markdown(report)

    assert "| single_venue | all | 50 | plan | optimal | 34 | 6 | 2 (HR-3, HR-8) |" in markdown


def test_main_writes_reports_and_returns_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(REPO_ROOT)
    cases_path = tmp_path / "ev1.yaml"
    cases_path.write_text(_MINIMAL_CASES_YAML.format(week_count=1))
    out_dir = tmp_path / "out"

    exit_code = main(["--cases", str(cases_path), "--out-dir", str(out_dir)])

    assert exit_code == 0
    report_data = json.loads((out_dir / "ev1.json").read_text())
    assert report_data["passed"] is True
    assert (out_dir / "ev1.md").read_text().startswith("# EV-1 rule compliance\n")


def test_main_returns_one_when_not_passed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPO_ROOT)
    fake_result = SolveResult(
        status=SolveStatus.infeasible, rota=None, stage_values={}, runtime_s=0.0
    )
    monkeypatch.setattr(rule_compliance, "solve_week", lambda *args, **kwargs: fake_result)
    cases_path = tmp_path / "ev1.yaml"
    cases_path.write_text(_MINIMAL_CASES_YAML.format(week_count=1))

    exit_code = main(["--cases", str(cases_path), "--out-dir", str(tmp_path / "out")])

    assert exit_code == 1


def test_main_returns_two_for_a_missing_case_file(tmp_path: Path) -> None:
    exit_code = main(
        ["--cases", str(tmp_path / "missing.yaml"), "--out-dir", str(tmp_path / "out")]
    )

    assert exit_code == 2
