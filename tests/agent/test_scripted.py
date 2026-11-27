from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from shift_planner.agent.scripted import NO_MORE_TURNS, ScriptedModel, load_scripted_turns
from shift_planner.agent.settings import AgentConfigError


def test_turn_order_and_tool_call_ids() -> None:
    model = ScriptedModel(
        [
            [{"name": "a", "args": {"x": 1}}, {"name": "b", "args": {"y": 2}}],
            "final answer",
        ]
    )

    first = model.invoke([HumanMessage("hi")])
    assert isinstance(first, AIMessage)
    assert first.tool_calls == [
        {"name": "a", "args": {"x": 1}, "id": "call_1_0", "type": "tool_call"},
        {"name": "b", "args": {"y": 2}, "id": "call_1_1", "type": "tool_call"},
    ]

    second = model.invoke([HumanMessage("hi"), first])
    assert second.content == "final answer"
    assert second.tool_calls == []


def test_no_more_turns() -> None:
    model = ScriptedModel([])
    result = model.invoke([HumanMessage("hi")])
    assert result.content == NO_MORE_TURNS


def test_call_count_increments_across_turns() -> None:
    model = ScriptedModel(
        [
            [{"name": "a", "args": {}}],
            [{"name": "b", "args": {}}],
        ]
    )
    first = model.invoke([HumanMessage("hi")])
    second = model.invoke([HumanMessage("hi")])
    assert first.tool_calls[0]["id"] == "call_1_0"
    assert second.tool_calls[0]["id"] == "call_2_0"


def test_received_messages_are_recorded() -> None:
    model = ScriptedModel(["ok"])
    messages = [HumanMessage("hi")]
    model.invoke(messages)
    assert model.received == [messages]

    model.invoke(messages)
    assert len(model.received) == 2


def test_bind_tools_and_bind_return_self() -> None:
    model = ScriptedModel(["ok"])
    assert model.bind_tools([]) is model
    assert model.bind() is model


# --- load_scripted_turns (D-27) --------------------------------------------------


def test_load_valid_script(tmp_path: Path) -> None:
    path = tmp_path / "script.json"
    path.write_text(
        json.dumps(
            [
                [{"name": "solve_week", "args": {"iso_year": 2026, "iso_week": 50}}],
                "Proposal ready.",
            ]
        )
    )

    turns = load_scripted_turns(path)

    assert turns == [
        [{"name": "solve_week", "args": {"iso_year": 2026, "iso_week": 50}}],
        "Proposal ready.",
    ]


def test_missing_file_raises(tmp_path: Path) -> None:
    path = tmp_path / "missing.json"
    with pytest.raises(AgentConfigError, match="cannot read scripted model file"):
        load_scripted_turns(path)


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"turns": []}',
        "[[]]",
        '[[{"name": "solve_week"}]]',
        '[[{"name": "", "args": {}}]]',
        "[42]",
    ],
)
def test_invalid_script_raises(tmp_path: Path, content: str) -> None:
    path = tmp_path / "script.json"
    path.write_text(content)

    with pytest.raises(AgentConfigError):
        load_scripted_turns(path)
