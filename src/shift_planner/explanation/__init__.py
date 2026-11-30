"""Explanations of rotas and infeasibility cores from planning data, the solver's
eligibility filter and the independent checker (S-3, S-4, D-37)."""

from __future__ import annotations

from shift_planner.explanation.rota import (
    EXTERNAL_LABEL,
    ConflictDetail,
    EmployeeExplanation,
    PersonCheck,
    RotaExplainer,
    RuleReason,
    ShiftExplanation,
    ShiftLine,
    WishCheck,
    conflict_details,
    shift_line,
)

__all__ = [
    "EXTERNAL_LABEL",
    "ConflictDetail",
    "EmployeeExplanation",
    "PersonCheck",
    "RotaExplainer",
    "RuleReason",
    "ShiftExplanation",
    "ShiftLine",
    "WishCheck",
    "conflict_details",
    "shift_line",
]
