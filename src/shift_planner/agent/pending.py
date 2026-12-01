"""Pending change model: a proposed write held in the session until the manager
confirms or rejects it (FR-3, D-25), and the read access the agent's tools get to
the open proposals (D-37). A rota proposal comes from the solver and carries its
status; a swap comes from the checker alone and has none (D-43).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, model_validator

from shift_planner.domain.planning import Rota, RotaStatus, ShiftInstance
from shift_planner.solver.replan import ShiftChange
from shift_planner.solver.solve import SolveStatus


class PendingChangeKind(StrEnum):
    rota_proposal = "rota_proposal"
    swap = "swap"


class PendingChange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: PendingChangeKind
    rota: Rota
    solve_status: SolveStatus | None
    shifts: list[ShiftInstance]
    base_version: int | None
    changes: list[ShiftChange]

    @model_validator(mode="after")
    def _check(self) -> PendingChange:
        if self.rota.status != RotaStatus.proposed:
            raise ValueError(
                f"pending change rota status must be proposed, got {self.rota.status!r}"
            )
        if self.kind == PendingChangeKind.rota_proposal and self.solve_status is None:
            raise ValueError("a rota proposal needs a solve status")
        if self.kind == PendingChangeKind.swap and (
            self.solve_status is not None or self.base_version is None or not self.changes
        ):
            raise ValueError("a swap needs a base version and changes and has no solve status")
        if self.base_version is None and self.changes:
            raise ValueError("base_version is None but changes is not empty")
        if self.base_version is not None and self.rota.version != self.base_version + 1:
            raise ValueError(
                f"rota.version {self.rota.version} must be base_version + 1 "
                f"({self.base_version + 1})"
            )
        return self


def pending_lookup(
    stored: Mapping[date, PendingChange], created: Sequence[PendingChange]
) -> Callable[[date], PendingChange | None]:
    """Open proposal of a week: the latest one created during the running turn, else
    the one stored in the session when the turn started. `created` is read on every
    call, so proposals added during the turn are seen at once."""

    def lookup(week_start: date) -> PendingChange | None:
        for change in reversed(created):
            if change.rota.week_start == week_start:
                return change
        return stored.get(week_start)

    return lookup


__all__ = [
    "PendingChange",
    "PendingChangeKind",
    "pending_lookup",
]
