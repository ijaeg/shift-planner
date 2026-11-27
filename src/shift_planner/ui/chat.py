"""Chat view model and turn runner (FR-15, NFR-6, UX-7, D-27).

No streamlit import here: this module only turns agent messages into plain chat
items the UI renders (analogous to ui/grid.py), and runs one chat turn against the
agent. app.py wires it to Streamlit.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from enum import StrEnum
from typing import Any

import openai
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from pydantic import BaseModel, ConfigDict

from shift_planner.agent.context import AgentContext
from shift_planner.agent.settings import AgentConfigError
from shift_planner.agent.tools import TOOL_ERROR_TYPES

CHAT_TURN_ERROR_TYPES = (AgentConfigError, *TOOL_ERROR_TYPES)


class ChatItemKind(StrEnum):
    user = "user"
    assistant = "assistant"
    tool_call = "tool_call"
    tool_error = "tool_error"


class ChatItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: ChatItemKind
    text: str


def tool_call_label(name: str, args: dict[str, Any]) -> str:
    if set(args) == {"iso_year", "iso_week"}:
        return f"{name} · week {args['iso_week']}/{args['iso_year']}"
    return f"{name} · {json.dumps(args, sort_keys=True)}"


def _tool_error_text(message: ToolMessage) -> str | None:
    if message.status == "error":
        return str(message.content)

    try:
        parsed = json.loads(str(message.content))
    except json.JSONDecodeError:
        return None

    if isinstance(parsed, dict) and set(parsed) == {"error"}:
        return str(parsed["error"])
    return None


def build_chat_items(messages: Sequence[BaseMessage]) -> list[ChatItem]:
    items: list[ChatItem] = []
    for message in messages:
        if isinstance(message, HumanMessage):
            items.append(ChatItem(kind=ChatItemKind.user, text=message.text))
        elif isinstance(message, AIMessage):
            for call in message.tool_calls:
                items.append(
                    ChatItem(
                        kind=ChatItemKind.tool_call,
                        text=tool_call_label(call["name"], call["args"]),
                    )
                )
            if message.text.strip():
                items.append(ChatItem(kind=ChatItemKind.assistant, text=message.text))
        elif isinstance(message, ToolMessage):
            error_text = _tool_error_text(message)
            if error_text is not None:
                items.append(ChatItem(kind=ChatItemKind.tool_error, text=error_text))
        # SystemMessage and every other ToolMessage are not shown.
    return items


def run_chat_turn(agent: Any, text: str, *, thread_id: str, context: AgentContext) -> str | None:
    """Run one chat turn; NFR-6: known errors are returned as text, everything else
    propagates so the app can show it."""
    try:
        agent.invoke(
            {"messages": [HumanMessage(text)]},
            config={"configurable": {"thread_id": thread_id}},
            context=context,
        )
    except openai.APIError as exc:
        return f"Model call failed: {exc}"
    except CHAT_TURN_ERROR_TYPES as exc:
        return str(exc)
    return None


__all__ = [
    "CHAT_TURN_ERROR_TYPES",
    "ChatItem",
    "ChatItemKind",
    "build_chat_items",
    "run_chat_turn",
    "tool_call_label",
]
