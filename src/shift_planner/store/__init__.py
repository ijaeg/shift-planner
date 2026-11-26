"""SQLite rota store with a checker gate and the previous end of work (NFR-10, D-22)."""

from __future__ import annotations

from shift_planner.store.rotas import (
    RotaRejectedError,
    RotaStore,
    RotaStoreError,
    RotaVersionError,
    WeekBoundaryError,
)

__all__ = [
    "RotaRejectedError",
    "RotaStore",
    "RotaStoreError",
    "RotaVersionError",
    "WeekBoundaryError",
]
