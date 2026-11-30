"""Agent settings: execution limits, model configuration and the input screening
threshold and second-stage check from environment variables (FR-4, NFR-3, NFR-6,
D-26, D-38, D-41)."""

from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class AgentConfigError(Exception):
    """Invalid agent settings or missing model credentials (NFR-6)."""


class AgentSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    chat_model: str = Field(default="openai/gpt-5-mini", min_length=1)
    reasoning_effort: str = Field(default="low", min_length=1)
    max_tool_calls_per_turn: int = Field(default=6, ge=1)
    max_model_calls_per_turn: int = Field(default=10, ge=1)
    model_max_retries: int = Field(default=2, ge=0)
    model_timeout_s: float = Field(default=60.0, gt=0)
    solver_time_limit_s: float = Field(default=30.0, gt=0)
    solver_num_workers: int = Field(default=8, ge=1)
    solver_random_seed: int = Field(default=0, ge=0)
    input_guard_threshold: float = Field(default=0.5, gt=0, le=1)
    input_check_model: str = Field(default="openai/gpt-5-nano", min_length=1)
    input_check_reasoning_effort: str = Field(default="low", min_length=1)
    input_check_timeout_s: float = Field(default=20.0, gt=0)


SETTINGS_ENV_VARS: dict[str, str] = {
    "chat_model": "SHIFT_PLANNER_CHAT_MODEL",
    "reasoning_effort": "SHIFT_PLANNER_REASONING_EFFORT",
    "max_tool_calls_per_turn": "SHIFT_PLANNER_MAX_TOOL_CALLS_PER_TURN",
    "max_model_calls_per_turn": "SHIFT_PLANNER_MAX_MODEL_CALLS_PER_TURN",
    "model_max_retries": "SHIFT_PLANNER_MODEL_MAX_RETRIES",
    "model_timeout_s": "SHIFT_PLANNER_MODEL_TIMEOUT_S",
    "solver_time_limit_s": "SHIFT_PLANNER_SOLVER_TIME_LIMIT_S",
    "solver_num_workers": "SHIFT_PLANNER_SOLVER_NUM_WORKERS",
    "solver_random_seed": "SHIFT_PLANNER_SOLVER_RANDOM_SEED",
    "input_guard_threshold": "SHIFT_PLANNER_INPUT_GUARD_THRESHOLD",
    "input_check_model": "SHIFT_PLANNER_INPUT_CHECK_MODEL",
    "input_check_reasoning_effort": "SHIFT_PLANNER_INPUT_CHECK_REASONING_EFFORT",
    "input_check_timeout_s": "SHIFT_PLANNER_INPUT_CHECK_TIMEOUT_S",
}


def load_agent_settings(environ: Mapping[str, str] | None = None) -> AgentSettings:
    env = environ if environ is not None else os.environ
    overrides: dict[str, str] = {}
    for field, var in SETTINGS_ENV_VARS.items():
        raw = env.get(var)
        if raw is not None and raw.strip():
            overrides[field] = raw

    try:
        return AgentSettings(**overrides)
    except ValidationError as exc:
        failing_fields = {str(error["loc"][0]) for error in exc.errors()}
        failing_vars = {SETTINGS_ENV_VARS[field] for field in failing_fields}
        raise AgentConfigError(
            f"invalid agent settings: {', '.join(sorted(failing_vars))}"
        ) from exc


__all__ = [
    "SETTINGS_ENV_VARS",
    "AgentConfigError",
    "AgentSettings",
    "load_agent_settings",
]
