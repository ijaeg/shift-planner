"""Agent builder: wires the input screening, the tools, the system prompt and the
execution limits (FR-1, FR-2, FR-4, NFR-3, D-26, D-36, D-37, D-38, D-41, D-43).

Verified on langchain 1.5.2: both run counters (tool calls, model calls) reset with
every agent.invoke (every user message), also with a checkpointer, so no own limit
middleware is needed.
"""

from __future__ import annotations

from typing import Any, cast

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from shift_planner.agent.context import AgentContext
from shift_planner.agent.explain_tools import EXPLAIN_TOOLS
from shift_planner.agent.guard import InputClassifier, InputGuardMiddleware
from shift_planner.agent.prompt import system_prompt_middleware
from shift_planner.agent.rule_tools import MANAGER_RULE_TOOLS
from shift_planner.agent.screening import InputChecker
from shift_planner.agent.scripted import ScriptedModel
from shift_planner.agent.settings import AgentSettings
from shift_planner.agent.swap_tools import SWAP_TOOLS
from shift_planner.agent.tools import AGENT_TOOLS


def build_agent(
    model: BaseChatModel | ScriptedModel,
    settings: AgentSettings,
    *,
    classifier: InputClassifier,
    checker: InputChecker | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
):
    # The input screening comes first: a blocked message never reaches the model.
    middleware: list[Any] = [
        InputGuardMiddleware(classifier, settings.input_guard_threshold, checker),
        system_prompt_middleware,
        ToolCallLimitMiddleware(
            run_limit=settings.max_tool_calls_per_turn, exit_behavior="continue"
        ),
        ModelCallLimitMiddleware(run_limit=settings.max_model_calls_per_turn, exit_behavior="end"),
    ]
    return create_agent(
        cast(Any, model),
        tools=[*AGENT_TOOLS, *MANAGER_RULE_TOOLS, *EXPLAIN_TOOLS, *SWAP_TOOLS],
        middleware=middleware,
        context_schema=AgentContext,
        checkpointer=checkpointer or InMemorySaver(),
    )


__all__ = ["build_agent"]
