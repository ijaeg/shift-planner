from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from shift_planner.agent import AgentContext, AgentSettings
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.week_inputs import WeekInputs, load_week_inputs
from shift_planner.memory import ManagerRuleStore
from shift_planner.store import AbsenceStore, EventStore, RotaStore

REPO_ROOT = Path(__file__).resolve().parents[2]
STEM = "three_venues"
WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday
TODAY = date(2026, 11, 26)


@pytest.fixture
def config() -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / f"{STEM}.yaml")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / f"{STEM}.db"


@pytest.fixture
def fast_settings() -> AgentSettings:
    return AgentSettings(solver_num_workers=1, solver_time_limit_s=20.0)


@pytest.fixture
def make_load_inputs(db_path: Path) -> Callable[[str], Callable[[date], WeekInputs]]:
    data_dir = REPO_ROOT / "data" / "generated" / STEM / "dev"
    rota_store = RotaStore(db_path)

    def _make(scope_id: str) -> Callable[[date], WeekInputs]:
        def _load(week_start: date) -> WeekInputs:
            return load_week_inputs(
                scope_id,
                week_start,
                employee_source=FileEmployeeSource(data_dir / "employees.json"),
                absence_sources=[
                    FileAbsenceSource(data_dir / "absences.json"),
                    AbsenceStore(db_path),
                ],
                event_source=EventStore(db_path),
                rota_store=rota_store,
                rule_store=ManagerRuleStore(db_path),
            )

        return _load

    return _make


@pytest.fixture
def make_context(
    config: PlanningConfig,
    db_path: Path,
    make_load_inputs: Callable[[str], Callable[[date], WeekInputs]],
    fast_settings: AgentSettings,
) -> Callable[..., AgentContext]:
    def _make(
        scope_id: str,
        *,
        on_pending: Callable[..., None] | None = None,
        settings: AgentSettings | None = None,
        today: date = TODAY,
    ) -> AgentContext:
        return AgentContext(
            config=config,
            scope_id=scope_id,
            rota_store=RotaStore(db_path),
            event_store=EventStore(db_path),
            absence_store=AbsenceStore(db_path),
            rule_store=ManagerRuleStore(db_path),
            load_inputs=make_load_inputs(scope_id),
            on_pending=on_pending or (lambda pending: None),
            settings=settings or fast_settings,
            today=today,
        )

    return _make
