"""CP-SAT solver: hard rules HR-1 to HR-11, staged SG-1 to SG-5, fixed
assignments, the FR-7 infeasibility core, re-planning with locked shifts
and substitute candidates (FR-6, FR-7, FR-22, AC-2.2, D-19, D-20, D-21,
D-32, D-35)."""

from __future__ import annotations

from shift_planner.solver.model import weekly_target_minutes
from shift_planner.solver.replan import ReplanResult, ShiftChange, replan_week
from shift_planner.solver.solve import SolveResult, SolveStatus, solve_week
from shift_planner.solver.substitutes import (
    SubstituteCandidate,
    SubstituteGroup,
    SubstituteResult,
    find_substitutes,
)

__all__ = [
    "ReplanResult",
    "ShiftChange",
    "SolveResult",
    "SolveStatus",
    "SubstituteCandidate",
    "SubstituteGroup",
    "SubstituteResult",
    "find_substitutes",
    "replan_week",
    "solve_week",
    "weekly_target_minutes",
]
