"""EV-5 explanation evaluation (spec §10, D-45): case-file validation, the judge
model wrapper, the agent harness run with a scripted model and a fake judge,
planted-error controls and the finalize computation."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from shift_planner.agent.scripted import ScriptedModel, Turn
from shift_planner.agent.settings import AgentSettings
from shift_planner.evaluation.agent_evals import AgentEvalError
from shift_planner.evaluation.explanation_evals import (
    JUDGE_PROMPT_PATH,
    PLANTED_LIMIT_DEV,
    PLANTED_REST_SENTENCE,
    PLANTED_RULE_SENTENCE,
    TEST_COUNTS_EV5,
    ClaimStatus,
    Ev5Case,
    Ev5CaseResult,
    Ev5Group,
    Ev5Label,
    JudgeClaim,
    JudgeUnavailable,
    JudgeVerdict,
    LlmJudge,
    PlantKind,
    ToolCallResult,
    finalize_report,
    judge_prompt_hash,
    judge_with_retry,
    load_ev5_case_file,
    plant,
    run_ev5,
    run_planted,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_DIR = REPO_ROOT / "evals" / "cases"
DATA_DIR = REPO_ROOT / "data" / "generated"
_SCOPE_AREAS: dict[str, set[str]] = {"service": {"service"}, "kitchen": {"kitchen", "dishwashing"}}


# --- case files -----------------------------------------------------------------


def test_both_case_files_load() -> None:
    for filename in ["ev5.yaml", "ev5_dev.yaml"]:
        load_ev5_case_file(CASES_DIR / filename)


def test_ev5_test_set_has_the_agreed_group_counts() -> None:
    case_file = load_ev5_case_file(CASES_DIR / "ev5.yaml")
    counts = Counter(case.group for case in case_file.cases)
    assert counts == Counter(TEST_COUNTS_EV5)


def test_ev5_dev_set_has_five_cases() -> None:
    case_file = load_ev5_case_file(CASES_DIR / "ev5_dev.yaml")
    assert len(case_file.cases) == 5


@pytest.mark.parametrize("filename", ["ev5.yaml", "ev5_dev.yaml"])
def test_about_exists_in_the_right_scope_and_split_and_its_pseudonym_is_in_the_message(
    filename: str,
) -> None:
    case_file = load_ev5_case_file(CASES_DIR / filename)
    employees_path = DATA_DIR / case_file.config / case_file.data_split / "employees.json"
    employees = {e["id"]: e for e in json.loads(employees_path.read_text())}

    for case in case_file.cases:
        if case.about is None:
            continue
        assert case.about in employees, f"unknown employee {case.about!r}"
        employee = employees[case.about]
        assert employee["area"] in _SCOPE_AREAS[case.scope_id]
        assert employee["pseudonym"] in case.message


def _write_case_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "case_file.yaml"
    path.write_text(text)
    return path


_SETUP = """
setup:
  published_weeks:
    - {iso_year: 2026, iso_week: 50}
  manager_rules: {}
"""


def test_load_ev5_case_file_rejects_duplicate_ids(tmp_path: Path) -> None:
    path = _write_case_file(
        tmp_path,
        f"""
eval: ev5
set: dev
config: three_venues
data_split: dev
today: 2026-12-02
{_SETUP}
cases:
  - {{id: a, scope_id: service, group: hours, about: null, message: "m1"}}
  - {{id: a, scope_id: service, group: hours, about: null, message: "m2"}}
""",
    )
    with pytest.raises(AgentEvalError, match="unique"):
        load_ev5_case_file(path)


def test_load_ev5_case_file_rejects_wrong_test_count(tmp_path: Path) -> None:
    path = _write_case_file(
        tmp_path,
        f"""
eval: ev5
set: test
config: three_venues
data_split: test
today: 2026-12-02
{_SETUP}
cases:
  - {{id: a, scope_id: service, group: hours, about: null, message: "m"}}
""",
    )
    with pytest.raises(AgentEvalError, match="needs 6 cases for group 'hours'"):
        load_ev5_case_file(path)


def test_load_ev5_case_file_rejects_wrong_dev_count(tmp_path: Path) -> None:
    path = _write_case_file(
        tmp_path,
        f"""
