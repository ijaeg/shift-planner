from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from shift_planner.agent import AgentContext, AgentSettings, ScriptedModel, build_agent
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.config.loader import load_config
from shift_planner.memory import ManagerRuleStore
from shift_planner.store import AbsenceStore, EventStore, RotaStore

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday


def test_s1_flow_plans_and_reports_ready(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    model = ScriptedModel(
        [
            [{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}],
            [{"name": "solve_week", "args": {"iso_year": 2026, "iso_week": 50}}],
            "Proposal ready.",
        ]
    )
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    result = agent.invoke(
        {"messages": [HumanMessage("Plan week 50.")]},
        config={"configurable": {"thread_id": "s1"}},
        context=context,
    )

    assert result["messages"][-1].content == "Proposal ready."
    assert model._call_count == 3

    first_message = model.received[0][0]
    assert isinstance(first_message, SystemMessage)
    assert 'planning scope "Service" (areas: service)' in first_message.content
    assert "Today is 2026-11-26, ISO week 48 of 2026." in first_message.content


def test_single_venue_all_scope_system_prompt(db_path: Path) -> None:
    config = load_config(REPO_ROOT / "config" / "single_venue.yaml")
    rota_store = RotaStore(db_path)
    settings = AgentSettings(solver_num_workers=1, solver_time_limit_s=5.0)
    context = AgentContext(
        config=config,
        scope_id="all",
        rota_store=rota_store,
        event_store=EventStore(db_path),
        absence_store=AbsenceStore(db_path),
        rule_store=ManagerRuleStore(db_path),
        load_inputs=lambda week_start: None,  # type: ignore[arg-type, return-value]
        on_pending=lambda pending: None,
        settings=settings,
        today=date(2026, 11, 26),
    )
    model = ScriptedModel(["ok"])
    agent = build_agent(model, settings, classifier=MarkerClassifier())
    agent.invoke(
        {"messages": [HumanMessage("hi")]},
        config={"configurable": {"thread_id": "all"}},
        context=context,
    )

    first_message = model.received[0][0]
    assert isinstance(first_message, SystemMessage)
    assert 'planning scope "All areas" (areas: kitchen, service, dishwashing)' in (
        first_message.content
    )
    assert "{" not in first_message.content


def test_invoke_without_context_raises_type_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    model = ScriptedModel(["ok"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())

    with pytest.raises(TypeError, match="AgentContext"):
        agent.invoke(
            {"messages": [HumanMessage("hi")]},
            config={"configurable": {"thread_id": "no-context"}},
        )


def test_tool_call_limit_exceeded_then_final_answer(
    make_context: Callable[..., AgentContext],
) -> None:
    settings = AgentSettings(
        solver_num_workers=1, solver_time_limit_s=5.0, max_tool_calls_per_turn=2
    )
    context = make_context("service", settings=settings)

    model = ScriptedModel(
        [
            [{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}],
            [{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}],
            [{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}],
            "final text",
        ]
    )
    agent = build_agent(model, settings, classifier=MarkerClassifier())
    thread = {"configurable": {"thread_id": "tool-limit"}}
    result = agent.invoke(
        {"messages": [HumanMessage("go")]},
        config=thread,
        context=context,
    )

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 3
    assert (
        tool_messages[-1].content == "Tool call limit exceeded. Do not make additional tool calls."
    )
    assert result["messages"][-1].content == "final text"

    # A second message on the same thread gets a fresh limit (FR-4, D-26).
    model._turns = [
        [{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}],
        [{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}],
        "second final text",
    ]
    result2 = agent.invoke(
        {"messages": [HumanMessage("go again")]},
        config=thread,
        context=context,
    )
    new_tool_messages = [m for m in result2["messages"] if isinstance(m, ToolMessage)][3:]
    assert len(new_tool_messages) == 2
    assert all(
        m.content != "Tool call limit exceeded. Do not make additional tool calls."
        for m in new_tool_messages
    )


def test_model_call_limit_ends_the_run(make_context: Callable[..., AgentContext]) -> None:
    settings = AgentSettings(
        solver_num_workers=1, solver_time_limit_s=5.0, max_model_calls_per_turn=2
    )
    context = make_context("service", settings=settings)

    model = ScriptedModel(
        [
            [{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}],
            [{"name": "get_planning_data", "args": {"iso_year": 2026, "iso_week": 50}}],
            "unreachable",
        ]
    )
    agent = build_agent(model, settings, classifier=MarkerClassifier())
    result = agent.invoke(
        {"messages": [HumanMessage("go")]},
        config={"configurable": {"thread_id": "model-limit"}},
        context=context,
    )

    assert result["messages"][-1].content == "Model call limits exceeded: run limit (2/2)"
    assert model._call_count == 2


# --- STEP 3: system prompt names next week with that number (D-27) --------------


def test_system_prompt_contains_week_number_rule(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    model = ScriptedModel(["ok"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    agent.invoke(
        {"messages": [HumanMessage("hi")]},
        config={"configurable": {"thread_id": "prompt-rule"}},
        context=context,
    )

    first_message = model.received[0][0]
    assert isinstance(first_message, SystemMessage)
    assert (
        "If the manager names a week number without a year, use the next week with "
        "that number from today on (the current week counts); do not ask for the "
        "year." in first_message.content
    )
