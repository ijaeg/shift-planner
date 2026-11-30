"""One proposal function shared by the developer plan/replan actions and the agent's
solve_week tool (FR-3, FR-22, D-24, D-25, D-26).

Moved from ui/app.py's _plan_week/_replan_week without duplicating their logic: a week
without a published version is solved fresh, a week with one is re-planned with as few
changes as possible.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict

from shift_planner.agent.pending import PendingChange, PendingChangeKind
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.week_inputs import WeekInputs
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Assignment
from shift_planner.solver.replan import ShiftChange, replan_week
from shift_planner.solver.solve import SolveResult, solve_week
from shift_planner.store import RotaStore


class ProposalResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    pending: PendingChange | None
    solve_result: SolveResult


def propose_week(
    config: PlanningConfig,
    scope_id: str,
    week_start: date,
    *,
    inputs: WeekInputs,
    rota_store: RotaStore,
    time_limit_s: float,
    num_workers: int,
    random_seed: int,
    accepted_assignments: list[Assignment] | None = None,
) -> ProposalResult:
    published = rota_store.latest(scope_id, week_start)
    previous_work_end = inputs.previous_work_end or None

    if published is None and accepted_assignments:
        raise PlanningDataError("accepted substitutes need a published rota for this week (AC-2.4)")

    if published is None:
        base_version = None
        changes: list[ShiftChange] = []
        solve_result = solve_week(
            config,
            scope_id,
            week_start,
            employees=inputs.employees,
            absences=inputs.absences,
            events=inputs.events,
            previous_work_end=previous_work_end,
            manager_rules=inputs.manager_rules,
            time_limit_s=time_limit_s,
            num_workers=num_workers,
            random_seed=random_seed,
        )
        if solve_result.rota is not None:
            version = rota_store.next_version(scope_id, week_start)
            rota = solve_result.rota.model_copy(update={"version": version})
            solve_result = solve_result.model_copy(update={"rota": rota})
    else:
        base_version = published.version
        replan_result = replan_week(
            config,
            published,
            employees=inputs.employees,
            absences=inputs.absences,
            events=inputs.events,
            previous_work_end=previous_work_end,
            accepted_assignments=accepted_assignments,
            manager_rules=inputs.manager_rules,
            time_limit_s=time_limit_s,
            num_workers=num_workers,
            random_seed=random_seed,
        )
        solve_result = replan_result.solve_result
        changes = replan_result.changes

    if solve_result.rota is None:
        return ProposalResult(pending=None, solve_result=solve_result)

    shifts = build_shift_instances(config, scope_id, week_start, inputs.events)
    pending = PendingChange(
        kind=PendingChangeKind.rota_proposal,
        rota=solve_result.rota,
        solve_status=solve_result.status,
        shifts=shifts,
        base_version=base_version,
        changes=changes,
    )
    return ProposalResult(pending=pending, solve_result=solve_result)


__all__ = [
    "ProposalResult",
    "propose_week",
]
