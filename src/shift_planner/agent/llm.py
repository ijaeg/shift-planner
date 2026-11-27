"""OpenRouter model factory, with a scripted-model override for tests, end-to-end
tests and a demo (FR-1, NFR-4, NFR-8, D-26, D-27)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from shift_planner.agent.scripted import ScriptedModel, load_scripted_turns
from shift_planner.agent.settings import AgentConfigError, AgentSettings

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_API_KEY_ENV = "OPENROUTER_API_KEY"
#: No data retention by the provider (NFR-4).
PROVIDER_PREFERENCES: dict[str, object] = {"data_collection": "deny", "zdr": True}
#: Points to a script file replacing the OpenRouter model (NFR-8, D-27).
SCRIPTED_MODEL_ENV = "SHIFT_PLANNER_SCRIPTED_MODEL"


def build_chat_model(
    settings: AgentSettings, environ: Mapping[str, str] | None = None
) -> ChatOpenAI:
    env = environ if environ is not None else os.environ
    key = env.get(OPENROUTER_API_KEY_ENV)
    if not key or not key.strip():
        raise AgentConfigError("OPENROUTER_API_KEY is not set")

    return ChatOpenAI(
        model=settings.chat_model,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(key),
        timeout=settings.model_timeout_s,
        max_retries=settings.model_max_retries,
        extra_body={
            "reasoning": {"effort": settings.reasoning_effort},
            "provider": PROVIDER_PREFERENCES,
        },
    )


def scripted_model_path(environ: Mapping[str, str] | None = None) -> Path | None:
    env = environ if environ is not None else os.environ
    raw = env.get(SCRIPTED_MODEL_ENV)
    if not raw or not raw.strip():
        return None
    return Path(raw)


def build_model(
    settings: AgentSettings, environ: Mapping[str, str] | None = None
) -> ChatOpenAI | ScriptedModel:
    path = scripted_model_path(environ)
    if path is not None:
        return ScriptedModel(load_scripted_turns(path))
    return build_chat_model(settings, environ)


__all__ = [
    "OPENROUTER_API_KEY_ENV",
    "OPENROUTER_BASE_URL",
    "PROVIDER_PREFERENCES",
    "SCRIPTED_MODEL_ENV",
    "build_chat_model",
    "build_model",
    "scripted_model_path",
]
