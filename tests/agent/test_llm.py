from __future__ import annotations

import pytest

from shift_planner.agent.llm import (
    OPENROUTER_API_KEY_ENV,
    OPENROUTER_BASE_URL,
    PROVIDER_PREFERENCES,
    build_chat_model,
)
from shift_planner.agent.settings import AgentConfigError, AgentSettings


def test_build_chat_model_fields() -> None:
    settings = AgentSettings(
        chat_model="openai/gpt-5-mini",
        reasoning_effort="low",
        model_timeout_s=12.0,
        model_max_retries=3,
    )
    model = build_chat_model(settings, {OPENROUTER_API_KEY_ENV: "sk-test"})

    assert model.model_name == "openai/gpt-5-mini"
    assert model.openai_api_base == OPENROUTER_BASE_URL
    assert model.max_retries == 3
    assert model.request_timeout == 12.0
    assert model.openai_api_key is not None
    assert model.openai_api_key.get_secret_value() == "sk-test"
    assert model.extra_body == {
        "reasoning": {"effort": "low"},
        "provider": PROVIDER_PREFERENCES,
    }


def test_missing_key_raises() -> None:
    with pytest.raises(AgentConfigError, match="OPENROUTER_API_KEY"):
        build_chat_model(AgentSettings(), {})


def test_blank_key_raises() -> None:
    with pytest.raises(AgentConfigError, match="OPENROUTER_API_KEY"):
        build_chat_model(AgentSettings(), {OPENROUTER_API_KEY_ENV: "   "})


def test_no_network_call_at_construction() -> None:
    # Constructing the model must not require a reachable network; if it tried to
    # connect, this would fail or hang instead of returning immediately.
    build_chat_model(AgentSettings(), {OPENROUTER_API_KEY_ENV: "sk-test"})
