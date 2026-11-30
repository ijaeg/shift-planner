from __future__ import annotations

import pytest

from shift_planner.agent.settings import (
    SETTINGS_ENV_VARS,
    AgentConfigError,
    AgentSettings,
    load_agent_settings,
)


def test_defaults() -> None:
    settings = load_agent_settings({})

    assert settings == AgentSettings(
        chat_model="openai/gpt-5-mini",
        reasoning_effort="low",
        max_tool_calls_per_turn=6,
        max_model_calls_per_turn=10,
        model_max_retries=2,
        model_timeout_s=60.0,
        solver_time_limit_s=30.0,
        solver_num_workers=8,
        solver_random_seed=0,
        input_guard_threshold=0.5,
        input_check_model="openai/gpt-5-nano",
        input_check_reasoning_effort="low",
        input_check_timeout_s=20.0,
    )


def test_every_field_has_an_env_var() -> None:
    assert set(SETTINGS_ENV_VARS) == set(AgentSettings.model_fields)


def test_overrides() -> None:
    settings = load_agent_settings(
        {
            "SHIFT_PLANNER_CHAT_MODEL": "openai/gpt-5",
            "SHIFT_PLANNER_MAX_TOOL_CALLS_PER_TURN": "3",
            "SHIFT_PLANNER_MODEL_TIMEOUT_S": "12.5",
            "SHIFT_PLANNER_INPUT_GUARD_THRESHOLD": "0.8",
            "SHIFT_PLANNER_INPUT_CHECK_MODEL": "openai/gpt-5-mini",
            "SHIFT_PLANNER_INPUT_CHECK_REASONING_EFFORT": "minimal",
            "SHIFT_PLANNER_INPUT_CHECK_TIMEOUT_S": "9.5",
        }
    )

    assert settings.chat_model == "openai/gpt-5"
    assert settings.max_tool_calls_per_turn == 3
    assert settings.model_timeout_s == 12.5
    assert settings.input_guard_threshold == 0.8
    assert settings.input_check_model == "openai/gpt-5-mini"
    assert settings.input_check_reasoning_effort == "minimal"
    assert settings.input_check_timeout_s == 9.5
    # unrelated defaults are kept
    assert settings.max_model_calls_per_turn == 10


def test_blank_value_keeps_default() -> None:
    settings = load_agent_settings(
        {"SHIFT_PLANNER_CHAT_MODEL": "   ", "SHIFT_PLANNER_INPUT_CHECK_MODEL": "  "}
    )
    assert settings.chat_model == "openai/gpt-5-mini"
    assert settings.input_check_model == "openai/gpt-5-nano"


@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("SHIFT_PLANNER_MAX_TOOL_CALLS_PER_TURN", "0"),
        ("SHIFT_PLANNER_MAX_MODEL_CALLS_PER_TURN", "many"),
        ("SHIFT_PLANNER_MODEL_MAX_RETRIES", "-1"),
        ("SHIFT_PLANNER_INPUT_GUARD_THRESHOLD", "0"),
        ("SHIFT_PLANNER_INPUT_GUARD_THRESHOLD", "1.5"),
        ("SHIFT_PLANNER_INPUT_CHECK_TIMEOUT_S", "0"),
        ("SHIFT_PLANNER_INPUT_CHECK_TIMEOUT_S", "-5"),
        ("SHIFT_PLANNER_INPUT_CHECK_TIMEOUT_S", "soon"),
    ],
)
def test_invalid_value_names_the_variable(var: str, value: str) -> None:
    with pytest.raises(AgentConfigError, match=var):
        load_agent_settings({var: value})
