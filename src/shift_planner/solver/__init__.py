"""CP-SAT solver: hard rules HR-1 to HR-9, HR-11, staged SG-1 to SG-5, fixed
assignments, the FR-7 infeasibility core and re-planning with locked shifts
(FR-6, FR-7, FR-22, D-19, D-20, D-21)."""

from __future__ import annotations

from shift_planner.solver.model import weekly_target_minutes
from shift_planner.solver.replan import ReplanResult, ShiftChange, replan_week
from shift_planner.solver.solve import SolveResult, SolveStatus, solve_week

__all__ = [
    "ReplanResult",
    "ShiftChange",
    "SolveResult",
    "SolveStatus",
    "replan_week",
    "solve_week",
    "weekly_target_minutes",
]
