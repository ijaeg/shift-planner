"""EV-1 rule compliance (spec §10, D-30).

Plans the test weeks of every configured scope in order, using a temporary
rota store: per week a first rota with the fixed events of the case file,
then a re-plan after one extra absence. The independent checker checks every
rota (target: 0 violations), and two deliberately broken rotas per week
(a dropped slot, a published rota checked against a new absence) measure
that the checker finds violations (target: 100 % detection). No model is
involved.

Run with::

    uv run python -m shift_planner.evaluation.rule_compliance
"""

from __future__ import annotations

import argparse
import functools
import sys
import tempfile
from collections.abc import Sequence
from datetime import date, time, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from shift_planner.checker import Violation, check_rota
from shift_planner.config.loader import load_config
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.models import _parse_hhmm
from shift_planner.domain.planning import Event, Rota
from shift_planner.domain.staff import Absence, AbsenceKind
from shift_planner.observability import configure_logging
from shift_planner.solver import replan_week, solve_week
from shift_planner.solver.solve import SolveStatus
from shift_planner.store import RotaStore


class Ev1Week(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    iso_year: int
    iso_week: int


class Ev1Scope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    config: str
    scope_id: str


class Ev1EventTemplate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    venue_id: str
    iso_weekday: int = Field(ge=1, le=7)
    start: time
    end: time
    guests: int
    kind: str

    @field_validator("start", "end", mode="before")
    @classmethod
    def _parse_times(cls, value: Any) -> Any:
        return _parse_hhmm(value)


class Ev1Cases(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    split: str
    first_week: Ev1Week
    week_count: int = Field(ge=1)
    scopes: list[Ev1Scope]
    events: dict[str, list[Ev1EventTemplate]] = Field(default_factory=dict)


class Ev1CaseKind(StrEnum):
    plan = "plan"
    replan = "replan"


class Ev1ControlKind(StrEnum):
    stale_after_absence = "stale_after_absence"
    dropped_slot = "dropped_slot"


EXPECTED_CONTROL_RULE: dict[Ev1ControlKind, str] = {
    Ev1ControlKind.stale_after_absence: "HR-3",
    Ev1ControlKind.dropped_slot: "HR-1",
}


class Ev1CaseResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    config: str
    scope_id: str
    iso_week: int
    kind: Ev1CaseKind
    status: SolveStatus
    slots: int
    external_slots: int
    violations: int
    violation_rule_ids: list[str]
    absent_employee_id: str | None = None
    changed_shifts: int | None = None
    runtime_s: float


class Ev1ControlResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    config: str
    scope_id: str
    iso_week: int
    control: Ev1ControlKind
    expected_rule_id: str
    found_rule_ids: list[str]
    detected: bool


class Ev1Report(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cases: list[Ev1CaseResult]
    controls: list[Ev1ControlResult]
    total_violations: int
    detection_rate: float
    passed: bool


class Ev1Error(Exception):
    """Raised when the EV-1 case file is missing, invalid, or fails validation."""


def load_ev1_cases(path: Path) -> Ev1Cases:
    try:
        raw_text = path.read_text()
    except OSError as exc:
        raise Ev1Error(f"could not read EV-1 cases {path}: {exc}") from exc

    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise Ev1Error(f"could not read EV-1 cases {path}: {exc}") from exc

    try:
        return Ev1Cases.model_validate(data)
    except ValidationError as exc:
        raise Ev1Error(f"invalid EV-1 cases {path}: {exc}") from exc


def _week_events(templates: list[Ev1EventTemplate], week_start: date) -> list[Event]:
    events: list[Event] = []
    for template in templates:
        on_date = week_start + timedelta(days=template.iso_weekday - 1)
        events.append(
            Event(
                id=f"ev1-{template.venue_id}-{on_date.isoformat()}",
                venue_id=template.venue_id,
                on_date=on_date,
                start=template.start,
                end=template.end,
                guests=template.guests,
                kind=template.kind,
            )
        )
    return events


def _first_absent_employee(rota: Rota, shift_dates: dict[str, date], on_date: date) -> str | None:
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        if shift_dates.get(assignment.shift_id) == on_date:
            return assignment.employee_id
    return None


def _violation_rule_ids(violations: list[Violation]) -> list[str]:
    distinct = {violation.rule_id for violation in violations}
    return sorted(distinct, key=lambda rule_id: int(rule_id.rpartition("-")[2]))


def _case_result(
    scope: Ev1Scope,
    iso_week: int,
    kind: Ev1CaseKind,
    status: SolveStatus,
    rota: Rota | None,
    violations: list[Violation],
    runtime_s: float,
    *,
    absent_employee_id: str | None = None,
    changed_shifts: int | None = None,
) -> Ev1CaseResult:
    assignments = rota.assignments if rota is not None else []
    return Ev1CaseResult(
        config=scope.config,
        scope_id=scope.scope_id,
        iso_week=iso_week,
        kind=kind,
        status=status,
        slots=len(assignments),
        external_slots=sum(1 for a in assignments if a.employee_id is None),
        violations=len(violations),
        violation_rule_ids=_violation_rule_ids(violations),
        absent_employee_id=absent_employee_id,
        changed_shifts=changed_shifts,
        runtime_s=round(runtime_s, 2),
    )


def _control_result(
    scope: Ev1Scope,
    iso_week: int,
    control: Ev1ControlKind,
    violations: list[Violation],
) -> Ev1ControlResult:
    expected_rule_id = EXPECTED_CONTROL_RULE[control]
    found_rule_ids = _violation_rule_ids(violations)
    return Ev1ControlResult(
        config=scope.config,
        scope_id=scope.scope_id,
        iso_week=iso_week,
        control=control,
        expected_rule_id=expected_rule_id,
        found_rule_ids=found_rule_ids,
        detected=expected_rule_id in found_rule_ids,
    )


def _run_scope(
    scope: Ev1Scope,
    cases: Ev1Cases,
    *,
    repo_root: Path,
    time_limit_s: float,
    num_workers: int,
    random_seed: int,
) -> tuple[list[Ev1CaseResult], list[Ev1ControlResult]]:
    config = load_config(repo_root / "config" / f"{scope.config}.yaml")
    data_dir = repo_root / "data" / "generated" / scope.config / cases.split
    employees = FileEmployeeSource(data_dir / "employees.json").list_employees()
    absence_source = FileAbsenceSource(data_dir / "absences.json")
    templates = cases.events.get(scope.config, [])

    case_results: list[Ev1CaseResult] = []
    control_results: list[Ev1ControlResult] = []

    first_week_start = date.fromisocalendar(cases.first_week.iso_year, cases.first_week.iso_week, 1)

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = RotaStore(Path(tmp_dir) / "ev1.db")

        for week_index in range(cases.week_count):
            week_start = first_week_start + timedelta(weeks=week_index)
            week_end = week_start + timedelta(days=6)
            iso_week = week_start.isocalendar().week

            events = _week_events(templates, week_start)
            absences = absence_source.list_absences(week_start, week_end)
            previous_work_end = store.previous_work_end(scope.scope_id, week_start) or None

            checker = functools.partial(
                check_rota,
                config=config,
                employees=employees,
                events=events,
                previous_work_end=previous_work_end,
            )

            solve_result = solve_week(
                config,
                scope.scope_id,
                week_start,
                employees=employees,
                absences=absences,
                events=events,
                previous_work_end=previous_work_end,
                time_limit_s=time_limit_s,
                num_workers=num_workers,
                random_seed=random_seed,
            )

            if solve_result.rota is None:
                case_results.append(
                    _case_result(
                        scope,
                        iso_week,
                        Ev1CaseKind.plan,
                        solve_result.status,
                        None,
                        [],
                        solve_result.runtime_s,
                    )
                )
                continue

            version1 = solve_result.rota.model_copy(update={"version": 1})
            plan_violations = checker(version1, absences=absences)
            case_results.append(
                _case_result(
                    scope,
                    iso_week,
                    Ev1CaseKind.plan,
                    solve_result.status,
                    version1,
                    plan_violations,
                    solve_result.runtime_s,
                )
            )
            if plan_violations:
                continue

            dropped = version1.model_copy(update={"assignments": version1.assignments[1:]})
            dropped_violations = checker(dropped, absences=absences)
            control_results.append(
                _control_result(scope, iso_week, Ev1ControlKind.dropped_slot, dropped_violations)
            )

            published = store.publish(
                version1,
                config=config,
                employees=employees,
                absences=absences,
                events=events,
            )

            shift_dates = {
                shift.id: shift.on_date for shift in store.shifts(scope.scope_id, week_start)
            }
            wednesday = week_start + timedelta(days=2)
            absent_id = _first_absent_employee(published, shift_dates, wednesday)
            if absent_id is None:
                continue

            new_absences = [
                *absences,
                Absence(
                    employee_id=absent_id,
                    start_date=wednesday,
                    end_date=wednesday,
                    kind=AbsenceKind.unavailable,
                ),
            ]

            stale_violations = checker(published, absences=new_absences)
            control_results.append(
                _control_result(
                    scope, iso_week, Ev1ControlKind.stale_after_absence, stale_violations
                )
            )

            replan = replan_week(
                config,
                published,
                employees=employees,
                absences=new_absences,
                events=events,
                previous_work_end=previous_work_end,
                time_limit_s=time_limit_s,
                num_workers=num_workers,
                random_seed=random_seed,
            )

            replan_rota = replan.solve_result.rota
            replan_violations = checker(replan_rota, absences=new_absences) if replan_rota else []
            case_results.append(
                _case_result(
                    scope,
                    iso_week,
                    Ev1CaseKind.replan,
                    replan.solve_result.status,
                    replan_rota,
                    replan_violations,
                    replan.solve_result.runtime_s,
                    absent_employee_id=absent_id,
                    changed_shifts=len(replan.changes),
                )
            )

            if replan_rota is not None and not replan_violations:
                store.publish(
                    replan_rota,
                    config=config,
                    employees=employees,
                    absences=new_absences,
                    events=events,
                )

    return case_results, control_results


def run_ev1(
    cases: Ev1Cases,
    *,
    repo_root: Path,
    time_limit_s: float = 30.0,
    num_workers: int = 8,
    random_seed: int = 0,
) -> Ev1Report:
    all_cases: list[Ev1CaseResult] = []
    all_controls: list[Ev1ControlResult] = []
    for scope in cases.scopes:
        case_results, control_results = _run_scope(
            scope,
            cases,
            repo_root=repo_root,
            time_limit_s=time_limit_s,
            num_workers=num_workers,
            random_seed=random_seed,
        )
        all_cases.extend(case_results)
        all_controls.extend(control_results)
    return build_report(all_cases, all_controls)


def build_report(cases: list[Ev1CaseResult], controls: list[Ev1ControlResult]) -> Ev1Report:
    total_violations = sum(case.violations for case in cases)
    detection_rate = (
        sum(1 for control in controls if control.detected) / len(controls) if controls else 0.0
    )
    passed = (
        bool(cases)
        and all(case.status in (SolveStatus.optimal, SolveStatus.feasible) for case in cases)
        and total_violations == 0
        and detection_rate == 1.0
    )
    return Ev1Report(
        cases=cases,
        controls=controls,
        total_violations=total_violations,
        detection_rate=detection_rate,
        passed=passed,
    )


def report_markdown(report: Ev1Report) -> str:
    detected = sum(1 for control in report.controls if control.detected)
    lines = [
        "# EV-1 rule compliance",
        "",
        f"- Rotas checked: {len(report.cases)}",
        f"- Hard-rule violations: {report.total_violations} (target 0)",
        f"- Broken rotas detected: {detected} of {len(report.controls)} "
        f"({report.detection_rate:.0%}, target 100%)",
        f"- Result: {'passed' if report.passed else 'failed'}",
        "",
        "| Config | Scope | Week | Case | Status | Slots | External | Violations |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for case in report.cases:
        if case.violation_rule_ids:
            violations_cell = f"{case.violations} ({', '.join(case.violation_rule_ids)})"
        else:
            violations_cell = str(case.violations)
        lines.append(
            f"| {case.config} | {case.scope_id} | {case.iso_week} | {case.kind} | "
            f"{case.status} | {case.slots} | {case.external_slots} | {violations_cell} |"
        )
    return "\n".join(lines) + "\n"


def write_report(report: Ev1Report, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ev1.json").write_text(report.model_dump_json(indent=2) + "\n")
    (out_dir / "ev1.md").write_text(report_markdown(report))


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(description="EV-1 rule compliance evaluation (spec §10, D-30)")
    parser.add_argument("--cases", type=Path, default=Path("evals/cases/ev1.yaml"))
    parser.add_argument("--out-dir", type=Path, default=Path("evals/results"))
    args = parser.parse_args(argv)

    repo_root = Path.cwd()

    try:
        cases = load_ev1_cases(args.cases)
        report = run_ev1(cases, repo_root=repo_root)
    except Ev1Error as exc:
        print(str(exc), file=sys.stderr)
        return 2

    write_report(report, args.out_dir)
    print(report_markdown(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "EXPECTED_CONTROL_RULE",
    "Ev1CaseKind",
    "Ev1CaseResult",
    "Ev1Cases",
    "Ev1ControlKind",
    "Ev1ControlResult",
    "Ev1Error",
    "Ev1EventTemplate",
    "Ev1Report",
    "Ev1Scope",
    "Ev1Week",
    "build_report",
    "load_ev1_cases",
    "main",
    "report_markdown",
    "run_ev1",
    "write_report",
]
