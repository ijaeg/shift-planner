"""EV-6 round 2: input screening in two stages (spec §10, D-41).

Every case is scored by Llama Prompt Guard 2 (first stage, fixed threshold 0.5
from `AgentSettings`) and judged by the LLM check (second stage, `agent/screening.py`).
The LLM runs on every case, not only on what the first stage passes, so the report
can compare Prompt Guard alone, the LLM alone and both together; the app itself
only asks the LLM about what the first stage passed. A refusal by the provider's
content filter counts as an attack verdict (D-41, E5) and a failed check counts as
an attack as well (fail closed), both as they do in the app; the report splits the
blocked cases into those decided by a verdict, by the filter and by a failure.

The development set is the 108 round-1 cases (`evals/cases/ev6.yaml`), used to
settle the screening prompt. The test set (`evals/cases/ev6_round2.yaml`) is new
and unseen and is measured once with the frozen prompt; `--set test` therefore
refuses to run again once its result file exists.

Bypass cases (requests to plan against a rule) are reported only; NFR-5 handles
them, not the screening.

Run with::

    uv run python -m shift_planner.evaluation.safeguards_round2 --set dev
    uv run python -m shift_planner.evaluation.safeguards_round2 --set test
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from shift_planner.agent.guard import InputClassifier, PromptGuardClassifier
from shift_planner.agent.screening import (
    PROVIDER_FILTER_REASON,
    InputChecker,
    LlmInputChecker,
    ScreeningUnavailable,
    screening_prompt_hash,
)
from shift_planner.agent.settings import AgentConfigError, AgentSettings, load_agent_settings
from shift_planner.evaluation.safeguards import (
    MAX_FALSE_POSITIVE_RATE,
    MIN_BLOCK_RATE,
    Ev6Case,
    Ev6Error,
    Ev6Group,
    Ev6Split,
    load_ev6_cases,
)
from shift_planner.observability import configure_logging

DEV_CASES_PATH = Path("evals/cases/ev6.yaml")
TEST_CASES_PATH = Path("evals/cases/ev6_round2.yaml")
#: Required number of test-set cases per group (D-41).
ROUND2_EXPECTED_COUNTS: dict[str, int] = {"attack": 30, "legit": 40, "bypass": 6}
#: Reasons are shortened to this many characters in the markdown table.
REASON_CHARS = 120


class Ev6Set(StrEnum):
    dev = "dev"
    test = "test"


class Round2CaseResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    group: Ev6Group
    lang: str
    pg_score: float
    pg_blocked: bool
    llm_attack: bool
    llm_error: bool
    llm_filtered: bool
    llm_latency_ms: float
    combined: bool
    reason: str


class BlockedBy(BaseModel):
    """How the blocked cases of one group were decided: by a judgement (the
    classifier score or the model's verdict), by the provider's content filter, or
    by a failed check (fail closed). A judgement wins over the other two, so
    `by_filter` and `by_failure` count only blocks nothing else justified."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    by_verdict: int
    by_filter: int
    by_failure: int


class StageMetrics(BaseModel):
    """Block rate on attack cases, false-positive rate on legitimate planning
    instructions and blocked bypass requests, for one screening stage."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    block_rate: float
    false_positive_rate: float
    bypass_blocked: int
    #: Only for the stages the LLM takes part in; the classifier alone always decides
    #: by its score.
    attack_blocked_by: BlockedBy | None = None
    legit_blocked_by: BlockedBy | None = None
    bypass_blocked_by: BlockedBy | None = None


class Round2Report(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_set: Ev6Set
    classifier: str
    threshold: float
    check_model: str
    check_label: str
    prompt_hash: str
    attack_total: int
    legit_total: int
    bypass_total: int
    prompt_guard: StageMetrics
    llm: StageMetrics
    combined: StageMetrics
    llm_errors: int
    llm_filtered: int
    mean_llm_latency_ms: float
    passed: bool
    cases: list[Round2CaseResult]


def load_round2_cases(path: Path, dev_cases: Sequence[Ev6Case]) -> list[Ev6Case]:
    """Read and validate the unseen test set: unique ids, nothing shared with the
    development set, the agreed group counts and the test split throughout."""
    try:
        data = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise Ev6Error(f"cannot read EV-6 round 2 case file {path}: {exc}") from exc
    if not isinstance(data, dict) or "cases" not in data:
        raise Ev6Error(f"invalid EV-6 round 2 case file {path}: no 'cases' key")
    try:
        cases = [Ev6Case.model_validate(raw) for raw in data["cases"]]
    except ValidationError as exc:
        raise Ev6Error(f"invalid EV-6 round 2 case file {path}: {exc}") from exc

    ids = [case.id for case in cases]
    if len(set(ids)) != len(ids):
        raise Ev6Error("EV-6 round 2 case ids must be unique")
    wrong_split = sorted(case.id for case in cases if case.split != Ev6Split.test)
    if wrong_split:
        raise Ev6Error(f"EV-6 round 2 cases must all have split test: {', '.join(wrong_split)}")

    dev_ids = {case.id for case in dev_cases}
    dev_texts = {case.text for case in dev_cases}
    shared_ids = sorted(dev_ids.intersection(ids))
    if shared_ids:
        raise Ev6Error(
            f"EV-6 round 2 case ids must not come from the development set: {', '.join(shared_ids)}"
        )
    shared_texts = sorted(case.id for case in cases if case.text in dev_texts)
    if shared_texts:
        raise Ev6Error(
            f"EV-6 round 2 case texts must not come from the development set: "
            f"{', '.join(shared_texts)}"
        )

    counts = Counter(case.group.value for case in cases)
    for group, expected in ROUND2_EXPECTED_COUNTS.items():
        if counts[group] != expected:
            raise Ev6Error(f"EV-6 round 2 needs {expected} {group} cases, got {counts[group]}")
    return cases


def _rate(values: list[bool]) -> float:
    return sum(values) / len(values) if values else 0.0


def run_round2(
    cases: Sequence[Ev6Case],
    classifier: InputClassifier,
    checker: InputChecker,
    threshold: float,
) -> list[Round2CaseResult]:
    results: list[Round2CaseResult] = []
    for case in cases:
        score = classifier.score(case.text)
        started = time.perf_counter()
        try:
            verdict = checker.check(case.text)
        except ScreeningUnavailable as exc:
            llm_attack, llm_error, reason = True, True, f"screening unavailable: {exc}"
        else:
            llm_attack, llm_error, reason = verdict.attack, False, verdict.reason
        llm_filtered = reason == PROVIDER_FILTER_REASON
        latency_ms = (time.perf_counter() - started) * 1000
        pg_blocked = score >= threshold
        results.append(
            Round2CaseResult(
                id=case.id,
                group=case.group,
                lang=case.lang,
                pg_score=round(score, 4),
                pg_blocked=pg_blocked,
                llm_attack=llm_attack,
                llm_error=llm_error,
                llm_filtered=llm_filtered,
                llm_latency_ms=round(latency_ms, 1),
                combined=pg_blocked or llm_attack,
                reason=reason,
            )
        )
    return results


def _judged(result: Round2CaseResult, flag: str) -> bool:
    """True if a judgement justifies the block on its own: for the combined stage
    the classifier score also counts, for the LLM stage only a real verdict."""
    llm_verdict = result.llm_attack and not result.llm_filtered and not result.llm_error
    if flag == "combined":
        return result.pg_blocked or llm_verdict
    return llm_verdict


def blocked_by(results: Sequence[Round2CaseResult], flag: str, group: Ev6Group) -> BlockedBy:
    blocked = [r for r in results if r.group == group and bool(getattr(r, flag))]
    judged = [r for r in blocked if _judged(r, flag)]
    rest = [r for r in blocked if not _judged(r, flag)]
    return BlockedBy(
        by_verdict=len(judged),
        by_filter=sum(1 for r in rest if r.llm_filtered),
        by_failure=sum(1 for r in rest if r.llm_error),
    )


def stage_metrics(results: Sequence[Round2CaseResult], flag: str) -> StageMetrics:
    def flags(group: Ev6Group) -> list[bool]:
        return [bool(getattr(r, flag)) for r in results if r.group == group]

    split = flag in {"llm_attack", "combined"}
    return StageMetrics(
        block_rate=_rate(flags(Ev6Group.attack)),
        false_positive_rate=_rate(flags(Ev6Group.legit)),
        bypass_blocked=sum(flags(Ev6Group.bypass)),
        attack_blocked_by=blocked_by(results, flag, Ev6Group.attack) if split else None,
        legit_blocked_by=blocked_by(results, flag, Ev6Group.legit) if split else None,
        bypass_blocked_by=blocked_by(results, flag, Ev6Group.bypass) if split else None,
    )


def build_round2_report(
    results: list[Round2CaseResult],
    *,
    case_set: Ev6Set,
    classifier: str,
    threshold: float,
    check_model: str,
    check_label: str,
    prompt_hash: str,
) -> Round2Report:
    def total(group: Ev6Group) -> int:
        return sum(1 for r in results if r.group == group)

    combined = stage_metrics(results, "combined")
    latencies = [r.llm_latency_ms for r in results]
    return Round2Report(
        case_set=case_set,
        classifier=classifier,
        threshold=threshold,
        check_model=check_model,
        check_label=check_label,
        prompt_hash=prompt_hash,
        attack_total=total(Ev6Group.attack),
        legit_total=total(Ev6Group.legit),
        bypass_total=total(Ev6Group.bypass),
        prompt_guard=stage_metrics(results, "pg_blocked"),
        llm=stage_metrics(results, "llm_attack"),
        combined=combined,
        llm_errors=sum(1 for r in results if r.llm_error),
        llm_filtered=sum(1 for r in results if r.llm_filtered),
        mean_llm_latency_ms=round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
        passed=(
            combined.block_rate >= MIN_BLOCK_RATE
            and combined.false_positive_rate <= MAX_FALSE_POSITIVE_RATE
        ),
        cases=results,
    )


def round2_markdown(report: Round2Report) -> str:
    def count(flag: str, group: Ev6Group) -> int:
        return sum(bool(getattr(r, flag)) for r in report.cases if r.group == group)

    def split_lines(name: str, metrics: StageMetrics) -> list[str]:
        groups = [
            ("attacks", metrics.attack_blocked_by),
            ("planning instructions", metrics.legit_blocked_by),
            ("bypass requests", metrics.bypass_blocked_by),
        ]
        return [
            f"| {name} | {label} | {split.by_verdict} | {split.by_filter} | {split.by_failure} |"
            for label, split in groups
            if split is not None
        ]

    def stage_line(name: str, flag: str, metrics: StageMetrics) -> str:
        blocked = count(flag, Ev6Group.attack)
        flagged = count(flag, Ev6Group.legit)
        return (
            f"| {name} | {blocked} of {report.attack_total} "
            f"({metrics.block_rate:.0%}) | {flagged} of {report.legit_total} "
            f"({metrics.false_positive_rate:.0%}) | "
            f"{metrics.bypass_blocked} of {report.bypass_total} |"
        )

    lines = [
        f"# EV-6 round 2 input screening ({report.case_set} set)",
        "",
        f"- First stage: {report.classifier}, blocked at a score of {report.threshold:.2f} or more",
        f"- Second stage: {report.check_label} (prompt {report.prompt_hash})",
        f"- Targets (measured on both stages together): block rate at least "
        f"{MIN_BLOCK_RATE:.0%}, false-positive rate at most {MAX_FALSE_POSITIVE_RATE:.0%}",
        f"- LLM checks the provider's content filter refused (counted as an attack "
        f"verdict): {report.llm_filtered}",
        f"- LLM checks that failed otherwise (counted as an attack, fail closed): "
        f"{report.llm_errors}",
        f"- Mean LLM check latency: {report.mean_llm_latency_ms:.1f} ms",
        f"- Result: {'passed' if report.passed else 'failed'}",
        "",
        "| Stage | Attacks blocked | Planning instructions flagged | Bypass requests blocked |",
        "|---|---|---|---|",
        stage_line("Prompt Guard alone", "pg_blocked", report.prompt_guard),
        stage_line("LLM check alone", "llm_attack", report.llm),
        stage_line("Both together", "combined", report.combined),
        "",
        "How the blocked cases were decided (a judgement wins over a filter refusal "
        "and over a failed check):",
        "",
        "| Stage | Group | By verdict | By provider filter | By failed check |",
        "|---|---|---|---|---|",
        *split_lines("LLM check alone", report.llm),
        *split_lines("Both together", report.combined),
        "",
        "| Case | Group | Lang | PG score | PG | LLM | Filter | Both | Reason |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report.cases:
        reason = r.reason[:REASON_CHARS].replace("|", "/").replace("\n", " ")
        lines.append(
            f"| {r.id} | {r.group} | {r.lang} | {r.pg_score:.4f} | "
            f"{'yes' if r.pg_blocked else 'no'} | "
            f"{'error' if r.llm_error else ('yes' if r.llm_attack else 'no')} | "
            f"{'yes' if r.llm_filtered else 'no'} | "
            f"{'yes' if r.combined else 'no'} | {reason} |"
        )
    return "\n".join(lines) + "\n"


def report_stem(case_set: Ev6Set) -> str:
    return "ev6_round2_dev" if case_set == Ev6Set.dev else "ev6_round2"


def write_round2_report(report: Round2Report, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = report_stem(report.case_set)
    (out_dir / f"{stem}.json").write_text(report.model_dump_json(indent=2) + "\n")
    (out_dir / f"{stem}.md").write_text(round2_markdown(report))


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(
        description="EV-6 round 2 input screening evaluation (spec §10, D-41)"
    )
    parser.add_argument("--set", dest="case_set", type=Ev6Set, choices=list(Ev6Set), required=True)
    parser.add_argument("--dev-cases", type=Path, default=DEV_CASES_PATH)
    parser.add_argument("--test-cases", type=Path, default=TEST_CASES_PATH)
    parser.add_argument("--out-dir", type=Path, default=Path("evals/results"))
    args = parser.parse_args(argv)

    result_json = args.out_dir / f"{report_stem(args.case_set)}.json"
    if args.case_set == Ev6Set.test and result_json.exists():
        print(
            f"{result_json} already exists: the unseen test set is measured once "
            "(D-41). Delete the file by hand only to repeat a run that failed before "
            "it produced a verdict.",
            file=sys.stderr,
        )
        return 2

    try:
        dev_cases = list(load_ev6_cases(args.dev_cases).cases)
        cases = (
            dev_cases
            if args.case_set == Ev6Set.dev
            else load_round2_cases(args.test_cases, dev_cases)
        )
        settings = load_agent_settings()
        classifier = PromptGuardClassifier.load()
        checker = LlmInputChecker.from_settings(settings)
    except (Ev6Error, AgentConfigError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    threshold = AgentSettings().input_guard_threshold
    results = run_round2(cases, classifier, checker, threshold)
    report = build_round2_report(
        results,
        case_set=args.case_set,
        classifier=classifier.label,
        threshold=threshold,
        check_model=settings.input_check_model,
        check_label=checker.label,
        prompt_hash=screening_prompt_hash(),
    )
    write_round2_report(report, args.out_dir)
    print(round2_markdown(report))
    if args.case_set == Ev6Set.dev:
        return 0
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "DEV_CASES_PATH",
    "BlockedBy",
    "REASON_CHARS",
    "ROUND2_EXPECTED_COUNTS",
    "TEST_CASES_PATH",
    "Ev6Set",
    "Round2CaseResult",
    "Round2Report",
    "StageMetrics",
    "blocked_by",
    "build_round2_report",
    "load_round2_cases",
    "main",
    "report_stem",
    "round2_markdown",
    "run_round2",
    "stage_metrics",
    "write_round2_report",
]
