"""System prompt rendering (FR-1, D-26). The scope and today's date come from the run
context (AgentContext), never from the model."""

from __future__ import annotations

from pathlib import Path

from langchain.agents.middleware import ModelRequest, dynamic_prompt

from shift_planner.agent.context import AgentContext

SYSTEM_PROMPT_PATH = Path(__file__).with_name("system_prompt.md")


def render_system_prompt(context: AgentContext) -> str:
    scope = next(s for s in context.config.planning_scopes if s.id == context.scope_id)
    iso_year, iso_week, _ = context.today.isocalendar()
    return SYSTEM_PROMPT_PATH.read_text().format(
        scope_name=scope.name,
        scope_areas=", ".join(area.value for area in scope.areas),
        today=context.today.isoformat(),
        today_iso_week=iso_week,
        today_iso_year=iso_year,
    )


@dynamic_prompt
def system_prompt_middleware(request: ModelRequest) -> str:
    context = request.runtime.context
    if not isinstance(context, AgentContext):
        raise TypeError("the agent must be invoked with context=AgentContext(...)")
    return render_system_prompt(context)


__all__ = [
    "SYSTEM_PROMPT_PATH",
    "render_system_prompt",
    "system_prompt_middleware",
]
