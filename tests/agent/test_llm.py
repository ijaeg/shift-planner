from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from shift_planner.agent.llm import (
    OPENROUTER_API_KEY_ENV,
    OPENROUTER_BASE_URL,
    PROVIDER_PREFERENCES,
    SCRIPTED_MODEL_ENV,
    build_chat_model,
    build_model,
    scripted_model_path,
)
from shift_planner.agent.scripted import ScriptedModel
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


# --- build_model, scripted_model_path (NFR-8, D-27) ------------------------------


def test_build_model_with_script_file_returns_scripted_model(tmp_path: Path) -> None:
    path = tmp_path / "script.json"
    path.write_text(json.dumps(["Scripted answer."]))

    model = build_model(AgentSettings(), {SCRIPTED_MODEL_ENV: str(path)})

    assert isinstance(model, ScriptedModel)
    answer = model.invoke([HumanMessage("hi")])
    assert answer.content == "Scripted answer."
    assert scripted_model_path({SCRIPTED_MODEL_ENV: str(path)}) == path


def test_blank_script_variable_falls_back_to_chat_model() -> None:
    environ = {SCRIPTED_MODEL_ENV: "   ", OPENROUTER_API_KEY_ENV: "sk-test"}
    model = build_model(AgentSettings(), environ)

    assert not isinstance(model, ScriptedModel)
    assert scripted_model_path(environ) is None


def test_no_script_and_no_key_raises() -> None:
    with pytest.raises(AgentConfigError, match=OPENROUTER_API_KEY_ENV):
        build_model(AgentSettings(), {})
