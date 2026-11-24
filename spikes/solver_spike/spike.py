"""WP-02 CP-SAT solver spike: entry point.

Run with:  uv run python spikes/solver_spike/spike.py

Two-phase solving (change 1 agreed at Halt 1): phase 1 optimises with 8
workers and every hard-rule group forced on (no assumptions). Phase 2 only
runs if phase 1 comes back INFEASIBLE; it re-solves a pure feasibility
query with the group literals as assumptions and a single worker (CP-SAT
assumptions are not compatible with parallel search) to name the
conflicting rule groups per FR-7.
"""

from __future__ import annotations

from dataclasses import dataclass

import sample_data as sd
from cpsat_model import (
    ALL_GROUPS,
    BuiltModel,
    LaborLawParams,
    ScenarioFixture,
    build_model,
)
from ortools.sat.python import cp_model

TIME_LIMIT_SEC = 30.0


@dataclass
class PhaseResult:
    status_name: str
    wall_time_sec: float
    objective: float | None = None
    components: dict[str, float] | None = None
    num_vars: int | None = None
    num_constraints: int | None = None
    conflicting_groups: list[str] | None = None


@dataclass
class RunResult:
    name: str
    description: str
    phase1: PhaseResult
    phase2: PhaseResult | None


def _status_name(status: int) -> str:
    return {
        cp_model.OPTIMAL: "OPTIMAL",
        cp_model.FEASIBLE: "FEASIBLE",
        cp_model.INFEASIBLE: "INFEASIBLE",
        cp_model.UNKNOWN: "UNKNOWN",
        cp_model.MODEL_INVALID: "MODEL_INVALID",
    }.get(status, str(status))


def _solve_phase1(built: BuiltModel) -> tuple[int, PhaseResult]:
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 8
    solver.parameters.max_time_in_seconds = TIME_LIMIT_SEC
    status = solver.solve(built.model)
    components = None
    objective = None
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        components = {name: solver.value(term) for name, term in built.raw_terms.items()}
        objective = solver.objective_value
    result = PhaseResult(
        status_name=_status_name(status),
        wall_time_sec=solver.wall_time,
        objective=objective,
        components=components,
        num_vars=len(built.model.proto.variables),
        num_constraints=len(built.model.proto.constraints),
    )
    return status, result


def _solve_phase2(built: BuiltModel) -> PhaseResult:
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1  # required for assumptions
    solver.parameters.max_time_in_seconds = TIME_LIMIT_SEC
    status = solver.solve(built.model)
    conflicting: list[str] | None = None
    if status == cp_model.INFEASIBLE:
        index_to_name = {lit.index: name for name, lit in built.group_literals.items()}
        conflicting = [
            index_to_name[idx]
            for idx in solver.sufficient_assumptions_for_infeasibility()
            if idx in index_to_name
        ]
    return PhaseResult(
        status_name=_status_name(status),
        wall_time_sec=solver.wall_time,
        num_vars=len(built.model.proto.variables),
        num_constraints=len(built.model.proto.constraints),
        conflicting_groups=conflicting,
    )


def _run_scenario(
    name: str,
    description: str,
    *,
    include_event: bool,
    rest_min: int,
    r4_fixtures: bool = False,
) -> RunResult:
    employees = sd.build_employees()
    instances = sd.build_instances(include_event=include_event, r4_fixtures=r4_fixtures)
    labor_law = LaborLawParams(
        daily_max_min=sd.DAILY_MAX_MIN,
        rest_min=rest_min,
        split_break_max_min=sd.SPLIT_BREAK_MAX_MIN,
        split_span_max_min=sd.SPLIT_SPAN_MAX_MIN,
    )
    fixtures = (
        [ScenarioFixture(employee_id="SVCLEAD1", instance_id="fixed_sunday_opening")]
        if r4_fixtures
        else []
    )

    built1 = build_model(employees, instances, labor_law, use_assumptions=False, fixtures=fixtures)
    status1, phase1 = _solve_phase1(built1)

    phase2 = None
    if status1 == cp_model.INFEASIBLE:
        # Pure feasibility model: CP-SAT only supports assumption-based
        # infeasibility cores without an objective (see RESULTS.md).
        built2 = build_model(
            employees,
            instances,
            labor_law,
            use_assumptions=True,
            fixtures=fixtures,
            include_objective=False,
        )
        phase2 = _solve_phase2(built2)

    return RunResult(name=name, description=description, phase1=phase1, phase2=phase2)


def _print_table(runs: list[RunResult]) -> None:
    print("\n=== WP-02 solver spike results ===\n")
    for run in runs:
        print(f"--- {run.name}: {run.description} ---")
        p1 = run.phase1
        print(
            f"  phase 1 (8 workers, no assumptions): status={p1.status_name} "
            f"time={p1.wall_time_sec:.3f}s vars={p1.num_vars} constraints={p1.num_constraints}"
        )
        if p1.objective is not None:
            print(f"    weighted objective={p1.objective:.0f}")
            print("    components (raw minutes, unweighted):")
            for comp_name, value in (p1.components or {}).items():
                print(f"      {comp_name}={value:.0f} min")
        if run.phase2 is not None:
            p2 = run.phase2
            print(
                f"  phase 2 (1 worker, assumptions): status={p2.status_name} "
                f"time={p2.wall_time_sec:.3f}s vars={p2.num_vars} constraints={p2.num_constraints}"
            )
            print(f"    conflicting groups: {p2.conflicting_groups}")
        print()


def main() -> None:
    runs = [
        _run_scenario(
            "R1",
            "base week, no event, rest=11h",
            include_event=False,
            rest_min=sd.REST_MIN_DEFAULT,
        ),
        _run_scenario(
            "R2",
            "base week + Saturday event, rest=11h",
            include_event=True,
            rest_min=sd.REST_MIN_DEFAULT,
        ),
        _run_scenario(
            "R3",
            "R2 with shortened rest=10h",
            include_event=True,
            rest_min=sd.REST_MIN_SHORTENED,
        ),
        _run_scenario(
            "R4",
            "R2 + service lead fixed on early Sunday shift, "
            "external disabled for event lead (expected infeasible)",
            include_event=True,
            rest_min=sd.REST_MIN_DEFAULT,
            r4_fixtures=True,
        ),
    ]
    _print_table(runs)
    print("Group literal legend:", ", ".join(ALL_GROUPS))


if __name__ == "__main__":
    main()
