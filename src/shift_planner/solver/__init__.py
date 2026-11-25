"""CP-SAT solver: hard rules HR-1 to HR-9, HR-11, staged SG-1/SG-2 (FR-6, D-19)."""

from __future__ import annotations

from shift_planner.solver.model import weekly_target_minutes
from shift_planner.solver.solve import SolveResult, SolveStatus, solve_week

__all__ = [
    "SolveResult",
    "SolveStatus",
    "solve_week",
    "weekly_target_minutes",
]
