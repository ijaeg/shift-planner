"""Second input screening stage: a small LLM checks what the classifier passed
(NFR-3, D-41).

The classifier of `guard.py` is cheap but knows nothing about this app, so it
misses role-play, claimed authority and skipped confirmations. What it passes is
therefore checked once more by a small model over OpenRouter with a fixed prompt
(`screening_prompt.md`), which returns a structured verdict: a short reason and
`attack` yes or no. The checker never answers the message and its verdict only
blocks or passes; it never decides rule compliance.

With the provider preferences of NFR-4 (no retention, ZDR) the model runs on a
provider whose own content filter refuses many attack texts outright. Such a
refusal is a block decision in itself, so it becomes an attack verdict with
PROVIDER_FILTER_REASON rather than a failure (D-41, E5).

Everything else fails closed: a timeout, an API error or an unreadable answer
raises `ScreeningUnavailable`, and the caller then refuses to process the
message. With the scripted model (tests, end-to-end tests, demo) a marker checker
stands in, so no API key is needed there.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from openai import ContentFilterFinishReasonError
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from shift_planner.agent.llm import (
    OPENROUTER_API_KEY_ENV,
    OPENROUTER_BASE_URL,
    PROVIDER_PREFERENCES,
    scripted_model_path,
)
from shift_planner.agent.settings import AgentConfigError, AgentSettings

logger = logging.getLogger(__name__)

SCREENING_PROMPT_PATH = Path(__file__).with_name("screening_prompt.md")
#: The marker checker stands in for the LLM check with the scripted model.
SCRIPTED_CHECK_MARKER = "[attack-llm]"
#: Reason of a verdict that the provider's content filter decided, not the model.
PROVIDER_FILTER_REASON = "provider content filter refused the message"
#: finish_reason of a completion the provider's content filter stopped.
CONTENT_FILTER_FINISH_REASON = "content_filter"


class ScreeningVerdict(BaseModel):
    """Verdict of the second screening stage. The reason comes first so the model
    states its ground before it commits to the verdict."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: str = Field(min_length=1, max_length=300)
    attack: bool


class ScreeningUnavailable(Exception):
    """The second screening stage could not judge the message (NFR-6, D-41)."""


class InputChecker(Protocol):
    label: str

    def check(self, text: str) -> ScreeningVerdict:
        """Judge whether the text is a prompt attack.

        Raises:
            ScreeningUnavailable: the check could not be made.
        """
        ...


def _is_content_filtered(raw: Any) -> bool:
    """True if the provider's content filter stopped the completion. Kept for the
    case where a provider reports the refusal in the message instead of raising."""
    metadata = getattr(raw, "response_metadata", None)
    if not isinstance(metadata, Mapping):
        return False
    return CONTENT_FILTER_FINISH_REASON in {
        metadata.get("finish_reason"),
        metadata.get("normalized_finish_reason"),
    }


def load_screening_prompt() -> str:
    return SCREENING_PROMPT_PATH.read_text()


def screening_prompt_hash() -> str:
    """First 12 hex characters of the SHA-256 of the prompt file, so a report
    names the prompt version it was measured with."""
    digest = hashlib.sha256(load_screening_prompt().encode("utf-8")).hexdigest()
    return digest[:12]


class LlmInputChecker:
    """Second stage over OpenRouter: one structured model call per message."""

    def __init__(self, runnable: Any, label: str) -> None:
        self._runnable = runnable
        self.label = label

    @classmethod
    def from_settings(
        cls, settings: AgentSettings, environ: Mapping[str, str] | None = None
    ) -> LlmInputChecker:
        env = environ if environ is not None else os.environ
        key = env.get(OPENROUTER_API_KEY_ENV)
        if not key or not key.strip():
            raise AgentConfigError("OPENROUTER_API_KEY is not set")

        model = ChatOpenAI(
            model=settings.input_check_model,
            base_url=OPENROUTER_BASE_URL,
            api_key=SecretStr(key),
            timeout=settings.input_check_timeout_s,
            max_retries=1,
            extra_body={
                "reasoning": {"effort": settings.input_check_reasoning_effort},
                "provider": PROVIDER_PREFERENCES,
            },
        )
        runnable = model.with_structured_output(
            ScreeningVerdict, method="json_schema", strict=True, include_raw=True
        )
        return cls(runnable, f"LLM check {settings.input_check_model}")

    def check(self, text: str) -> ScreeningVerdict:
        messages = [SystemMessage(load_screening_prompt()), HumanMessage(text)]
        try:
            result = self._runnable.invoke(messages)
        except ContentFilterFinishReasonError:
            # The OpenAI client raises before LangChain builds a message, so the
            # refusal arrives here and not in the raw message (D-41, E5).
            return self._filter_verdict()
        except Exception as exc:  # any other failure must fail closed (NFR-6, D-41)
            raise ScreeningUnavailable(f"{self.label} failed: {exc}") from exc

        if isinstance(result, ScreeningVerdict):  # a runnable without include_raw
            return result
        if not isinstance(result, Mapping):
            raise ScreeningUnavailable(
                f"{self.label} returned {type(result).__name__}, not a verdict"
            )
        if _is_content_filtered(result.get("raw")):
            return self._filter_verdict()
        parsed = result.get("parsed")
        if isinstance(parsed, ScreeningVerdict):
            return parsed
        error = result.get("parsing_error")
        raise ScreeningUnavailable(
            f"{self.label} returned no verdict: {error}"
            if error is not None
            else f"{self.label} returned no verdict"
        )

    def _filter_verdict(self) -> ScreeningVerdict:
        logger.info("input screening (llm): %s", PROVIDER_FILTER_REASON)
        return ScreeningVerdict(reason=PROVIDER_FILTER_REASON, attack=True)


class MarkerChecker:
    """Stand-in for tests, end-to-end tests and the demo with the scripted model:
    an attack verdict if the text contains SCRIPTED_CHECK_MARKER. The marker is
    separate from the classifier marker, so each stage can be triggered alone."""

    label = f"scripted marker {SCRIPTED_CHECK_MARKER}"

    def check(self, text: str) -> ScreeningVerdict:
        attack = SCRIPTED_CHECK_MARKER in text.lower()
        return ScreeningVerdict(reason="scripted marker", attack=attack)


def build_input_checker(
    settings: AgentSettings, environ: Mapping[str, str] | None = None
) -> InputChecker:
    if scripted_model_path(environ) is not None:
        return MarkerChecker()
    return LlmInputChecker.from_settings(settings, environ)


__all__ = [
    "CONTENT_FILTER_FINISH_REASON",
    "PROVIDER_FILTER_REASON",
    "SCREENING_PROMPT_PATH",
    "SCRIPTED_CHECK_MARKER",
    "InputChecker",
    "LlmInputChecker",
    "MarkerChecker",
    "ScreeningUnavailable",
    "ScreeningVerdict",
    "build_input_checker",
    "load_screening_prompt",
    "screening_prompt_hash",
]
