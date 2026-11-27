"""Scripted chat model for tests, end-to-end tests and a demo without network access
(NFR-8, D-27).

Lives under src (not tests/) so the app, later end-to-end tests (e.g. Playwright,
NFR-8) and a demo can script the agent the same way unit tests do, by pointing
SHIFT_PLANNER_SCRIPTED_MODEL at a script file (see llm.py).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Any

from langchain_core.messages import AIMessage, BaseMessage
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from shift_planner.agent.settings import AgentConfigError

NO_MORE_TURNS = "(scripted model: no more turns)"

ToolCallSpec = dict[str, Any]
Turn = str | list[ToolCallSpec]


class _ToolCallSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    args: dict[str, Any]


_ScriptTurn = str | Annotated[list[_ToolCallSpec], Field(min_length=1)]
_SCRIPT = TypeAdapter(list[_ScriptTurn])


def load_scripted_turns(path: Path) -> list[Turn]:
    """Load and validate a scripted-model script file (see llm.py, D-27)."""
    try:
        raw_text = path.read_text()
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise AgentConfigError(f"cannot read scripted model file {path}: {exc}") from exc

    try:
        turns = _SCRIPT.validate_python(data)
    except ValidationError as exc:
        raise AgentConfigError(f"invalid scripted model file {path}") from exc

    return [
        turn if isinstance(turn, str) else [call.model_dump() for call in turn] for turn in turns
    ]


class ScriptedModel:
    """A fake chat model that replays a fixed script of turns.

    A turn is either a final answer (str) or a list of tool calls (one
    AIMessage with one tool call per list entry).
    """

    def __init__(self, turns: Sequence[Turn]) -> None:
        self._turns = list(turns)
        self._call_count = 0
        self.received: list[list[BaseMessage]] = []

    def bind_tools(self, *args: Any, **kwargs: Any) -> ScriptedModel:
        return self

    def bind(self, *args: Any, **kwargs: Any) -> ScriptedModel:
        return self

    def invoke(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> AIMessage:
        self.received.append(list(messages))
        if not self._turns:
            return AIMessage(content=NO_MORE_TURNS)

        self._call_count += 1
        turn = self._turns.pop(0)
        if isinstance(turn, str):
            return AIMessage(content=turn)

        tool_calls = [
            {
                "name": call["name"],
                "args": call["args"],
                "id": f"call_{self._call_count}_{index}",
                "type": "tool_call",
            }
            for index, call in enumerate(turn)
        ]
        return AIMessage(content="", tool_calls=tool_calls)


__all__ = [
    "NO_MORE_TURNS",
    "ScriptedModel",
    "ToolCallSpec",
    "Turn",
    "load_scripted_turns",
]
