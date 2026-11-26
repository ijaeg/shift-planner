"""OpenRouter model factory (FR-1, NFR-4, D-26)."""

from __future__ import annotations

import os
from collections.abc import Mapping

from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from shift_planner.agent.settings import AgentConfigError, AgentSettings

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_API_KEY_ENV = "OPENROUTER_API_KEY"
#: No data retention by the provider (NFR-4).
PROVIDER_PREFERENCES: dict[str, object] = {"data_collection": "deny", "zdr": True}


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


__all__ = [
    "OPENROUTER_API_KEY_ENV",
    "OPENROUTER_BASE_URL",
    "PROVIDER_PREFERENCES",
    "build_chat_model",
]
