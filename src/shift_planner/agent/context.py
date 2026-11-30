"""Run context the agent's tools read from: the planning scope, data access, the
input stores, the manager-rule store, the pending-change sink and read access to the
open proposals, all supplied by the app, never by the model (FR-3, FR-10, FR-21,
D-26, D-28, D-36, D-37)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from shift_planner.agent.pending import PendingChange
from shift_planner.agent.settings import AgentSettings
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.week_inputs import WeekInputs
from shift_planner.memory import ManagerRuleStore
from shift_planner.store import AbsenceStore, EventStore, RotaStore


def no_pending(week_start: date) -> PendingChange | None:
    return None


@dataclass(frozen=True)
class AgentContext:
    config: PlanningConfig
    scope_id: str
    rota_store: RotaStore
    event_store: EventStore
    absence_store: AbsenceStore
    rule_store: ManagerRuleStore
    load_inputs: Callable[[date], WeekInputs]
    on_pending: Callable[[PendingChange], None]
    settings: AgentSettings
    today: date
    pending_for: Callable[[date], PendingChange | None] = no_pending


__all__ = ["AgentContext", "no_pending"]
