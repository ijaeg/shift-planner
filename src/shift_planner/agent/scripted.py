"""Scripted chat model for tests without network access (NFR-8).

Lives under src (not tests/) so later end-to-end tests (e.g. Playwright, NFR-8)
can script the agent the same way unit tests do.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage

NO_MORE_TURNS = "(scripted model: no more turns)"

ToolCallSpec = dict[str, Any]
Turn = str | list[ToolCallSpec]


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
]
