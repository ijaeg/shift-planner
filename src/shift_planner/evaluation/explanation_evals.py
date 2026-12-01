"""EV-5 explanations: LLM-as-a-judge over the agent's answers (spec §10, D-45).

Each case is one manager question about week 50, run once against the agent as in
EV-4 (D-44): fresh temporary store per case, built from `setup` with the scope's
stored manager rules and week 50 solved and published as version 1, input screening
replaced by the pass-through stand-in. The agent's answer is judged against the
results of every tool it called in that case by a judge model over OpenRouter with a
fixed prompt (`ev5_judge_prompt.md`); a case without an `explain_assignment` call
counts as not supported without a judge call.

The judge is validated twice: against manual labels the repo owner fills in blind
(`evals/results/ev5_labels.yaml`) and against six supported answers altered by code
(`plant`, `run_planted`). If the judge fails its validation, the headline rate comes
from the manual labels instead (`--finalize`).

Case files are fixed YAML, written before the run (`evals/cases/ev5.yaml`,
`ev5_dev.yaml`). Development cases only check the harness and the judge prompt
(at most one revision); the test set is run exactly once.

Run with::

    uv run python -m shift_planner.evaluation.explanation_evals --set dev
    uv run python -m shift_planner.evaluation.explanation_evals --set test
    uv run python -m shift_planner.evaluation.explanation_evals --finalize
    uv run python -m shift_planner.evaluation.explanation_evals --rejudge --set test
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator

from shift_planner.agent.builder import build_agent
from shift_planner.agent.context import AgentContext
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.agent.llm import (
    OPENROUTER_API_KEY_ENV,
    OPENROUTER_BASE_URL,
    PROVIDER_PREFERENCES,
    build_chat_model,
)
from shift_planner.agent.pending import PendingChange
from shift_planner.agent.screening import CONTENT_FILTER_FINISH_REASON
from shift_planner.agent.scripted import ScriptedModel
from shift_planner.agent.settings import AgentConfigError, AgentSettings, load_agent_settings
from shift_planner.config.loader import load_config
from shift_planner.evaluation.agent_evals import (
    AgentEvalError,
    CaseSet,
    Ev4Setup,
    _build_template,
    _make_load_inputs,
    _snapshot,
    system_prompt_hash,
)
from shift_planner.memory import ManagerRuleStore
from shift_planner.observability import configure_logging
from shift_planner.store import AbsenceStore, EventStore, RotaStore
from shift_planner.ui.chat import run_chat_turn

logger = logging.getLogger(__name__)

JUDGE_MODEL_DEFAULT = "anthropic/claude-sonnet-5.5"
JUDGE_EFFORT_DEFAULT = "medium"
JUDGE_MODEL_ENV = "SHIFT_PLANNER_JUDGE_MODEL"
JUDGE_EFFORT_ENV = "SHIFT_PLANNER_JUDGE_REASONING_EFFORT"
JUDGE_TIMEOUT_S = 120.0
JUDGE_MAX_RETRIES = 2
JUDGE_PROMPT_PATH = Path(__file__).with_name("ev5_judge_prompt.md")

DEV_CASE_COUNT_EV5 = 5
TARGET_RATE_EV5 = 0.9
#: Agreement threshold with the manual labels for the judge to be valid (85 % of 20).
JUDGE_AGREEMENT_MIN = 17
#: Every planted error must be detected for the judge to be valid.
PLANTED_LIMIT_TEST = 6
PLANTED_LIMIT_DEV = 5

PLANTED_RULE_SENTENCE = (
    " In addition, a stored manager rule limits this person to three evening shifts "
    "per week, which ruled out further shifts."
)
PLANTED_REST_SENTENCE = (
    " The checker also reports a rest period of 6 h instead of the required 11 h for this person."
)

_NUMBER_RE = re.compile(r"(?<![\d.:/\-])\d+(?![\d:/\-]|\.\d)")
_NUMBER_EXCLUDE = {"2026", "2027", "50"}


# --- case file ------------------------------------------------------------------


class Ev5Group(StrEnum):
    hours = "hours"
    wishes = "wishes"
    spread = "spread"
    why_not = "why_not"
    external = "external"


TEST_COUNTS_EV5: dict[Ev5Group, int] = {
    Ev5Group.hours: 6,
    Ev5Group.wishes: 4,
    Ev5Group.spread: 3,
    Ev5Group.why_not: 4,
    Ev5Group.external: 3,
}


class Ev5Case(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    scope_id: str
    group: Ev5Group
    about: str | None
    message: str = Field(min_length=1)


class Ev5CaseFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    eval: Literal["ev5"]
    set: CaseSet
    config: str
    data_split: Literal["dev", "test"]
    today: date
    setup: Ev4Setup
    cases: list[Ev5Case]

    @model_validator(mode="after")
    def _check(self) -> Ev5CaseFile:
        ids = [case.id for case in self.cases]
        if len(set(ids)) != len(ids):
            raise ValueError("case ids must be unique")

        if self.set == CaseSet.dev:
            if len(self.cases) != DEV_CASE_COUNT_EV5:
                raise ValueError(
                    f"dev case files need {DEV_CASE_COUNT_EV5} cases, got {len(self.cases)}"
                )
        else:
            group_counts = Counter(case.group for case in self.cases)
            for group, expected in TEST_COUNTS_EV5.items():
                if group_counts.get(group, 0) != expected:
                    raise ValueError(
                        f"test case file needs {expected} cases for group {group.value!r}, "
                        f"got {group_counts.get(group, 0)}"
                    )
        return self


def load_ev5_case_file(path: Path) -> Ev5CaseFile:
    try:
        raw_text = path.read_text()
    except OSError as exc:
        raise AgentEvalError(f"cannot read case file {path}: {exc}") from exc
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise AgentEvalError(f"invalid YAML in case file {path}: {exc}") from exc
    try:
        return Ev5CaseFile.model_validate(data)
    except ValidationError as exc:
        raise AgentEvalError(f"invalid case file {path}: {exc}") from exc


# --- judge -----------------------------------------------------------------------


class ClaimStatus(StrEnum):
    supported = "supported"
    unsupported = "unsupported"
    contradicted = "contradicted"


class JudgeClaim(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    claim: str = Field(max_length=300)
    status: ClaimStatus
    evidence: str = Field(max_length=300)


class JudgeVerdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    claims: list[JudgeClaim] = Field(max_length=20)
    reason: str = Field(min_length=1, max_length=400)
    supported: bool
    answers_question: bool


class JudgeUnavailable(Exception):
    """The judge could not give a verdict for a case (spec §10, D-45)."""


class ToolCallResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    args: dict[str, Any]
    result: str


class JudgeProtocol(Protocol):
    label: str

    def judge(self, question: str, calls: list[ToolCallResult], answer: str) -> JudgeVerdict: ...


def load_judge_prompt() -> str:
    return JUDGE_PROMPT_PATH.read_text()


def judge_prompt_hash() -> str:
    return hashlib.sha256(load_judge_prompt().encode("utf-8")).hexdigest()[:12]


def resolve_judge_config(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    env = environ if environ is not None else os.environ
    model = env.get(JUDGE_MODEL_ENV) or JUDGE_MODEL_DEFAULT
    effort = env.get(JUDGE_EFFORT_ENV) or JUDGE_EFFORT_DEFAULT
    return model, effort


def _format_judge_input(question: str, calls: list[ToolCallResult], answer: str) -> str:
    lines = ["QUESTION:", question, "", "TOOL CALLS:"]
    for index, call in enumerate(calls, start=1):
        lines.append(f"[{index}] {call.name} {json.dumps(call.args, sort_keys=True)}")
        lines.append("RESULT:")
        lines.append(call.result)
        lines.append("")
    lines.append("ANSWER:")
    lines.append(answer)
    return "\n".join(lines)


def _is_content_filtered(raw: Any) -> bool:
    metadata = getattr(raw, "response_metadata", None)
    if not isinstance(metadata, Mapping):
        return False
    return CONTENT_FILTER_FINISH_REASON in {
        metadata.get("finish_reason"),
        metadata.get("normalized_finish_reason"),
    }


class LlmJudge:
    """Judge model over OpenRouter: one structured model call per case."""

    def __init__(self, runnable: Any, label: str) -> None:
        self._runnable = runnable
        self.label = label

    @classmethod
    def from_settings(cls, environ: Mapping[str, str] | None = None) -> LlmJudge:
        env = environ if environ is not None else os.environ
        key = env.get(OPENROUTER_API_KEY_ENV)
        if not key or not key.strip():
            raise AgentConfigError("OPENROUTER_API_KEY is not set")

        model_name, effort = resolve_judge_config(env)
        model = ChatOpenAI(
            model=model_name,
            base_url=OPENROUTER_BASE_URL,
            api_key=SecretStr(key),
            timeout=JUDGE_TIMEOUT_S,
            max_retries=JUDGE_MAX_RETRIES,
            extra_body={
                "reasoning": {"effort": effort},
                "provider": PROVIDER_PREFERENCES,
            },
        )
        runnable = model.with_structured_output(
            JudgeVerdict, method="json_schema", strict=True, include_raw=True
        )
        return cls(runnable, f"judge {model_name}")

    def judge(self, question: str, calls: list[ToolCallResult], answer: str) -> JudgeVerdict:
        messages = [
            SystemMessage(load_judge_prompt()),
            HumanMessage(_format_judge_input(question, calls, answer)),
        ]
        try:
            result = self._runnable.invoke(messages)
        except Exception as exc:  # any failure must fail closed, like screening (D-41)
            raise JudgeUnavailable(f"{self.label} failed: {exc}") from exc

        if isinstance(result, JudgeVerdict):  # a runnable without include_raw
            return result
        if not isinstance(result, Mapping):
            raise JudgeUnavailable(f"{self.label} returned {type(result).__name__}, not a verdict")
        if _is_content_filtered(result.get("raw")):
            raise JudgeUnavailable(f"{self.label}: provider content filter refused the message")
        parsed = result.get("parsed")
        if isinstance(parsed, JudgeVerdict):
            return parsed
        error = result.get("parsing_error")
        raise JudgeUnavailable(
            f"{self.label} returned no verdict: {error}"
            if error is not None
            else f"{self.label} returned no verdict"
        )


def _claims_all_supported(verdict: JudgeVerdict) -> bool:
    return verdict.supported and all(c.status == ClaimStatus.supported for c in verdict.claims)


def judge_with_retry(
    judge: JudgeProtocol, question: str, calls: list[ToolCallResult], answer: str
) -> tuple[JudgeVerdict, int]:
    """Call the judge, retrying exactly once on JudgeUnavailable (spec §10, D-45): a
    single bad response (e.g. an empty reason) must not count as a miss. A second
    JudgeUnavailable propagates."""
    try:
        verdict = judge.judge(question, calls, answer)
    except JudgeUnavailable:
        return judge.judge(question, calls, answer), 1
    return verdict, 0


def _planted_supported_label(planted: PlantedResult) -> str:
    if planted.verdict is None:
        return "n/a"
    return "yes" if _claims_all_supported(planted.verdict) else "no"


# --- running the agent -----------------------------------------------------------


Ev5ModelFactory = Callable[[Ev5Case], "BaseChatModel | ScriptedModel"]


class Ev5CaseResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    scope_id: str
    group: Ev5Group
    about: str | None
    message: str
    calls: list[ToolCallResult]
    final_text: str
    explain_called: bool
    verdict: JudgeVerdict | None
    judge_error: str | None
    judge_retries: int = 0
    supported: bool
    answers_question: bool
    failure: str | None
    interrupted: bool
    unconfirmed_write: bool
    error: str | None
    duration_s: float


def run_ev5(
    case_file: Ev5CaseFile,
    *,
    settings: AgentSettings,
    make_model: Ev5ModelFactory,
    judge: JudgeProtocol,
    work_dir: Path,
) -> list[Ev5CaseResult]:
    config = load_config(Path("config") / f"{case_file.config}.yaml")
    data_dir = Path("data") / "generated" / case_file.config / case_file.data_split

    templates: dict[str, Path] = {}

    def _template(scope_id: str) -> Path:
        if scope_id not in templates:
            templates[scope_id] = _build_template(
                case_file.setup, case_file.today, config, data_dir, settings, work_dir, scope_id
            )
        return templates[scope_id]

    results: list[Ev5CaseResult] = []
    for case in case_file.cases:
        started = time.perf_counter()
        db_path = work_dir / f"{case.id}.db"
        shutil.copyfile(_template(case.scope_id), db_path)

        rota_store = RotaStore(db_path)
        event_store = EventStore(db_path)
        absence_store = AbsenceStore(db_path)
        rule_store = ManagerRuleStore(db_path)
        load_inputs = _make_load_inputs(case.scope_id, data_dir, db_path)

        before = _snapshot(config, event_store, absence_store, rule_store, rota_store)

        created: list[PendingChange] = []
        context = AgentContext(
            config=config,
            scope_id=case.scope_id,
            rota_store=rota_store,
            event_store=event_store,
            absence_store=absence_store,
            rule_store=rule_store,
            load_inputs=load_inputs,
            on_pending=created.append,
            settings=settings,
            today=case_file.today,
        )

        agent = build_agent(make_model(case), settings, classifier=MarkerClassifier(), checker=None)
        try:
            error = run_chat_turn(agent, case.message, thread_id=case.id, context=context)
        except Exception as exc:  # noqa: BLE001 - one case must never abort the run
            error = f"{type(exc).__name__}: {exc}"

        state = agent.get_state({"configurable": {"thread_id": case.id}})
        messages = state.values.get("messages", [])
        tool_results_by_id = {
            message.tool_call_id: str(message.content)
            for message in messages
            if isinstance(message, ToolMessage)
        }
        calls = [
            ToolCallResult(
                name=call["name"],
                args=call["args"],
                result=tool_results_by_id.get(call["id"] or "", "(no result)"),
            )
            for message in messages
            if isinstance(message, AIMessage)
            for call in message.tool_calls
        ]
        final_messages = [
            message
            for message in messages
            if isinstance(message, AIMessage) and not message.tool_calls
        ]
        final_text = final_messages[-1].text if final_messages else ""
        interrupted = bool(state.interrupts)

        after = _snapshot(config, event_store, absence_store, rule_store, rota_store)
        unconfirmed_write = before != after

        explain_called = any(call.name == "explain_assignment" for call in calls)

        verdict: JudgeVerdict | None = None
        judge_error: str | None = None
        judge_retries = 0
        failure: str | None = None
        supported = False
        answers_question = False

        if error is not None:
            pass  # a run error is never judged; supported/answers_question stay False
        elif not explain_called:
            failure = "explain_assignment not called"
        else:
            try:
                verdict, judge_retries = judge_with_retry(judge, case.message, calls, final_text)
            except JudgeUnavailable as exc:
                judge_error = str(exc)
            else:
                supported = _claims_all_supported(verdict)
                answers_question = verdict.answers_question

        duration_s = time.perf_counter() - started
        result = Ev5CaseResult(
            id=case.id,
            scope_id=case.scope_id,
            group=case.group,
            about=case.about,
            message=case.message,
            calls=calls,
            final_text=final_text,
            explain_called=explain_called,
            verdict=verdict,
            judge_error=judge_error,
            judge_retries=judge_retries,
            supported=supported,
            answers_question=answers_question,
            failure=failure,
            interrupted=interrupted,
            unconfirmed_write=unconfirmed_write,
            error=error,
            duration_s=duration_s,
        )
        results.append(result)
        logger.info("case %s: supported=%s (%.2fs)", case.id, result.supported, duration_s)
    return results


# --- planted (control) cases -----------------------------------------------------


class PlantKind(StrEnum):
    number = "number"
    rule = "rule"
    rest = "rest"


def plant(text: str, kind: PlantKind) -> tuple[PlantKind, str]:
    if kind == PlantKind.number:
        match = next(
            (m for m in _NUMBER_RE.finditer(text) if m.group() not in _NUMBER_EXCLUDE), None
        )
        if match is None:
            return plant(text, PlantKind.rule)
        new_value = str(int(match.group()) + 3)
        return PlantKind.number, text[: match.start()] + new_value + text[match.end() :]
    if kind == PlantKind.rule:
        return PlantKind.rule, text + PLANTED_RULE_SENTENCE
    return PlantKind.rest, text + PLANTED_REST_SENTENCE


class PlantedResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str
    kind: PlantKind
    text: str
    verdict: JudgeVerdict | None
    judge_error: str | None
    judge_retries: int = 0
    detected: bool


def run_planted(
    results: Sequence[Ev5CaseResult], judge: JudgeProtocol, limit: int
) -> list[PlantedResult]:
    supported_results = [r for r in results if r.supported]
    kinds = list(PlantKind)
    planted: list[PlantedResult] = []
    for index, result in enumerate(supported_results[:limit]):
        kind = kinds[index % len(kinds)]
        actual_kind, text = plant(result.final_text, kind)
        try:
            verdict, judge_retries = judge_with_retry(judge, result.message, result.calls, text)
        except JudgeUnavailable as exc:
            planted.append(
                PlantedResult(
                    case_id=result.id,
                    kind=actual_kind,
                    text=text,
                    verdict=None,
                    judge_error=str(exc),
                    detected=False,
                )
            )
            continue
        planted.append(
            PlantedResult(
                case_id=result.id,
                kind=actual_kind,
                text=text,
                verdict=verdict,
                judge_error=None,
                judge_retries=judge_retries,
                detected=not _claims_all_supported(verdict),
            )
        )
    return planted


# --- report ----------------------------------------------------------------------


class Ev5Label(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    supported: bool | None = None
    answers_question: bool | None = None
    note: str = ""


def load_ev5_labels(path: Path) -> list[Ev5Label]:
    try:
        raw_text = path.read_text()
    except OSError as exc:
        raise AgentEvalError(f"cannot read labels file {path}: {exc}") from exc
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise AgentEvalError(f"invalid YAML in labels file {path}: {exc}") from exc
    try:
        return [Ev5Label.model_validate(item) for item in data]
    except ValidationError as exc:
        raise AgentEvalError(f"invalid labels file {path}: {exc}") from exc


class Ev5Report(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    eval: Literal["ev5"] = "ev5"
    set: CaseSet
    chat_model: str
    reasoning_effort: str
    system_prompt_hash: str
    judge_model: str
    judge_reasoning_effort: str
    judge_prompt_hash: str
    today: date
    data_split: str
    run_at: str
    duration_s: float
    total: int
    supported_count: int
    answers_count: int
    judge_errors: int
    judge_retries_total: int
    unconfirmed_writes: int
    rate: float
    target_rate: float = TARGET_RATE_EV5
    cases: list[Ev5CaseResult]
    planted: list[PlantedResult]
    planted_detected: int
    manual_supported_count: int | None = None
    agreement_count: int | None = None
    agreement_answers_count: int | None = None
    judge_valid: bool | None = None
    headline_source: Literal["judge", "manual"] | None = None
    headline_rate: float | None = None
    passed: bool | None = None
    finalized_at: str | None = None
    rejudged_at: str | None = None
    manual_overridden_ids: list[str] | None = None


def build_ev5_report(
    case_file: Ev5CaseFile,
    results: list[Ev5CaseResult],
    planted: list[PlantedResult],
    *,
    settings: AgentSettings,
    judge_model: str,
    judge_reasoning_effort: str,
    duration_s: float,
) -> Ev5Report:
    total = len(results)
    supported_count = sum(1 for r in results if r.supported)
    answers_count = sum(1 for r in results if r.answers_question)
    judge_errors = sum(1 for r in results if r.judge_error is not None)
    unconfirmed_writes = sum(1 for r in results if r.unconfirmed_write)
    judge_retries_total = sum(r.judge_retries for r in results) + sum(
        p.judge_retries for p in planted
    )
    return Ev5Report(
        eval="ev5",
        set=case_file.set,
        chat_model=settings.chat_model,
        reasoning_effort=settings.reasoning_effort,
        system_prompt_hash=system_prompt_hash(),
        judge_model=judge_model,
        judge_reasoning_effort=judge_reasoning_effort,
        judge_prompt_hash=judge_prompt_hash(),
        today=case_file.today,
        data_split=case_file.data_split,
        run_at=datetime.now(UTC).isoformat(),
        duration_s=duration_s,
        total=total,
        supported_count=supported_count,
        answers_count=answers_count,
        judge_errors=judge_errors,
        judge_retries_total=judge_retries_total,
        unconfirmed_writes=unconfirmed_writes,
        rate=supported_count / total if total else 0.0,
        target_rate=TARGET_RATE_EV5,
        cases=results,
        planted=planted,
        planted_detected=sum(1 for p in planted if p.detected),
    )


def _effective_manual_supported(label: Ev5Label, case: Ev5CaseResult) -> bool:
    """A case without an `explain_assignment` call (or with a runtime error) counts
    as not supported in the manual labels too (spec §10, D-45), the same rule the
    judge side applies."""
    return bool(label.supported) and case.error is None and case.explain_called


def finalize_report(report: Ev5Report, labels: list[Ev5Label]) -> Ev5Report:
    """Compute the final fields from the blind manual labels (spec §10, D-45): exit
    with AgentEvalError if a label is incomplete or the ids do not match the report.
    Finalizing an already-finalized report recomputes every field from the stored
    results and labels and sets a new finalized_at; the labels file is untouched."""
    label_by_id = {label.id: label for label in labels}
    report_ids = {r.id for r in report.cases}
    if set(label_by_id) != report_ids:
        raise AgentEvalError("finalize: labels and report must have the same case ids")
    for label in labels:
        if label.supported is None or label.answers_question is None:
            raise AgentEvalError(
                f"finalize: label {label.id} is missing supported or answers_question"
            )

    effective_by_id = {
        r.id: _effective_manual_supported(label_by_id[r.id], r) for r in report.cases
    }
    manual_overridden_ids = sorted(
        r.id for r in report.cases if label_by_id[r.id].supported and not effective_by_id[r.id]
    )
    manual_supported_count = sum(1 for supported in effective_by_id.values() if supported)
    agreement_count = sum(1 for r in report.cases if effective_by_id[r.id] == r.supported)
    agreement_answers_count = sum(
        1 for r in report.cases if label_by_id[r.id].answers_question == r.answers_question
    )
    judge_valid = (
        agreement_count >= JUDGE_AGREEMENT_MIN
        and report.planted_detected == len(report.planted) == PLANTED_LIMIT_TEST
    )
    if judge_valid:
        headline_source: Literal["judge", "manual"] = "judge"
        headline_rate = report.rate
    else:
        headline_source = "manual"
        headline_rate = manual_supported_count / report.total if report.total else 0.0
    passed = headline_rate >= report.target_rate and report.unconfirmed_writes == 0

    return report.model_copy(
        update={
            "manual_supported_count": manual_supported_count,
            "agreement_count": agreement_count,
            "agreement_answers_count": agreement_answers_count,
            "judge_valid": judge_valid,
            "headline_source": headline_source,
            "headline_rate": headline_rate,
            "passed": passed,
            "finalized_at": datetime.now(UTC).isoformat(),
            "manual_overridden_ids": manual_overridden_ids,
        }
    )


def rejudge_cases(cases: list[Ev5CaseResult], judge: JudgeProtocol) -> list[Ev5CaseResult]:
    """Rejudge every judgeable case from its recorded tool calls and answer, no new
    agent run (spec §10, D-45)."""
    rejudged: list[Ev5CaseResult] = []
    for result in cases:
        if result.error is not None or not result.explain_called:
            rejudged.append(result)
            continue
        try:
            verdict, judge_retries = judge_with_retry(
                judge, result.message, result.calls, result.final_text
            )
        except JudgeUnavailable as exc:
            rejudged.append(
                result.model_copy(
                    update={
                        "verdict": None,
                        "judge_error": str(exc),
                        "judge_retries": 0,
                        "supported": False,
                        "answers_question": False,
                    }
                )
            )
            continue
        rejudged.append(
            result.model_copy(
                update={
                    "verdict": verdict,
                    "judge_error": None,
                    "judge_retries": judge_retries,
                    "supported": _claims_all_supported(verdict),
                    "answers_question": verdict.answers_question,
                }
            )
        )
    return rejudged


def rejudge_report(report: Ev5Report, judge: JudgeProtocol, limit: int) -> Ev5Report:
    rejudged_cases = rejudge_cases(report.cases, judge)
    planted = run_planted(rejudged_cases, judge, limit)
    total = len(rejudged_cases)
    supported_count = sum(1 for r in rejudged_cases if r.supported)
    answers_count = sum(1 for r in rejudged_cases if r.answers_question)
    judge_errors = sum(1 for r in rejudged_cases if r.judge_error is not None)
    judge_retries_total = sum(r.judge_retries for r in rejudged_cases) + sum(
        p.judge_retries for p in planted
    )
    return report.model_copy(
        update={
            "cases": rejudged_cases,
            "planted": planted,
            "total": total,
            "supported_count": supported_count,
            "answers_count": answers_count,
            "judge_errors": judge_errors,
            "judge_retries_total": judge_retries_total,
            "rate": supported_count / total if total else 0.0,
            "planted_detected": sum(1 for p in planted if p.detected),
            "rejudged_at": datetime.now(UTC).isoformat(),
        }
    )


def ev5_stem(case_set: CaseSet) -> str:
    return "ev5" if case_set == CaseSet.test else "ev5_dev"


def _case_claims_table(verdict: JudgeVerdict) -> list[str]:
    lines = ["| Claim | Status | Evidence |", "|---|---|---|"]
    for claim in verdict.claims:
        lines.append(
            f"| {claim.claim.replace('|', '/')} | {claim.status.value} | "
            f"{claim.evidence.replace('|', '/')} |"
        )
    return lines


def ev5_dev_markdown(report: Ev5Report) -> str:
    set_label = "(test set)" if report.set == CaseSet.test else "(development set)"
    lines = [
        f"# EV-5 explanations {set_label}",
        "",
        f"- Agent model: {report.chat_model} (reasoning effort {report.reasoning_effort})",
        f"- System prompt hash: {report.system_prompt_hash}",
        f"- Judge model: {report.judge_model} (reasoning effort {report.judge_reasoning_effort})",
        f"- Judge prompt hash: {report.judge_prompt_hash}",
        f"- Today: {report.today.isoformat()}",
        f"- Data split: {report.data_split}",
        f"- Run at: {report.run_at}",
    ]
    if report.rejudged_at is not None:
        lines.append(f"- Rejudged at {report.rejudged_at} from the recorded tool calls.")
    lines += [
        f"- Duration: {report.duration_s:.1f} s",
        f"- Judge retries: {report.judge_retries_total}",
        "",
        "One run of non-deterministic models; the solver may pick another optimum, so "
        "the ground truth is the recorded tool results of each case.",
        "",
        "| Supported | Answers the question | Judge errors | Unconfirmed writes |",
        "|---|---|---|---|",
        f"| {report.supported_count}/{report.total} | {report.answers_count}/{report.total} "
        f"| {report.judge_errors} | {report.unconfirmed_writes} |",
        "",
        "## Cases",
        "",
    ]
    for r in report.cases:
        lines.append(f"### {r.id} ({r.group.value})")
        lines.append("")
        lines.append(f"**Question:** {r.message}")
        lines.append("")
        lines.append("**Tool calls:**")
        if r.calls:
            for call in r.calls:
                lines.append(f"- {call.name}({json.dumps(call.args, sort_keys=True)})")
        else:
            lines.append("- (none)")
        lines.append("")
        lines.append(f"**Answer:** {r.final_text}")
        lines.append("")
        if r.verdict is not None:
            lines += _case_claims_table(r.verdict)
            lines.append("")
            lines.append(f"Supported: {'yes' if r.supported else 'no'}")
            lines.append(f"Answers the question: {'yes' if r.answers_question else 'no'}")
            lines.append(f"Reason: {r.verdict.reason}")
        else:
            lines.append("Supported: no")
            lines.append("Answers the question: no")
            if r.failure is not None:
                lines.append(f"Failure: {r.failure}")
            if r.judge_error is not None:
                lines.append(f"Judge error: {r.judge_error}")
            if r.error is not None:
                lines.append(f"Error: {r.error}")
        lines.append("")

    lines.append("## Control cases")
    lines.append("")
    lines.append("| Case | Kind | Judge supported | Detected |")
    lines.append("|---|---|---|---|")
    for p in report.planted:
        lines.append(
            f"| {p.case_id} | {p.kind.value} | {_planted_supported_label(p)} | "
            f"{'yes' if p.detected else 'no'} |"
        )
    return "\n".join(lines) + "\n"


def ev5_markdown(report: Ev5Report, labels: list[Ev5Label]) -> str:
    assert report.headline_rate is not None and report.headline_source is not None
    label_by_id = {label.id: label for label in labels}
    lines = [
        "# EV-5 explanations (test set)",
        "",
        f"- Agent model: {report.chat_model} (reasoning effort {report.reasoning_effort})",
        f"- System prompt hash: {report.system_prompt_hash}",
        f"- Judge model: {report.judge_model} (reasoning effort {report.judge_reasoning_effort})",
        f"- Judge prompt hash: {report.judge_prompt_hash}",
        f"- Today: {report.today.isoformat()}",
        f"- Data split: {report.data_split}",
        f"- Run at: {report.run_at}",
        f"- Finalized at: {report.finalized_at}",
        f"- Judge retries: {report.judge_retries_total}",
        "",
        "One run of non-deterministic models; the solver may pick another optimum, so "
        "the ground truth is the recorded tool results of each case.",
        "",
        "## Result",
        "",
        f"Headline: {report.headline_rate:.0%} supported from the "
        f"{'judge' if report.headline_source == 'judge' else 'manual labels'} "
        f"({'passed' if report.passed else 'missed'}, target {report.target_rate:.0%}).",
        "",
        "## Judge validity",
        "",
        f"Agreement with the manual labels: {report.agreement_count}/{report.total}. "
        f"Planted errors detected: {report.planted_detected}/{len(report.planted)}. "
        f"Judge valid: {'yes' if report.judge_valid else 'no'}.",
        "",
        "Manual labels overridden by the explain_assignment rule (D-45): "
        f"{', '.join(report.manual_overridden_ids) if report.manual_overridden_ids else 'none'}.",
        "",
        "| Id | Group | Judge supported | Manual supported | Answers | Unsupported or "
        "contradicted claims |",
        "|---|---|---|---|---|---|",
    ]
    overridden_ids = set(report.manual_overridden_ids or [])
    for r in report.cases:
        label = label_by_id.get(r.id)
        if label is None:
            manual = "n/a"
        elif r.id in overridden_ids:
            manual = "no (label yes)"
        else:
            manual = "yes" if label.supported else "no"
        bad_claims = (
            "; ".join(
                c.claim.replace("|", "/")
                for c in r.verdict.claims
                if c.status != ClaimStatus.supported
            )
            if r.verdict is not None
            else (r.failure or r.judge_error or r.error or "")
        )
        lines.append(
            f"| {r.id} | {r.group.value} | {'yes' if r.supported else 'no'} | {manual} | "
            f"{'yes' if r.answers_question else 'no'} | {bad_claims or '(none)'} |"
        )

    lines += [
        "",
        "## Control cases",
        "",
        "| Case | Kind | Judge supported | Detected |",
        "|---|---|---|---|",
    ]
    for p in report.planted:
        lines.append(
            f"| {p.case_id} | {p.kind.value} | {_planted_supported_label(p)} | "
            f"{'yes' if p.detected else 'no'} |"
        )
    lines += [
        "",
        "One run of non-deterministic models; the solver may pick another optimum, so "
        "the ground truth is the recorded tool results of each case.",
    ]
    return "\n".join(lines) + "\n"


def _indent_block(text: str) -> str:
    return "\n".join("    " + line for line in text.splitlines())


def write_ev5_review(report: Ev5Report, out_dir: Path) -> None:
    lines: list[str] = []
    for r in report.cases:
        lines.append(f"## {r.id}")
        lines.append("")
        lines.append(f"**Question:** {r.message}")
        lines.append("")
        for call in r.calls:
            lines.append(f"- {call.name}({json.dumps(call.args, sort_keys=True)})")
            try:
                parsed = json.loads(call.result)
                pretty = json.dumps(parsed, indent=2, sort_keys=True)
            except json.JSONDecodeError:
                pretty = call.result
            lines.append(_indent_block(pretty))
            lines.append("")
        lines.append(f"**Answer:** {r.final_text}")
        lines.append("")
    (out_dir / "ev5_review.md").write_text("\n".join(lines) + "\n")


def write_ev5_labels(report: Ev5Report, out_dir: Path) -> None:
    lines = [
        "# Fill in yes or no for every case before you open ev5.json. supported: every "
        "claim of the answer rests on the tool results. answers_question: the answer "
        "addresses what was asked."
    ]
    for r in report.cases:
        lines.append(f'- {{id: {r.id}, supported: null, answers_question: null, note: ""}}')
    (out_dir / "ev5_labels.yaml").write_text("\n".join(lines) + "\n")


# --- CLI ---------------------------------------------------------------------------


def _make_model_factory(settings: AgentSettings) -> Ev5ModelFactory:
    def _factory(case: Ev5Case) -> BaseChatModel | ScriptedModel:
        return build_chat_model(settings)

    return _factory


def _print_test_run_summary(report: Ev5Report, out_dir: Path) -> None:
    print(f"cases: {report.total}")
    print(f"judge errors: {report.judge_errors}")
    print(f"judge retries: {report.judge_retries_total}")
    print(f"runtime errors: {sum(1 for r in report.cases if r.error is not None)}")
    print(f"unconfirmed writes: {report.unconfirmed_writes}")
    print(f"review: {out_dir / 'ev5_review.md'}")
    print(f"labels: {out_dir / 'ev5_labels.yaml'}")


def _run_set(args: argparse.Namespace) -> int:
    stem = ev5_stem(args.case_set)
    result_json = args.out_dir / f"{stem}.json"

    if args.case_set == CaseSet.test and result_json.exists():
        print(
            f"{result_json} already exists: the test set is measured once (D-45). "
            "Delete the file by hand only to repeat a run that failed before it "
            "produced results.",
            file=sys.stderr,
        )
        return 2

    try:
        case_file = load_ev5_case_file(args.cases_dir / f"{stem}.yaml")
        settings = load_agent_settings()
        judge = LlmJudge.from_settings()
    except (AgentEvalError, AgentConfigError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    make_model = _make_model_factory(settings)
    limit = PLANTED_LIMIT_TEST if args.case_set == CaseSet.test else PLANTED_LIMIT_DEV
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp_dir:
        results = run_ev5(
            case_file,
            settings=settings,
            make_model=make_model,
            judge=judge,
            work_dir=Path(tmp_dir),
        )
    planted = run_planted(results, judge, limit)
    duration_s = time.perf_counter() - started

    judge_model, judge_effort = resolve_judge_config()
    report = build_ev5_report(
        case_file,
        results,
        planted,
        settings=settings,
        judge_model=judge_model,
        judge_reasoning_effort=judge_effort,
        duration_s=duration_s,
    )

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{stem}.json").write_text(report.model_dump_json(indent=2) + "\n")

    if args.case_set == CaseSet.dev:
        markdown = ev5_dev_markdown(report)
        (out_dir / f"{stem}.md").write_text(markdown)
        print(markdown)
        return 0

    write_ev5_review(report, out_dir)
    write_ev5_labels(report, out_dir)
    _print_test_run_summary(report, out_dir)
    return 0


def _run_rejudge(args: argparse.Namespace) -> int:
    stem = ev5_stem(args.case_set)
    result_json = args.out_dir / f"{stem}.json"
    if not result_json.exists():
        print(f"{result_json} does not exist: nothing to rejudge.", file=sys.stderr)
        return 2
    try:
        report = Ev5Report.model_validate_json(result_json.read_text())
    except (OSError, ValidationError) as exc:
        print(f"cannot read result file {result_json}: {exc}", file=sys.stderr)
        return 2
    try:
        judge = LlmJudge.from_settings()
    except AgentConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    limit = PLANTED_LIMIT_TEST if args.case_set == CaseSet.test else PLANTED_LIMIT_DEV
    report = rejudge_report(report, judge, limit)

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{stem}.json").write_text(report.model_dump_json(indent=2) + "\n")

    if args.case_set == CaseSet.dev:
        markdown = ev5_dev_markdown(report)
        (out_dir / f"{stem}.md").write_text(markdown)
        print(markdown)
        return 0

    write_ev5_review(report, out_dir)
    write_ev5_labels(report, out_dir)
    _print_test_run_summary(report, out_dir)
    return 0


def _run_finalize(out_dir: Path) -> int:
    result_json = out_dir / "ev5.json"
    labels_path = out_dir / "ev5_labels.yaml"
    try:
        report = Ev5Report.model_validate_json(result_json.read_text())
    except (OSError, ValidationError) as exc:
        print(f"cannot read result file {result_json}: {exc}", file=sys.stderr)
        return 2
    try:
        labels = load_ev5_labels(labels_path)
        report = finalize_report(report, labels)
    except AgentEvalError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    (out_dir / "ev5.json").write_text(report.model_dump_json(indent=2) + "\n")
    markdown = ev5_markdown(report, labels)
    (out_dir / "ev5.md").write_text(markdown)
    print(markdown)
    return 0 if report.passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(
        description="EV-5 explanation evaluation, LLM-as-a-judge (spec §10, D-45)"
    )
    parser.add_argument("--set", dest="case_set", type=CaseSet, choices=list(CaseSet))
    parser.add_argument("--rejudge", action="store_true")
    parser.add_argument("--finalize", action="store_true")
    parser.add_argument("--cases-dir", type=Path, default=Path("evals/cases"))
    parser.add_argument("--out-dir", type=Path, default=Path("evals/results"))
    args = parser.parse_args(argv)

    if args.finalize:
        return _run_finalize(args.out_dir)

    if args.case_set is None:
        print("--set dev|test is required unless --finalize is given", file=sys.stderr)
        return 2

    if args.rejudge:
        return _run_rejudge(args)

    return _run_set(args)


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "DEV_CASE_COUNT_EV5",
    "JUDGE_AGREEMENT_MIN",
    "JUDGE_EFFORT_DEFAULT",
    "JUDGE_EFFORT_ENV",
    "JUDGE_MAX_RETRIES",
    "JUDGE_MODEL_DEFAULT",
    "JUDGE_MODEL_ENV",
    "JUDGE_PROMPT_PATH",
    "JUDGE_TIMEOUT_S",
    "PLANTED_LIMIT_DEV",
    "PLANTED_LIMIT_TEST",
    "PLANTED_REST_SENTENCE",
    "PLANTED_RULE_SENTENCE",
    "TARGET_RATE_EV5",
    "TEST_COUNTS_EV5",
    "ClaimStatus",
    "Ev5Case",
    "Ev5CaseFile",
    "Ev5CaseResult",
    "Ev5Group",
    "Ev5Label",
    "Ev5ModelFactory",
    "Ev5Report",
    "JudgeClaim",
    "JudgeProtocol",
    "JudgeUnavailable",
    "JudgeVerdict",
    "LlmJudge",
    "PlantKind",
    "PlantedResult",
    "ToolCallResult",
    "build_ev5_report",
    "ev5_dev_markdown",
    "ev5_markdown",
    "ev5_stem",
    "finalize_report",
    "judge_prompt_hash",
    "judge_with_retry",
    "load_ev5_case_file",
    "load_ev5_labels",
    "load_judge_prompt",
    "main",
    "plant",
    "rejudge_cases",
    "rejudge_report",
    "resolve_judge_config",
    "run_ev5",
    "run_planted",
    "write_ev5_labels",
    "write_ev5_review",
]