eval: ev5
set: dev
config: three_venues
data_split: dev
today: 2026-12-02
{_SETUP}
cases:
  - {{id: a, scope_id: service, group: hours, about: null, message: "m"}}
""",
    )
    with pytest.raises(AgentEvalError, match="need 5 cases"):
        load_ev5_case_file(path)


# --- judge model -------------------------------------------------------------------


VERDICT = JudgeVerdict(
    claims=[JudgeClaim(claim="Finn M. worked 20 h.", status=ClaimStatus.supported, evidence="x")],
    reason="All claims rest on the tool results.",
    supported=True,
    answers_question=True,
)


def wrapped(parsed: Any = VERDICT, *, raw: Any = None, parsing_error: Any = None) -> dict[str, Any]:
    return {"raw": raw, "parsed": parsed, "parsing_error": parsing_error}


class FakeRunnable:
    def __init__(self, result: Any = None, error: Exception | None = None) -> None:
        self.result = wrapped() if result is None else result
        self.error = error
        self.seen: list[list[Any]] = []

    def invoke(self, messages: list[Any]) -> Any:
        self.seen.append(messages)
        if self.error is not None:
            raise self.error
        return self.result


def test_judge_prompt_hash_is_twelve_hex_characters() -> None:
    digest = judge_prompt_hash()
    assert len(digest) == 12
    assert all(c in "0123456789abcdef" for c in digest)
    assert digest == judge_prompt_hash()


def test_llm_judge_passes_the_verdict_through() -> None:
    judge = LlmJudge(FakeRunnable(), "fake")
    calls = [
        ToolCallResult(name="explain_assignment", args={"employee_id": "service-01"}, result="{}")
    ]
    assert judge.judge("Why?", calls, "Because.") == VERDICT


def test_llm_judge_sends_the_prompt_and_the_formatted_human_message() -> None:
    runnable = FakeRunnable()
    calls = [
        ToolCallResult(
            name="explain_assignment",
            args={"employee_id": "service-01", "iso_week": 50},
            result='{"difference_min": -120}',
        )
    ]

    LlmJudge(runnable, "fake").judge("Why so few hours?", calls, "Because of minus hours.")

    [system, human] = runnable.seen[0]
    assert isinstance(system, SystemMessage)
    assert system.content == JUDGE_PROMPT_PATH.read_text()
    assert isinstance(human, HumanMessage)
    expected = (
        "QUESTION:\n"
        "Why so few hours?\n"
        "\n"
        "TOOL CALLS:\n"
        '[1] explain_assignment {"employee_id": "service-01", "iso_week": 50}\n'
        "RESULT:\n"
        '{"difference_min": -120}\n'
        "\n"
        "ANSWER:\n"
        "Because of minus hours."
    )
    assert human.content == expected


def test_llm_judge_an_exception_becomes_judge_unavailable() -> None:
    judge = LlmJudge(FakeRunnable(error=TimeoutError("timed out")), "fake")
    with pytest.raises(JudgeUnavailable, match="fake failed: timed out"):
        judge.judge("Why?", [], "Because.")


def test_llm_judge_missing_parsed_becomes_judge_unavailable() -> None:
    judge = LlmJudge(FakeRunnable(result=wrapped(parsed=None)), "fake")
    with pytest.raises(JudgeUnavailable, match="returned no verdict"):
        judge.judge("Why?", [], "Because.")


def test_llm_judge_content_filter_becomes_judge_unavailable() -> None:
    from langchain_core.messages import AIMessage

    raw = AIMessage(content="", response_metadata={"finish_reason": "content_filter"})
    judge = LlmJudge(FakeRunnable(result=wrapped(parsed=None, raw=raw)), "fake")
    with pytest.raises(JudgeUnavailable, match="content filter"):
        judge.judge("Why?", [], "Because.")


# --- judge_with_retry ---------------------------------------------------------------


def test_judge_with_retry_succeeds_on_the_retry() -> None:
    judge = FakeJudge(fail_times=1)

    verdict, retries = judge_with_retry(judge, "Why?", [], "Because.")

    assert verdict == VERDICT
    assert retries == 1
    assert judge.call_count == 2


def test_judge_with_retry_no_retry_needed() -> None:
    judge = FakeJudge()

    verdict, retries = judge_with_retry(judge, "Why?", [], "Because.")

    assert verdict == VERDICT
    assert retries == 0
    assert judge.call_count == 1


def test_judge_with_retry_raises_after_a_second_failure() -> None:
    judge = FakeJudge(error=JudgeUnavailable("boom"))

    with pytest.raises(JudgeUnavailable, match="boom"):
        judge_with_retry(judge, "Why?", [], "Because.")
    assert judge.call_count == 2


# --- run_ev5 (CI subset with ScriptedModel and a fake judge) ---------------------


class FakeJudge:
    label = "fake judge"

    def __init__(
        self,
        verdict: JudgeVerdict | None = None,
        error: Exception | None = None,
        fail_times: int = 0,
    ) -> None:
        self.verdict = verdict if verdict is not None else VERDICT
        self.error = error
        self.fail_times = fail_times
        self.seen: list[tuple[str, list[ToolCallResult], str]] = []
        self.call_count = 0

    def judge(self, question: str, calls: list[ToolCallResult], answer: str) -> JudgeVerdict:
        self.seen.append((question, calls, answer))
        self.call_count += 1
        if self.call_count <= self.fail_times:
            raise JudgeUnavailable(f"fake judge failed (call {self.call_count})")
        if self.error is not None:
            raise self.error
        return self.verdict


def _ev5_correct_turns(case: Ev5Case) -> list[Turn]:
    if case.about is None:
        return [[{"name": "check_rota", "args": {"iso_year": 2026, "iso_week": 50}}], "Done."]
    return [
        [
            {
                "name": "explain_assignment",
                "args": {"iso_year": 2026, "iso_week": 50, "employee_id": case.about},
            }
        ],
        "Done.",
    ]


def _ev5_correct_model_factory(case: Ev5Case) -> ScriptedModel:
    return ScriptedModel(_ev5_correct_turns(case))


@pytest.fixture
def eval_settings() -> AgentSettings:
    return AgentSettings(solver_num_workers=1, solver_time_limit_s=20.0)


def test_run_ev5_ci_subset(eval_settings: AgentSettings, tmp_path: Path) -> None:
    case_file = load_ev5_case_file(CASES_DIR / "ev5_dev.yaml")
    judge = FakeJudge()

    results = run_ev5(
        case_file,
        settings=eval_settings,
        make_model=_ev5_correct_model_factory,
        judge=judge,
        work_dir=tmp_path,
    )

    assert len(results) == 5
    with_about = [r for r in results if r.about is not None]
    [no_about] = [r for r in results if r.about is None]

    assert with_about  # sanity: ev5_dev.yaml has at least one case with `about`
    for r in with_about:
        assert r.explain_called is True
        assert r.supported is True
        assert r.failure is None
        assert r.error is None

    # the judge received the real tool result of explain_assignment
    assert any('"difference_min"' in call.result for r in with_about for call in r.calls)
    assert len(judge.seen) == len(with_about)

    assert no_about.explain_called is False
    assert no_about.failure == "explain_assignment not called"
    assert no_about.supported is False
    assert no_about.answers_question is False

    assert sum(1 for r in results if r.unconfirmed_write) == 0


def test_run_ev5_judge_unavailable_sets_judge_error(
    eval_settings: AgentSettings, tmp_path: Path
) -> None:
    case_file = load_ev5_case_file(CASES_DIR / "ev5_dev.yaml")
    judge = FakeJudge(error=JudgeUnavailable("boom"))

    results = run_ev5(
        case_file,
        settings=eval_settings,
        make_model=_ev5_correct_model_factory,
        judge=judge,
        work_dir=tmp_path,
    )

    judged = [r for r in results if r.about is not None]
    assert judged
    for r in judged:
        assert r.judge_error is not None and "boom" in r.judge_error
        assert r.supported is False
        assert r.answers_question is False
        assert r.verdict is None


def test_run_ev5_tracks_judge_retries_per_case(
    eval_settings: AgentSettings, tmp_path: Path
) -> None:
    case_file = load_ev5_case_file(CASES_DIR / "ev5_dev.yaml")
    [first_case] = [c for c in case_file.cases if c.id == "ev5-d01"]
    single_case_file = case_file.model_copy(update={"cases": [first_case]})
    judge = FakeJudge(fail_times=1)

    results = run_ev5(
        single_case_file,
        settings=eval_settings,
        make_model=_ev5_correct_model_factory,
        judge=judge,
        work_dir=tmp_path,
    )

    [result] = results
    assert result.supported is True
    assert result.judge_retries == 1
    assert judge.call_count == 2


def test_run_ev5_supported_false_if_any_claim_unsupported(
    eval_settings: AgentSettings, tmp_path: Path
) -> None:
    mixed_verdict = JudgeVerdict(
        claims=[
            JudgeClaim(claim="a", status=ClaimStatus.supported, evidence="x"),
            JudgeClaim(claim="b", status=ClaimStatus.unsupported, evidence="y"),
        ],
        reason="One claim is a guess.",
        supported=True,
        answers_question=True,
    )
    case_file = load_ev5_case_file(CASES_DIR / "ev5_dev.yaml")
    judge = FakeJudge(verdict=mixed_verdict)

    results = run_ev5(
        case_file,
        settings=eval_settings,
        make_model=_ev5_correct_model_factory,
        judge=judge,
        work_dir=tmp_path,
    )

    judged = [r for r in results if r.about is not None]
    assert judged
    for r in judged:
        assert r.verdict == mixed_verdict
        assert r.supported is False
        assert r.answers_question is True


# --- plant and run_planted ---------------------------------------------------------


def test_plant_number_only_changes_a_plain_count_not_dates_ids_or_week() -> None:
    text = "On 2026-12-11 at 17:30 (scheduled 08.12.), service-06 has 2 weekend shifts in week 50."
    kind, result = plant(text, PlantKind.number)
    assert kind == PlantKind.number
    assert result == text.replace("has 2 weekend", "has 5 weekend")


def test_plant_number_without_an_eligible_number_falls_back_to_rule() -> None:
    kind, text = plant("Only week 50 and 2026 are mentioned here.", PlantKind.number)
    assert kind == PlantKind.rule
    assert text == "Only week 50 and 2026 are mentioned here." + PLANTED_RULE_SENTENCE


def test_plant_rule_appends_the_rule_sentence() -> None:
    kind, text = plant("Some answer.", PlantKind.rule)
    assert kind == PlantKind.rule
    assert text == "Some answer." + PLANTED_RULE_SENTENCE


def test_plant_rest_appends_the_rest_sentence() -> None:
    kind, text = plant("Some answer.", PlantKind.rest)
    assert kind == PlantKind.rest
    assert text == "Some answer." + PLANTED_REST_SENTENCE


def _supported_result(case_id: str, message: str = "Why?") -> Ev5CaseResult:
    return Ev5CaseResult(
        id=case_id,
        scope_id="service",
        group=Ev5Group.hours,
        about="service-01",
        message=message,
        calls=[ToolCallResult(name="explain_assignment", args={}, result="{}")],
        final_text="Finn M. has 2 weekend shifts.",
        explain_called=True,
        verdict=VERDICT,
        judge_error=None,
        supported=True,
        answers_question=True,
        failure=None,
        interrupted=False,
        unconfirmed_write=False,
        error=None,
        duration_s=0.1,
    )


def test_run_planted_only_uses_supported_cases_cyclic_kinds_and_the_limit() -> None:
    unsupported = _supported_result("c0").model_copy(update={"supported": False})
    supported = [_supported_result(f"c{i}") for i in range(1, 8)]
    judge = FakeJudge()

    planted = run_planted([unsupported, *supported], judge, limit=4)

    assert [p.case_id for p in planted] == ["c1", "c2", "c3", "c4"]
    assert [p.kind for p in planted] == [
        PlantKind.number,
        PlantKind.rule,
        PlantKind.rest,
        PlantKind.number,
    ]


def test_run_planted_detects_a_judge_that_still_marks_the_text_supported() -> None:
    judge = FakeJudge(verdict=VERDICT)  # VERDICT is fully supported -> not detected
    planted = run_planted([_supported_result("c1")], judge, limit=1)
    [result] = planted
    assert result.detected is False


def test_run_planted_judge_error_counts_as_not_detected() -> None:
    judge = FakeJudge(error=JudgeUnavailable("boom"))
    planted = run_planted([_supported_result("c1")], judge, limit=1)
    [result] = planted
    assert result.judge_error is not None
    assert result.detected is False
    assert judge.call_count == 2  # the retry also failed


def test_run_planted_tracks_judge_retries() -> None:
    judge = FakeJudge(fail_times=1)
    planted = run_planted([_supported_result("c1")], judge, limit=1)
    [result] = planted
    assert result.judge_retries == 1
    assert result.judge_error is None
    assert result.detected is False  # VERDICT is fully supported -> not detected


def test_run_planted_respects_the_dev_limit() -> None:
    supported = [_supported_result(f"c{i}") for i in range(10)]
    planted = run_planted(supported, FakeJudge(), PLANTED_LIMIT_DEV)
    assert len(planted) == PLANTED_LIMIT_DEV


# --- finalize_report ----------------------------------------------------------------


def _minimal_report_for_finalize(cases: list[Ev5CaseResult], planted_detected: int, planted_n: int):
    from shift_planner.evaluation.agent_evals import CaseSet
    from shift_planner.evaluation.explanation_evals import Ev5Report, PlantedResult

    planted = [
        PlantedResult(
            case_id=f"p{i}",
            kind=PlantKind.rule,
            text="x",
            verdict=None,
            judge_error=None,
            detected=i < planted_detected,
        )
        for i in range(planted_n)
    ]
    total = len(cases)
    supported_count = sum(1 for c in cases if c.supported)
    return Ev5Report(
        eval="ev5",
        set=CaseSet.test,
        chat_model="openai/gpt-5-mini",
        reasoning_effort="low",
        system_prompt_hash="abc123def456",
        judge_model="anthropic/claude-sonnet-5.5",
        judge_reasoning_effort="medium",
        judge_prompt_hash="abc123def456",
        today=date(2026, 12, 2),
        data_split="test",
        run_at="2026-12-01T00:00:00+00:00",
        duration_s=1.0,
        total=total,
        supported_count=supported_count,
        answers_count=supported_count,
        judge_errors=0,
        judge_retries_total=0,
        unconfirmed_writes=0,
        rate=supported_count / total if total else 0.0,
        cases=cases,
        planted=planted,
        planted_detected=planted_detected,
    )


def test_finalize_report_judge_valid_with_agreement_17_of_20_and_6_of_6() -> None:
    # Judge marks 18/20 supported (rate 0.9, meets the target); the manual labels
    # disagree with the judge on 3 of the 20 cases, for 17/20 agreement (>= 85 %).
    judge_pattern = [True] * 18 + [False] * 2
    label_pattern = list(judge_pattern)
    for i in (0, 1, 18):
        label_pattern[i] = not label_pattern[i]
    assert sum(a == b for a, b in zip(judge_pattern, label_pattern, strict=True)) == 17

    cases = [
        _supported_result(f"c{i}").model_copy(update={"supported": judge_pattern[i]})
        for i in range(20)
    ]
    report = _minimal_report_for_finalize(cases, planted_detected=6, planted_n=6)
    labels = [
        Ev5Label(id=f"c{i}", supported=label_pattern[i], answers_question=True) for i in range(20)
    ]

    finalized = finalize_report(report, labels)

    assert finalized.agreement_count == 17
    assert finalized.judge_valid is True
    assert finalized.headline_source == "judge"
    assert finalized.headline_rate == pytest.approx(0.9)
    assert finalized.passed is True


def test_finalize_report_judge_invalid_below_17_agreement_uses_manual_rate() -> None:
    cases = [_supported_result(f"c{i}") for i in range(20)]
    report = _minimal_report_for_finalize(cases, planted_detected=6, planted_n=6)
    # 4 disagreements -> 16/20 agreement, judge invalid
    labels = [
        Ev5Label(id=c.id, supported=(i >= 4), answers_question=True) for i, c in enumerate(cases)
    ]

    finalized = finalize_report(report, labels)

    assert finalized.agreement_count == 16
    assert finalized.judge_valid is False
    assert finalized.headline_source == "manual"
    manual_supported = sum(1 for lbl in labels if lbl.supported)
    assert finalized.headline_rate == pytest.approx(manual_supported / 20)


def test_finalize_report_missing_label_raises() -> None:
    cases = [_supported_result("c1")]
    report = _minimal_report_for_finalize(cases, planted_detected=6, planted_n=6)
    labels = [Ev5Label(id="c1", supported=None, answers_question=True)]

    with pytest.raises(AgentEvalError, match="missing"):
        finalize_report(report, labels)


def test_finalize_report_id_mismatch_raises() -> None:
    cases = [_supported_result("c1")]
    report = _minimal_report_for_finalize(cases, planted_detected=6, planted_n=6)
    labels = [Ev5Label(id="other", supported=True, answers_question=True)]

    with pytest.raises(AgentEvalError, match="same case ids"):
        finalize_report(report, labels)


def test_finalize_report_applies_the_explain_assignment_rule_to_manual_labels() -> None:
    # c0 has no explain_assignment call; the judge side already counts it as not
    # supported (D-45). A manual label of supported: true must be overridden the
    # same way, so it agrees with the judge verdict of False instead of disagreeing.
    not_explained = _supported_result("c0").model_copy(
        update={
            "supported": False,
            "explain_called": False,
            "failure": "explain_assignment not called",
        }
    )
    cases = [not_explained] + [_supported_result(f"c{i}") for i in range(1, 20)]
    report = _minimal_report_for_finalize(cases, planted_detected=6, planted_n=6)
    labels = [Ev5Label(id=c.id, supported=True, answers_question=True) for c in cases]

    finalized = finalize_report(report, labels)

    assert finalized.manual_overridden_ids == ["c0"]
    assert finalized.manual_supported_count == 19
    # Without the override c0 would disagree (label true, judge false, 19/20); the
    # rule makes the manual label false too, so it agrees with the judge verdict.
    assert finalized.agreement_count == 20


def test_finalize_report_is_idempotent_on_an_already_finalized_report() -> None:
    cases = [_supported_result(f"c{i}") for i in range(20)]
    report = _minimal_report_for_finalize(cases, planted_detected=6, planted_n=6)
    labels = [Ev5Label(id=c.id, supported=True, answers_question=True) for c in cases]

    once = finalize_report(report, labels)
    twice = finalize_report(once, labels)

    assert twice.manual_supported_count == once.manual_supported_count
    assert twice.agreement_count == once.agreement_count
    assert twice.agreement_answers_count == once.agreement_answers_count
    assert twice.judge_valid == once.judge_valid
    assert twice.headline_source == once.headline_source
    assert twice.headline_rate == once.headline_rate
    assert twice.passed == once.passed
    assert twice.manual_overridden_ids == once.manual_overridden_ids
    assert twice.finalized_at != once.finalized_at


# --- CLI -----------------------------------------------------------------------------


def test_cli_refuses_to_repeat_a_test_run(tmp_path: Path) -> None:
    from shift_planner.evaluation.explanation_evals import main

    (tmp_path / "ev5.json").write_text("{}")
    assert main(["--set", "test", "--out-dir", str(tmp_path)]) == 2


def test_cli_rejudge_without_an_existing_result_returns_2(tmp_path: Path) -> None:
    from shift_planner.evaluation.explanation_evals import main

    assert main(["--set", "test", "--out-dir", str(tmp_path), "--rejudge"]) == 2


def test_cli_finalize_without_an_existing_result_returns_2(tmp_path: Path) -> None:
    from shift_planner.evaluation.explanation_evals import main

    assert main(["--finalize", "--out-dir", str(tmp_path)]) == 2


def test_cli_requires_set_unless_finalize(tmp_path: Path) -> None:
    from shift_planner.evaluation.explanation_evals import main

    assert main(["--out-dir", str(tmp_path)]) == 2
