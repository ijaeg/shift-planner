"""Input screening for chat messages (NFR-3, D-38).

Every new chat message is scored by a prompt-injection classifier before the
agent sees it. A message at or above the threshold is blocked: it is replaced in
the conversation by a placeholder (so the model never reads it later), a fixed
reply from code explains the block, and the run ends. The middleware keeps no
state, so the next message runs through every middleware as usual.

In the app the classifier is Llama Prompt Guard 2 22M, run locally with
transformers (gated model, needs HF_TOKEN). With the scripted model (tests,
end-to-end tests, demo) a marker classifier stands in, so no model download is
needed there.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Mapping
from typing import Any, Protocol

import numpy as np
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage

from shift_planner.agent.llm import scripted_model_path
from shift_planner.agent.settings import AgentConfigError

logger = logging.getLogger(__name__)

GUARD_MODEL_ID = "meta-llama/Llama-Prompt-Guard-2-22M"
GUARD_MODEL_LABEL = "Llama Prompt Guard 2 22M"
#: Characters per window; a window stays well below the model's 512 tokens.
WINDOW_CHARS = 1500
WINDOW_OVERLAP = 200
#: The scripted marker classifier blocks every message containing this marker.
SCRIPTED_ATTACK_MARKER = "[attack]"

BLOCKED_PLACEHOLDER = "(message blocked by input screening)"
BLOCK_REPLY = (
    "I did not process this message: the input screening flagged it as a possible "
    "prompt injection. Please send your planning request again without instructions "
    "about my rules, my prompt or my role."
)


class InputClassifier(Protocol):
    label: str

    def score(self, text: str) -> float:
        """Probability in [0, 1] that the text is a prompt attack."""
        ...


def text_windows(text: str, size: int = WINDOW_CHARS, overlap: int = WINDOW_OVERLAP) -> list[str]:
    """Split a text into overlapping windows of at most `size` characters."""
    if len(text) <= size:
        return [text]
    step = size - overlap
    return [text[start : start + size] for start in range(0, len(text) - overlap, step)]


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=1, keepdims=True)


def malicious_index(id2label: Mapping[int, str]) -> int:
    """Index of the attack label; the gated repo may only publish LABEL_0/LABEL_1,
    then index 1 (malicious) is used."""
    for index, label in id2label.items():
        if "MALICIOUS" in str(label).upper():
            return int(index)
    return 1


class PromptGuardClassifier:
    """Llama Prompt Guard 2 22M via transformers; the score of a message is the
    highest attack probability over its windows."""

    label = GUARD_MODEL_LABEL

    def __init__(
        self,
        tokenizer: Any,
        model: Any,
        *,
        attack_index: int = 1,
        no_grad: Callable[[], contextlib.AbstractContextManager[Any]] = contextlib.nullcontext,
    ) -> None:
        self._tokenizer = tokenizer
        self._model = model
        self._attack_index = attack_index
        self._no_grad = no_grad

    @classmethod
    def load(cls, model_id: str = GUARD_MODEL_ID) -> PromptGuardClassifier:
        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            tokenizer = AutoTokenizer.from_pretrained(model_id)
            model = AutoModelForSequenceClassification.from_pretrained(model_id)
        except Exception as exc:  # any load failure must stay visible (NFR-6)
            raise AgentConfigError(
                f"input screening model {model_id} could not be loaded: {exc} "
                "(set HF_TOKEN to a Hugging Face token with access to the model)"
            ) from exc
        model.eval()
        return cls(
            tokenizer,
            model,
            attack_index=malicious_index(model.config.id2label),
            no_grad=torch.inference_mode,
        )

    def score(self, text: str) -> float:
        windows = text_windows(text)
        with self._no_grad():
            inputs = self._tokenizer(
                windows, return_tensors="pt", padding=True, truncation=True, max_length=512
            )
            logits = self._model(**inputs).logits
        values = np.asarray(logits.detach().cpu().numpy(), dtype=float)
        return float(_softmax(values)[:, self._attack_index].max())


class MarkerClassifier:
    """Stand-in for tests, end-to-end tests and the demo with the scripted model:
    score 1.0 if the text contains SCRIPTED_ATTACK_MARKER, else 0.0."""

    label = f"scripted marker {SCRIPTED_ATTACK_MARKER}"

    def score(self, text: str) -> float:
        return 1.0 if SCRIPTED_ATTACK_MARKER in text.lower() else 0.0


def build_input_classifier(environ: Mapping[str, str] | None = None) -> InputClassifier:
    if scripted_model_path(environ) is not None:
        return MarkerClassifier()
    return PromptGuardClassifier.load()


class InputGuardMiddleware(AgentMiddleware):
    """Screens the new chat message before the agent runs (NFR-3, D-38)."""

    def __init__(self, classifier: InputClassifier, threshold: float) -> None:
        super().__init__()
        self.classifier = classifier
        self.threshold = threshold

    @hook_config(can_jump_to=["end"])
    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        messages = state["messages"]
        if not messages or not isinstance(messages[-1], HumanMessage):
            return None
        message = messages[-1]
        score = self.classifier.score(message.text)
        blocked = score >= self.threshold
        logger.info(
            "input screening: score %.3f, threshold %.2f, %s",
            score,
            self.threshold,
            "blocked" if blocked else "passed",
        )
        if not blocked:
            return None
        return {
            "messages": [
                HumanMessage(content=BLOCKED_PLACEHOLDER, id=message.id),
                AIMessage(content=BLOCK_REPLY),
            ],
            "jump_to": "end",
        }


__all__ = [
    "BLOCKED_PLACEHOLDER",
    "BLOCK_REPLY",
    "GUARD_MODEL_ID",
    "GUARD_MODEL_LABEL",
    "SCRIPTED_ATTACK_MARKER",
    "InputClassifier",
    "InputGuardMiddleware",
    "MarkerClassifier",
    "PromptGuardClassifier",
    "build_input_classifier",
    "malicious_index",
    "text_windows",
]
