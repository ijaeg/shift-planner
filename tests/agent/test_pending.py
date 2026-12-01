from __future__ import annotations

from datetime import date, datetime

import pytest
from pydantic import ValidationError

from shift_planner.agent.pending import PendingChange, PendingChangeKind
from shift_planner.domain.models import Area
from shift_planner.domain.planning import (
    Assignment,
    Rota,
    RotaStatus,
    ShiftInstance,
    ShiftSource,
)
from shift_planner.solver.replan import ShiftChange
from shift_planner.solver.solve import SolveStatus

WEEK_START = date(2026, 12, 7)  # a Monday


def _shift(shift_id: str = "v1:lunch:2026-12-07") -> ShiftInstance:
    return ShiftInstance(
        id=shift_id,
        venue_id="v1",
        on_date=WEEK_START,
        starts_at=datetime(2026, 12, 7, 10, 0),
        ends_at=datetime(2026, 12, 7, 15, 0),
        area=Area.service,
        role="station",
        headcount=1,
        source=ShiftSource.template,
    )


def _rota(*, status: RotaStatus, version: int) -> Rota:
    return Rota(
        scope_id="service",
        week_start=WEEK_START,
        assignments=[Assignment(shift_id="v1:lunch:2026-12-07", employee_id="ft1")],
        status=status,
        version=version,
    )


# --- P1: valid first rota -------------------------------------------------------


def test_pending_change_first_rota_is_valid() -> None:
    pending = PendingChange(
        kind=PendingChangeKind.rota_proposal,
        rota=_rota(status=RotaStatus.proposed, version=1),
        solve_status=SolveStatus.optimal,
        shifts=[_shift()],
        base_version=None,
        changes=[],
    )

    assert pending.base_version is None
    assert pending.changes == []


# --- P2: valid re-plan -----------------------------------------------------------


def test_pending_change_replan_is_valid() -> None:
    change = ShiftChange(shift_id="v1:lunch:2026-12-07", removed=["ft1"], added=[None])
    pending = PendingChange(
        kind=PendingChangeKind.rota_proposal,
        rota=_rota(status=RotaStatus.proposed, version=2),
        solve_status=SolveStatus.optimal,
        shifts=[_shift()],
        base_version=1,
        changes=[change],
    )

    assert pending.base_version == 1
    assert pending.rota.version == 2
    assert pending.changes == [change]


# --- P3: published rota is rejected ---------------------------------------------


def test_pending_change_rejects_published_rota() -> None:
    with pytest.raises(ValidationError):
        PendingChange(
            kind=PendingChangeKind.rota_proposal,
            rota=_rota(status=RotaStatus.published, version=1),
            solve_status=SolveStatus.optimal,
            shifts=[_shift()],
            base_version=None,
            changes=[],
        )


# --- P4: base_version None with a non-empty changes list ------------------------


def test_pending_change_rejects_change_without_base_version() -> None:
    change = ShiftChange(shift_id="v1:lunch:2026-12-07", removed=["ft1"], added=[None])
    with pytest.raises(ValidationError):
        PendingChange(
            kind=PendingChangeKind.rota_proposal,
            rota=_rota(status=RotaStatus.proposed, version=1),
            solve_status=SolveStatus.optimal,
            shifts=[_shift()],
            base_version=None,
            changes=[change],
        )


# --- P5: rota.version not base_version + 1 ---------------------------------------


def test_pending_change_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        PendingChange(
            kind=PendingChangeKind.rota_proposal,
            rota=_rota(status=RotaStatus.proposed, version=3),
            solve_status=SolveStatus.optimal,
            shifts=[_shift()],
            base_version=1,
            changes=[],
        )


# --- P6: swap (D-43) -----------------------------------------------------------------


def _swap(**overrides: object) -> PendingChange:
    values: dict[str, object] = {
        "kind": PendingChangeKind.swap,
        "rota": _rota(status=RotaStatus.proposed, version=2),
        "solve_status": None,
        "shifts": [_shift()],
        "base_version": 1,
        "changes": [ShiftChange(shift_id="v1:lunch:2026-12-07", removed=["pt1"], added=["ft1"])],
    }
    values.update(overrides)
    return PendingChange.model_validate(values)


def test_pending_change_swap_is_valid() -> None:
    pending = _swap()

    assert pending.kind == PendingChangeKind.swap
    assert pending.solve_status is None
    assert pending.base_version == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"solve_status": SolveStatus.optimal},
        {"base_version": None, "rota": _rota(status=RotaStatus.proposed, version=1)},
        {"changes": []},
    ],
)
def test_pending_change_rejects_an_invalid_swap(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="a swap needs a base version and changes"):
        _swap(**overrides)


def test_pending_change_rota_proposal_needs_a_solve_status() -> None:
    with pytest.raises(ValidationError, match="a rota proposal needs a solve status"):
        PendingChange(
            kind=PendingChangeKind.rota_proposal,
            rota=_rota(status=RotaStatus.proposed, version=1),
            solve_status=None,
            shifts=[_shift()],
            base_version=None,
            changes=[],
        )
