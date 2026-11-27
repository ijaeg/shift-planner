from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from shift_planner.agent import (
    AgentConfigError,
    AgentContext,
    AgentSettings,
    PendingChange,
    ScriptedModel,
    build_agent,
)
from shift_planner.config.loader import load_config
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.sources import DataSourceError
from shift_planner.data.week_inputs import WeekInputs, load_week_inputs
from shift_planner.store import AbsenceStore, EventStore, RotaStore
from shift_planner.ui.chat import (
    ChatItem,
    ChatItemKind,
    build_chat_items,
    run_chat_turn,
    tool_call_label,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
STEM = "three_venues"
WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday
TODAY = date(2026, 11, 26)


# --- tool_call_label --------------------------------------------------------------


def test_tool_call_label_week_args() -> None:
    assert (
        tool_call_label("solve_week", {"iso_year": 2026, "iso_week": 50})
        == "solve_week · week 50/2026"
    )


def test_tool_call_label_other_args() -> None:
    assert tool_call_label("other", {"b": 2, "a": 1}) == 'other · {"a": 1, "b": 2}'


# --- build_chat_items --------------------------------------------------------------


def test_build_chat_items() -> None:
    messages = [
        SystemMessage("system prompt"),
        HumanMessage("Plan week 50."),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "solve_week",
                    "args": {"iso_year": 2026, "iso_week": 50},
                    "id": "call_1",
                    "type": "tool_call",
                }
            ],
        ),
        ToolMessage(content='{"status": "optimal"}', tool_call_id="call_1"),
        ToolMessage(
            content='{"error": "ISO week 53 does not exist in 2027"}', tool_call_id="call_2"
        ),
        ToolMessage(
            content="Tool call limit exceeded. Do not make additional tool calls.",
            status="error",
            tool_call_id="call_3",
        ),
        ToolMessage(content="plain text result", tool_call_id="call_4"),
        ToolMessage(content='["not", "an", "error"]', tool_call_id="call_5"),
        AIMessage(content=[{"type": "text", "text": "Proposal ready."}]),
        AIMessage(content="   "),
    ]

    assert build_chat_items(messages) == [
        ChatItem(kind=ChatItemKind.user, text="Plan week 50."),
        ChatItem(kind=ChatItemKind.tool_call, text="solve_week · week 50/2026"),
        ChatItem(kind=ChatItemKind.tool_error, text="ISO week 53 does not exist in 2027"),
        ChatItem(
            kind=ChatItemKind.tool_error,
            text="Tool call limit exceeded. Do not make additional tool calls.",
        ),
        ChatItem(kind=ChatItemKind.assistant, text="Proposal ready."),
    ]


# --- run_chat_turn with a real agent (D-27) ---------------------------------------


def _make_context(tmp_path: Path, scope_id: str, on_pending: Any) -> AgentContext:
    config = load_config(REPO_ROOT / "config" / f"{STEM}.yaml")
    db_path = tmp_path / f"{STEM}.db"
    rota_store = RotaStore(db_path)
    data_dir = REPO_ROOT / "data" / "generated" / STEM / "dev"

    def load_inputs(week_start: date) -> WeekInputs:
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
        )

    return AgentContext(
        config=config,
        scope_id=scope_id,
        rota_store=rota_store,
        load_inputs=load_inputs,
        on_pending=on_pending,
        settings=AgentSettings(solver_num_workers=1, solver_time_limit_s=20.0),
        today=TODAY,
    )


def test_run_chat_turn_success(tmp_path: Path) -> None:
    created: list[PendingChange] = []
    context = _make_context(tmp_path, "service", created.append)
    model = ScriptedModel(
        [
            [{"name": "solve_week", "args": {"iso_year": 2026, "iso_week": 50}}],
            "Ready.",
        ]
    )
    agent = build_agent(model, context.settings)

    result = run_chat_turn(agent, "Plan week 50.", thread_id="t1", context=context)

    assert result is None
    assert len(created) == 1
    assert created[0].rota.week_start == WEEK_START

    state = agent.get_state({"configurable": {"thread_id": "t1"}})
    items = build_chat_items(state.values["messages"])
    assert items[-1] == ChatItem(kind=ChatItemKind.assistant, text="Ready.")


class _FakeAgent:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def invoke(self, *args: Any, **kwargs: Any) -> None:
        raise self._exc


def test_run_chat_turn_model_connection_error() -> None:
    exc = openai.APIConnectionError(request=httpx.Request("POST", "https://openrouter.ai"))
    agent = _FakeAgent(exc)

    result = run_chat_turn(agent, "hi", thread_id="t", context=None)  # type: ignore[arg-type]

    assert result == "Model call failed: Connection error."


@pytest.mark.parametrize("exc", [AgentConfigError("boom"), DataSourceError("bad data")])
def test_run_chat_turn_known_errors_return_message(exc: Exception) -> None:
    agent = _FakeAgent(exc)

    result = run_chat_turn(agent, "hi", thread_id="t", context=None)  # type: ignore[arg-type]

    assert result == str(exc)


def test_run_chat_turn_unknown_error_propagates() -> None:
    agent = _FakeAgent(RuntimeError("boom"))

    with pytest.raises(RuntimeError, match="boom"):
        run_chat_turn(agent, "hi", thread_id="t", context=None)  # type: ignore[arg-type]
