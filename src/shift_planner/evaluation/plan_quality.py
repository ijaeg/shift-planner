"""EV-2 plan quality (spec §10, D-39).

Compares the CP-SAT solver with the greedy baseline (FR-9) on the first
rotas of the EV-1 test weeks (`evals/cases/ev1.yaml`), each week planned on
its own, no re-plan. No model is involved.

Run with::

    uv run python -m shift_planner.evaluation.plan_quality
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from datetime import time as time_of_day
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from shift_planner.baseline import plan_greedy
from shift_planner.checker import check_rota
from shift_planner.checker.working_time import working_minutes
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.models import Area
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus, ShiftInstance
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, ContractType, Employee
from shift_planner.evaluation.rule_compliance import (
    Ev1Cases,
    Ev1Error,
    _week_events,
    load_ev1_cases,
)
from shift_planner.observability import configure_logging
from shift_planner.solver import solve_week, weekly_target_minutes
from shift_planner.solver.solve import SolveStatus

_EVENING_THRESHOLD = time_of_day(20, 0)
_ELIGIBILITY_RULE_IDS = {"HR-2", "HR-3", "HR-4", "HR-6", "HR-10"}


def is_weekend_or_evening(shift: ShiftInstance) -> bool:
    """SG-3 definition: a weekend shift, or one ending after 20:00 (own implementation)."""
    if shift.on_date.weekday() >= 5:
        return True
    if shift.ends_at.date() > shift.on_date:
        return True
    return shift.ends_at.time() > _EVENING_THRESHOLD


def minus_minutes(
    rota: Rota,
    *,
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
) -> int:
    scope = next(s for s in config.planning_scopes if s.id == rota.scope_id)
    shifts_by_id = {
        shift.id: shift
        for shift in build_shift_instances(config, rota.scope_id, rota.week_start, events)
    }
    permanent = [
        e
        for e in employees
        if e.area in scope.areas
        and e.contract_type in (ContractType.full_time, ContractType.part_time)
    ]

    worked: dict[str, int] = defaultdict(int)
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        shift = shifts_by_id.get(assignment.shift_id)
        if shift is None:
            continue
        worked[assignment.employee_id] += working_minutes(shift, config.labour_law)

    total = 0
    for employee in permanent:
        target = weekly_target_minutes(employee, absences, rota.week_start)
        assert target is not None
        total += max(0, target - worked.get(employee.id, 0))
    return total


def plus_minutes(
    rota: Rota,
    *,
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
) -> int:
    scope = next(s for s in config.planning_scopes if s.id == rota.scope_id)
    shifts_by_id = {
        shift.id: shift
        for shift in build_shift_instances(config, rota.scope_id, rota.week_start, events)
    }
    permanent = [
        e
        for e in employees
        if e.area in scope.areas
        and e.contract_type in (ContractType.full_time, ContractType.part_time)
    ]

    worked: dict[str, int] = defaultdict(int)
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        shift = shifts_by_id.get(assignment.shift_id)
        if shift is None:
            continue
        worked[assignment.employee_id] += working_minutes(shift, config.labour_law)

    total = 0
    for employee in permanent:
        target = weekly_target_minutes(employee, absences, rota.week_start)
        assert target is not None
        total += max(0, worked.get(employee.id, 0) - target)
    return total


def weekend_evening_spread(
    rota: Rota,
    *,
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    manager_rules: list[ManagerRule] | None = None,
) -> int:
    scope = next(s for s in config.planning_scopes if s.id == rota.scope_id)
    shifts = build_shift_instances(config, rota.scope_id, rota.week_start, events)
    shifts_by_id = {shift.id: shift for shift in shifts}
    scope_employees = [e for e in employees if e.area in scope.areas]

    assignment_counts: dict[str, int] = {e.id: 0 for e in scope_employees}
    for assignment in rota.assignments:
        if assignment.employee_id not in assignment_counts:
            continue
        shift = shifts_by_id.get(assignment.shift_id)
        if shift is not None and is_weekend_or_evening(shift):
            assignment_counts[assignment.employee_id] += 1

    groups: dict[tuple[Area, ContractType], list[Employee]] = defaultdict(list)
    for employee in scope_employees:
        eligible = False
        for shift in shifts:
            if shift.area != employee.area or not is_weekend_or_evening(shift):
                continue
            trial = Rota(
                scope_id=rota.scope_id,
                week_start=rota.week_start,
                assignments=[Assignment(shift_id=shift.id, employee_id=employee.id)],
                status=RotaStatus.proposed,
                version=1,
            )
            violations = check_rota(
                trial,
                config=config,
                employees=employees,
                absences=absences,
                events=events,
                previous_work_end=None,
                manager_rules=manager_rules,
            )
            if not any(v.rule_id in _ELIGIBILITY_RULE_IDS for v in violations):
                eligible = True
                break
        if eligible:
            groups[(employee.area, employee.contract_type)].append(employee)

    total = 0
    for members in groups.values():
        counts = [assignment_counts[employee.id] for employee in members]
        total += max(counts) - min(counts)
    return total


class Ev2CaseResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    config: str
    scope_id: str
    iso_week: int
    solver_status: SolveStatus
    solver_minus_min: int | None
    baseline_minus_min: int
    solver_spread: int | None
    baseline_spread: int
    solver_sg3: int | None
    solver_plus_min: int | None
    baseline_plus_min: int
    solver_external_slots: int | None
    baseline_external_slots: int
    solver_violations: int
    baseline_violations: int
    solver_runtime_s: float
    baseline_runtime_s: float


class Ev2Report(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cases: list[Ev2CaseResult]
    solver_minus_min_total: int
    baseline_minus_min_total: int
    solver_spread_total: int
    baseline_spread_total: int
    solver_never_worse: bool
    passed: bool


def _external_slots(rota: Rota) -> int:
    return sum(1 for assignment in rota.assignments if assignment.employee_id is None)


def _run_case(
    scope_config: str,
    scope_id: str,
    week_start: date,
    *,
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
    time_limit_s: float,
    num_workers: int,
    random_seed: int,
) -> Ev2CaseResult:
    iso_week = week_start.isocalendar().week

    solve_result = solve_week(
        config,
        scope_id,
        week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=None,
        time_limit_s=time_limit_s,
        num_workers=num_workers,
        random_seed=random_seed,
    )

    baseline_start = time.monotonic()
    baseline_rota = plan_greedy(
        config,
        scope_id,
        week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=None,
    )
    baseline_runtime_s = time.monotonic() - baseline_start

    baseline_violations = check_rota(
        baseline_rota,
        config=config,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=None,
    )
    baseline_minus = minus_minutes(
        baseline_rota, config=config, employees=employees, absences=absences, events=events
    )
    baseline_plus = plus_minutes(
        baseline_rota, config=config, employees=employees, absences=absences, events=events
    )
    baseline_spread = weekend_evening_spread(
        baseline_rota, config=config, employees=employees, absences=absences, events=events
    )

    if solve_result.rota is None:
        solver_minus = None
        solver_plus = None
        solver_spread = None
        solver_sg3 = None
        solver_external = None
        solver_violation_count = 0
    else:
        solver_rota = solve_result.rota
        solver_violations = check_rota(
            solver_rota,
            config=config,
            employees=employees,
            absences=absences,
            events=events,
            previous_work_end=None,
        )
        solver_violation_count = len(solver_violations)
        solver_minus = minus_minutes(
            solver_rota, config=config, employees=employees, absences=absences, events=events
        )
        solver_plus = plus_minutes(
            solver_rota, config=config, employees=employees, absences=absences, events=events
        )
        solver_spread = weekend_evening_spread(
            solver_rota, config=config, employees=employees, absences=absences, events=events
        )
        solver_sg3 = solve_result.stage_values.get("sg3")
        solver_external = _external_slots(solver_rota)

    return Ev2CaseResult(
        config=scope_config,
        scope_id=scope_id,
        iso_week=iso_week,
        solver_status=solve_result.status,
        solver_minus_min=solver_minus,
        baseline_minus_min=baseline_minus,
        solver_spread=solver_spread,
        baseline_spread=baseline_spread,
        solver_sg3=solver_sg3,
        solver_plus_min=solver_plus,
        baseline_plus_min=baseline_plus,
        solver_external_slots=solver_external,
        baseline_external_slots=_external_slots(baseline_rota),
        solver_violations=solver_violation_count,
        baseline_violations=len(baseline_violations),
        solver_runtime_s=round(solve_result.runtime_s, 2),
        baseline_runtime_s=round(baseline_runtime_s, 2),
    )


def run_ev2(
    cases: Ev1Cases,
    *,
    repo_root: Path,
    time_limit_s: float = 30.0,
    num_workers: int = 8,
    random_seed: int = 0,
) -> Ev2Report:
    results: list[Ev2CaseResult] = []
    first_week_start = date.fromisocalendar(cases.first_week.iso_year, cases.first_week.iso_week, 1)

    for scope in cases.scopes:
        config = load_config(repo_root / "config" / f"{scope.config}.yaml")
        data_dir = repo_root / "data" / "generated" / scope.config / cases.split
        employees = FileEmployeeSource(data_dir / "employees.json").list_employees()
        absence_source = FileAbsenceSource(data_dir / "absences.json")
        templates = cases.events.get(scope.config, [])

        for week_index in range(cases.week_count):
            week_start = first_week_start + timedelta(weeks=week_index)
            week_end = week_start + timedelta(days=6)

            events = _week_events(templates, week_start)
            absences = absence_source.list_absences(week_start, week_end)

            results.append(
                _run_case(
                    scope.config,
                    scope.scope_id,
                    week_start,
                    config=config,
                    employees=employees,
                    absences=absences,
                    events=events,
                    time_limit_s=time_limit_s,
                    num_workers=num_workers,
                    random_seed=random_seed,
                )
            )

    return build_report(results)


def build_report(cases: list[Ev2CaseResult]) -> Ev2Report:
    solver_minus_total = sum(c.solver_minus_min for c in cases if c.solver_minus_min is not None)
    baseline_minus_total = sum(c.baseline_minus_min for c in cases)
    solver_spread_total = sum(c.solver_spread for c in cases if c.solver_spread is not None)
    baseline_spread_total = sum(c.baseline_spread for c in cases)

    solver_never_worse = all(
        c.solver_minus_min is not None
        and c.solver_spread is not None
        and c.solver_minus_min <= c.baseline_minus_min
        and c.solver_spread <= c.baseline_spread
        for c in cases
    )

    passed = (
        bool(cases)
        and all(c.solver_status in (SolveStatus.optimal, SolveStatus.feasible) for c in cases)
        and all(c.solver_violations == 0 and c.baseline_violations == 0 for c in cases)
        and solver_never_worse
        and solver_minus_total < baseline_minus_total
        and solver_spread_total < baseline_spread_total
    )

    return Ev2Report(
        cases=cases,
        solver_minus_min_total=solver_minus_total,
        baseline_minus_min_total=baseline_minus_total,
        solver_spread_total=solver_spread_total,
        baseline_spread_total=baseline_spread_total,
        solver_never_worse=solver_never_worse,
        passed=passed,
    )


def _hours(minutes: int | None) -> str:
    return "–" if minutes is None else f"{minutes / 60:.1f}"


def _cell(value: int | None) -> str:
    return "–" if value is None else str(value)


def report_markdown(report: Ev2Report) -> str:
    total_solver_violations = sum(c.solver_violations for c in report.cases)
    total_baseline_violations = sum(c.baseline_violations for c in report.cases)
    lines = [
        "# EV-2 plan quality",
        "",
        f"- Rotas compared: {len(report.cases)}",
        f"- Minus hours of permanent staff: solver {report.solver_minus_min_total / 60:.1f} h, "
        f"baseline {report.baseline_minus_min_total / 60:.1f} h",
        f"- Weekend and evening spread: solver {report.solver_spread_total}, "
        f"baseline {report.baseline_spread_total}",
        f"- Solver never worse than baseline: {'yes' if report.solver_never_worse else 'no'}",
        f"- Hard-rule violations: solver {total_solver_violations}, "
        f"baseline {total_baseline_violations}",
        f"- Result: {'passed' if report.passed else 'failed'}",
        "",
        "| Config | Scope | Week | Status | Minus h solver | Minus h baseline | Spread solver | "
        "Spread baseline | Plus h solver | Plus h baseline | External solver | External baseline |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for case in report.cases:
        lines.append(
            f"| {case.config} | {case.scope_id} | {case.iso_week} | {case.solver_status} | "
            f"{_hours(case.solver_minus_min)} | {_hours(case.baseline_minus_min)} | "
            f"{_cell(case.solver_spread)} | {_cell(case.baseline_spread)} | "
            f"{_hours(case.solver_plus_min)} | {_hours(case.baseline_plus_min)} | "
            f"{_cell(case.solver_external_slots)} | {_cell(case.baseline_external_slots)} |"
        )
    return "\n".join(lines) + "\n"


def write_report(report: Ev2Report, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ev2.json").write_text(report.model_dump_json(indent=2) + "\n")
    (out_dir / "ev2.md").write_text(report_markdown(report))


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(description="EV-2 plan quality evaluation (spec §10, D-39)")
    parser.add_argument("--cases", type=Path, default=Path("evals/cases/ev1.yaml"))
    parser.add_argument("--out-dir", type=Path, default=Path("evals/results"))
    args = parser.parse_args(argv)

    repo_root = Path.cwd()

    try:
        cases = load_ev1_cases(args.cases)
        report = run_ev2(cases, repo_root=repo_root)
    except Ev1Error as exc:
        print(str(exc), file=sys.stderr)
        return 2

    write_report(report, args.out_dir)
    print(report_markdown(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "Ev2CaseResult",
    "Ev2Report",
    "build_report",
    "is_weekend_or_evening",
    "main",
    "minus_minutes",
    "plus_minutes",
    "report_markdown",
    "run_ev2",
    "weekend_evening_spread",
    "write_report",
]
