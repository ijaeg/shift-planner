"""Chat view model and turn runner, including input confirmations (FR-3, FR-15,
NFR-6, UX-7, UX-8, UX-10, D-27, D-28, D-36).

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
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict

from shift_planner.agent.confirmation import InputConfirmation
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
    if "iso_year" in args and "iso_week" in args:
        return f"{name} · week {args['iso_week']}/{args['iso_year']}"
    if not args:
        return name
    if "number" in args:
        return f"{name} · rule {args['number']}"
    if "employee_id" in args:
        return f"{name} · {args['employee_id']}"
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


class OpenConfirmation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    interrupt_id: str
    confirmation: InputConfirmation


def run_config(thread_id: str, context: AgentContext, run_name: str) -> dict[str, Any]:
    """LangSmith run name, tags and metadata for one chat turn (NFR-2, D-31)."""
    return {
        "configurable": {"thread_id": thread_id},
        "run_name": run_name,
        "tags": ["shift-planner", context.scope_id],
        "metadata": {
            "thread_id": thread_id,
            "scope_id": context.scope_id,
            "chat_model": context.settings.chat_model,
        },
    }


def _invoke(
    agent: Any, agent_input: Any, *, thread_id: str, context: AgentContext, run_name: str
) -> str | None:
    """Run one agent step; NFR-6: known errors are returned as text, everything else
    propagates so the app can show it."""
    try:
        agent.invoke(
            agent_input,
            config=run_config(thread_id, context, run_name),
            context=context,
        )
    except openai.APIError as exc:
        return f"Model call failed: {exc}"
    except CHAT_TURN_ERROR_TYPES as exc:
        return str(exc)
    return None


def run_chat_turn(agent: Any, text: str, *, thread_id: str, context: AgentContext) -> str | None:
    """Run one chat turn; NFR-6: known errors are returned as text, everything else
    propagates so the app can show it."""
    return _invoke(
        agent,
        {"messages": [HumanMessage(text)]},
        thread_id=thread_id,
        context=context,
        run_name="chat_turn",
    )


def open_confirmations(agent: Any, thread_id: str) -> list[OpenConfirmation]:
    """Open input confirmations (interrupts of add_event, add_absence,
    save_manager_rule and delete_manager_rule) of a thread, in the order LangGraph
    reports them (D-28, D-36)."""
    state = agent.get_state({"configurable": {"thread_id": thread_id}})
    return [
        OpenConfirmation(
            interrupt_id=item.id, confirmation=InputConfirmation.model_validate(item.value)
        )
        for item in state.interrupts
    ]


def resume_chat_turn(
    agent: Any, approved: bool, *, thread_id: str, context: AgentContext
) -> str | None:
    """Resume every open input confirmation of a thread with one decision (D-28)."""
    resume = {item.interrupt_id: approved for item in open_confirmations(agent, thread_id)}
    return _invoke(
        agent, Command(resume=resume), thread_id=thread_id, context=context, run_name="chat_resume"
    )


__all__ = [
    "CHAT_TURN_ERROR_TYPES",
    "ChatItem",
    "ChatItemKind",
    "OpenConfirmation",
    "build_chat_items",
    "open_confirmations",
    "resume_chat_turn",
    "run_chat_turn",
    "run_config",
    "tool_call_label",
]
