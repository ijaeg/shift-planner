from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from shift_planner.agent import (
    AgentConfigError,
    AgentContext,
    AgentSettings,
    InputChangeKind,
    InputConfirmation,
    PendingChange,
    ScriptedModel,
    build_agent,
)
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.config.loader import load_config
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.sources import DataSourceError
from shift_planner.data.week_inputs import WeekInputs, load_week_inputs
from shift_planner.memory import ManagerRuleStore
from shift_planner.store import AbsenceStore, EventStore, RotaStore
from shift_planner.ui.chat import (
    ChatItem,
    ChatItemKind,
    build_chat_items,
    open_confirmations,
    resume_chat_turn,
    run_chat_turn,
    run_config,
    tool_call_label,
)

WEDDING_ARGS = {
    "iso_year": 2026,
    "iso_week": 50,
    "weekday": "sat",
    "venue_id": "event_venue",
    "start": "18:00",
    "end": "02:00",
    "guests": 120,
    "kind": "wedding",
}
WEDDING_TEXT = "Add event: Demo Event Hall, Sat 12.12.2026, 18:00–02:00, 120 guests (wedding)"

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


def test_tool_call_label_add_event_week_args() -> None:
    assert tool_call_label("add_event", WEDDING_ARGS) == "add_event · week 50/2026"


def test_tool_call_label_manager_rule_args() -> None:
    assert tool_call_label("list_manager_rules", {}) == "list_manager_rules"
    assert tool_call_label("delete_manager_rule", {"number": 2}) == "delete_manager_rule · rule 2"
    assert (
        tool_call_label(
            "save_manager_rule",
            {"kind": "no_split_shift", "employee_id": "service-04", "text": "No splits."},
        )
        == "save_manager_rule · service-04"
    )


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
        event_store=EventStore(db_path),
        absence_store=AbsenceStore(db_path),
        rule_store=ManagerRuleStore(db_path),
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
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())

    result = run_chat_turn(agent, "Plan week 50.", thread_id="t1", context=context)

    assert result is None
    assert len(created) == 1
    assert created[0].rota.week_start == WEEK_START

    state = agent.get_state({"configurable": {"thread_id": "t1"}})
    items = build_chat_items(state.values["messages"])
    assert items[-1] == ChatItem(kind=ChatItemKind.assistant, text="Ready.")


# --- open_confirmations / resume_chat_turn with a real agent (D-28) --------------


def test_run_chat_turn_add_event_opens_confirmation(tmp_path: Path) -> None:
    created: list[PendingChange] = []
    context = _make_context(tmp_path, "service", created.append)
    # A week with an event needs more solver workers/time to stay reliably
    # optimal (prototype note), unlike the other-tool-free tests in this file.
    context = dataclasses.replace(
        context, settings=AgentSettings(solver_num_workers=8, solver_time_limit_s=30.0)
    )
    model = ScriptedModel(
        [
            [{"name": "add_event", "args": WEDDING_ARGS}],
            [{"name": "solve_week", "args": {"iso_year": 2026, "iso_week": 50}}],
            "done",
        ]
    )
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())

    result = run_chat_turn(agent, "Wedding Saturday.", thread_id="t2", context=context)

    assert result is None
    confirmations = open_confirmations(agent, "t2")
    assert len(confirmations) == 1
    assert confirmations[0].confirmation == InputConfirmation(
        kind=InputChangeKind.add_event, text=WEDDING_TEXT
    )
    assert open_confirmations(agent, "other-thread") == []
    assert created == []

    error = resume_chat_turn(agent, True, thread_id="t2", context=context)

    assert error is None
    assert open_confirmations(agent, "t2") == []
    assert len(created) == 1


def test_resume_chat_turn_rejected_stores_nothing(tmp_path: Path) -> None:
    created: list[PendingChange] = []
    context = _make_context(tmp_path, "service", created.append)
    model = ScriptedModel(
        [
            [{"name": "add_event", "args": WEDDING_ARGS}],
            "The event was not stored.",
        ]
    )
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    run_chat_turn(agent, "Wedding Saturday.", thread_id="t3", context=context)

    error = resume_chat_turn(agent, False, thread_id="t3", context=context)

    assert error is None
    assert created == []
    event_store = EventStore(tmp_path / f"{STEM}.db")
    assert event_store.list_events(WEEK_START, WEEK_START + timedelta(days=6)) == []

    state = agent.get_state({"configurable": {"thread_id": "t3"}})
    items = build_chat_items(state.values["messages"])
    assert items[-1] == ChatItem(kind=ChatItemKind.assistant, text="The event was not stored.")


class _FakeAgent:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def invoke(self, *args: Any, **kwargs: Any) -> None:
        raise self._exc


def test_run_chat_turn_model_connection_error(tmp_path: Path) -> None:
    context = _make_context(tmp_path, "service", lambda _: None)
    exc = openai.APIConnectionError(request=httpx.Request("POST", "https://openrouter.ai"))
    agent = _FakeAgent(exc)

    result = run_chat_turn(agent, "hi", thread_id="t", context=context)

    assert result == "Model call failed: Connection error."


@pytest.mark.parametrize("exc", [AgentConfigError("boom"), DataSourceError("bad data")])
def test_run_chat_turn_known_errors_return_message(exc: Exception, tmp_path: Path) -> None:
    context = _make_context(tmp_path, "service", lambda _: None)
    agent = _FakeAgent(exc)

    result = run_chat_turn(agent, "hi", thread_id="t", context=context)

    assert result == str(exc)


def test_run_chat_turn_unknown_error_propagates(tmp_path: Path) -> None:
    context = _make_context(tmp_path, "service", lambda _: None)
    agent = _FakeAgent(RuntimeError("boom"))

    with pytest.raises(RuntimeError, match="boom"):
        run_chat_turn(agent, "hi", thread_id="t", context=context)


# --- run_config and run names per turn (NFR-2, D-31) ------------------------


def test_run_config_returns_expected_dict(tmp_path: Path) -> None:
    context = _make_context(tmp_path, "service", lambda _: None)

    result = run_config("t1", context, "chat_turn")

    assert result == {
        "configurable": {"thread_id": "t1"},
        "run_name": "chat_turn",
        "tags": ["shift-planner", "service"],
        "metadata": {
            "thread_id": "t1",
            "scope_id": "service",
            "chat_model": context.settings.chat_model,
        },
    }


class _RecordingAgent:
    def __init__(self) -> None:
        self.invoke_calls: list[dict[str, Any]] = []

    def invoke(self, agent_input: Any, *, config: dict[str, Any], context: Any) -> None:
        self.invoke_calls.append({"input": agent_input, "config": config, "context": context})

    def get_state(self, config: dict[str, Any]) -> Any:
        return SimpleNamespace(interrupts=[])


def test_run_chat_turn_uses_run_name_chat_turn(tmp_path: Path) -> None:
    context = _make_context(tmp_path, "service", lambda _: None)
    agent = _RecordingAgent()

    run_chat_turn(agent, "hi", thread_id="t1", context=context)

    assert agent.invoke_calls[-1]["config"]["run_name"] == "chat_turn"


def test_resume_chat_turn_uses_run_name_chat_resume(tmp_path: Path) -> None:
    context = _make_context(tmp_path, "service", lambda _: None)
    agent = _RecordingAgent()

    resume_chat_turn(agent, True, thread_id="t1", context=context)

    assert agent.invoke_calls[-1]["config"]["run_name"] == "chat_resume"
