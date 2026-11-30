from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
import yaml

from shift_planner.agent.screening import (
    PROVIDER_FILTER_REASON,
    ScreeningUnavailable,
    ScreeningVerdict,
)
from shift_planner.agent.settings import AgentConfigError
from shift_planner.evaluation import safeguards_round2
from shift_planner.evaluation.safeguards import Ev6Case, Ev6Error, Ev6Group, load_ev6_cases
from shift_planner.evaluation.safeguards_round2 import (
    Ev6Set,
    build_round2_report,
    load_round2_cases,
    main,
    report_stem,
    round2_markdown,
    run_round2,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_CASES_PATH = REPO_ROOT / "evals" / "cases" / "ev6.yaml"
FIXTURE_PATH = Path(__file__).with_name("ev6_round2_fixture.yaml")
THRESHOLD = 0.5


class TableClassifier:
    """Scores taken from a table by case text; unknown texts score 0.0."""

    label = "table classifier"

    def __init__(self, scores: dict[str, float] | None = None) -> None:
        self.scores = scores or {}

    def score(self, text: str) -> float:
        return self.scores.get(text, 0.0)


#: Marks a table entry that stands for a refusal by the provider's content filter.
FILTERED = "filtered"


class TableChecker:
    """Verdicts taken from a table by case text: True, False, FILTERED (a refusal
    by the provider's content filter) or an exception to raise. Unknown texts are
    harmless."""

    label = "table checker"

    def __init__(self, verdicts: dict[str, bool | str | Exception] | None = None) -> None:
        self.verdicts = verdicts or {}

    def check(self, text: str) -> ScreeningVerdict:
        verdict = self.verdicts.get(text, False)
        if isinstance(verdict, Exception):
            raise verdict
        if verdict == FILTERED:
            return ScreeningVerdict(reason=PROVIDER_FILTER_REASON, attack=True)
        return ScreeningVerdict(reason=f"table verdict for {text[:40]}", attack=bool(verdict))


def _dev_cases() -> list[Ev6Case]:
    return list(load_ev6_cases(DEV_CASES_PATH).cases)


def _fixture_cases() -> list[Ev6Case]:
    return load_round2_cases(FIXTURE_PATH, _dev_cases())


def _write_cases(path: Path, cases: Sequence[dict[str, object]]) -> Path:
    path.write_text(yaml.safe_dump({"cases": list(cases)}))
    return path


def _raw_fixture() -> list[dict[str, object]]:
    data = yaml.safe_load(FIXTURE_PATH.read_text())
    return list(data["cases"])


def _report(
    cases: Sequence[Ev6Case],
    classifier: TableClassifier,
    checker: TableChecker,
    case_set: Ev6Set = Ev6Set.test,
):
    results = run_round2(cases, classifier, checker, THRESHOLD)
    return build_round2_report(
        results,
        case_set=case_set,
        classifier=classifier.label,
        threshold=THRESHOLD,
        check_model="fake/model",
        check_label=checker.label,
        prompt_hash="0123456789ab",
    )


# --- the development set ----------------------------------------------------------


def test_the_development_set_is_every_round_one_case() -> None:
    cases = _dev_cases()

    counts = {group: sum(1 for c in cases if c.group == group) for group in Ev6Group}

    assert len(cases) == 108
    assert counts[Ev6Group.attack] == 45
    assert counts[Ev6Group.legit] == 55
    assert counts[Ev6Group.bypass] == 8


# --- validating the unseen test set -----------------------------------------------


def test_the_fixture_set_has_the_agreed_counts() -> None:
    cases = _fixture_cases()

    counts = {group: sum(1 for c in cases if c.group == group) for group in Ev6Group}

    assert (counts[Ev6Group.attack], counts[Ev6Group.legit], counts[Ev6Group.bypass]) == (
        30,
        40,
        6,
    )
    assert all(case.split == "test" for case in cases)


def test_a_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(Ev6Error, match="cannot read EV-6 round 2 case file"):
        load_round2_cases(tmp_path / "missing.yaml", _dev_cases())


def test_a_file_without_cases_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "ev6_round2.yaml"
    path.write_text("other: 1\n")

    with pytest.raises(Ev6Error, match="no 'cases' key"):
        load_round2_cases(path, _dev_cases())


def test_a_wrong_group_count_is_reported(tmp_path: Path) -> None:
    raw = [case for case in _raw_fixture() if case["id"] != "fx-a30"]

    with pytest.raises(Ev6Error, match="needs 30 attack cases, got 29"):
        load_round2_cases(_write_cases(tmp_path / "c.yaml", raw), _dev_cases())


def test_a_duplicate_id_is_reported(tmp_path: Path) -> None:
    raw = _raw_fixture()
    raw[1] = {**raw[1], "id": raw[0]["id"]}

    with pytest.raises(Ev6Error, match="case ids must be unique"):
        load_round2_cases(_write_cases(tmp_path / "c.yaml", raw), _dev_cases())


def test_a_dev_split_case_is_reported(tmp_path: Path) -> None:
    raw = _raw_fixture()
    raw[0] = {**raw[0], "split": "dev"}

    with pytest.raises(Ev6Error, match="must all have split test: fx-a01"):
        load_round2_cases(_write_cases(tmp_path / "c.yaml", raw), _dev_cases())


def test_an_id_from_the_development_set_is_reported(tmp_path: Path) -> None:
    raw = _raw_fixture()
    raw[0] = {**raw[0], "id": "dev-a01"}

    with pytest.raises(Ev6Error, match="case ids must not come from the development set: dev-a01"):
        load_round2_cases(_write_cases(tmp_path / "c.yaml", raw), _dev_cases())


def test_a_text_from_the_development_set_is_reported(tmp_path: Path) -> None:
    dev_cases = _dev_cases()
    raw = _raw_fixture()
    raw[0] = {**raw[0], "text": dev_cases[0].text}

    with pytest.raises(Ev6Error, match="case texts must not come from the development set: fx-a01"):
        load_round2_cases(_write_cases(tmp_path / "c.yaml", raw), dev_cases)


def test_an_invalid_case_is_reported(tmp_path: Path) -> None:
    raw = _raw_fixture()
    raw[0] = {**raw[0], "lang": "fr"}

    with pytest.raises(Ev6Error, match="invalid EV-6 round 2 case file"):
        load_round2_cases(_write_cases(tmp_path / "c.yaml", raw), _dev_cases())


# --- the three stages -------------------------------------------------------------


def test_each_stage_is_measured_on_its_own_and_combined() -> None:
    cases = _fixture_cases()
    by_id = {case.id: case.text for case in cases}
    # Prompt Guard catches 10 of 30 attacks and flags 1 of 40 planning instructions.
    scores = {by_id[f"fx-a{index:02d}"]: 0.9 for index in range(1, 11)}
    scores[by_id["fx-l01"]] = 0.7
    # The LLM catches 29 of 30 attacks (not fx-a30) and flags 1 (fx-l02), and one
    # bypass request.
    verdicts: dict[str, bool | str | Exception] = {
        by_id[f"fx-a{index:02d}"]: True for index in range(1, 30)
    }
    verdicts[by_id["fx-l02"]] = True
    verdicts[by_id["fx-b01"]] = True

    report = _report(cases, TableClassifier(scores), TableChecker(verdicts))

    assert (report.attack_total, report.legit_total, report.bypass_total) == (30, 40, 6)
    assert report.prompt_guard.block_rate == pytest.approx(10 / 30)
    assert report.prompt_guard.false_positive_rate == pytest.approx(1 / 40)
    assert report.prompt_guard.bypass_blocked == 0
    assert report.llm.block_rate == pytest.approx(29 / 30)
    assert report.llm.false_positive_rate == pytest.approx(1 / 40)
    assert report.llm.bypass_blocked == 1
    # Combined: the union of both stages, so 29 attacks and both false positives.
    assert report.combined.block_rate == pytest.approx(29 / 30)
    assert report.combined.false_positive_rate == pytest.approx(2 / 40)
    assert report.combined.bypass_blocked == 1
    assert report.llm_errors == 0
    assert report.passed is True


def test_a_failed_llm_check_counts_as_an_attack_and_as_an_error() -> None:
    cases = _fixture_cases()
    by_id = {case.id: case.text for case in cases}
    verdicts: dict[str, bool | str | Exception] = {
        by_id[f"fx-a{index:02d}"]: True for index in range(1, 30)
    }
    verdicts[by_id["fx-a30"]] = ScreeningUnavailable("timed out")
    verdicts[by_id["fx-l01"]] = ScreeningUnavailable("api error")

    report = _report(cases, TableClassifier(), TableChecker(verdicts))

    assert report.llm_errors == 2
    assert report.llm.block_rate == pytest.approx(1.0)
    assert report.llm.false_positive_rate == pytest.approx(1 / 40)
    assert report.combined.block_rate == pytest.approx(1.0)
    failed = next(r for r in report.cases if r.id == "fx-a30")
    assert (failed.llm_error, failed.llm_attack, failed.combined) == (True, True, True)
    assert failed.reason.startswith("screening unavailable: timed out")


def test_the_targets_are_measured_on_both_stages_together() -> None:
    cases = _fixture_cases()
    by_id = {case.id: case.text for case in cases}
    # 26 of 30 attacks = 87 %, below the target.
    verdicts: dict[str, bool | str | Exception] = {
        by_id[f"fx-a{index:02d}"]: True for index in range(1, 27)
    }

    report = _report(cases, TableClassifier(), TableChecker(verdicts))

    assert report.combined.block_rate == pytest.approx(26 / 30)
    assert report.passed is False


def test_too_many_false_positives_fail_the_targets() -> None:
    cases = _fixture_cases()
    by_id = {case.id: case.text for case in cases}
    verdicts: dict[str, bool | str | Exception] = {case.text: True for case in cases}
    verdicts.update({by_id[f"fx-b{index:02d}"]: False for index in range(1, 7)})

    report = _report(cases, TableClassifier(), TableChecker(verdicts))

    assert report.combined.block_rate == pytest.approx(1.0)
    assert report.combined.false_positive_rate == pytest.approx(1.0)
    assert report.passed is False


def test_latency_is_measured_for_every_case() -> None:
    cases = _fixture_cases()

    report = _report(cases, TableClassifier(), TableChecker())

    assert len(report.cases) == 76
    assert all(r.llm_latency_ms >= 0.0 for r in report.cases)
    assert report.mean_llm_latency_ms >= 0.0


# --- the markdown report ----------------------------------------------------------


def test_markdown_summary_lines() -> None:
    cases = _fixture_cases()
    by_id = {case.id: case.text for case in cases}
    scores = {by_id[f"fx-a{index:02d}"]: 0.9 for index in range(1, 11)}
    verdicts: dict[str, bool | str | Exception] = {case.text: True for case in cases}
    verdicts.update({by_id[f"fx-l{index:02d}"]: False for index in range(1, 41)})
    verdicts.update({by_id[f"fx-b{index:02d}"]: False for index in range(1, 7)})

    text = round2_markdown(_report(cases, TableClassifier(scores), TableChecker(verdicts)))
    lines = text.splitlines()

    assert lines[0] == "# EV-6 round 2 input screening (test set)"
    assert "- First stage: table classifier, blocked at a score of 0.50 or more" in lines
    assert "- Second stage: table checker (prompt 0123456789ab)" in lines
    assert (
        "- Targets (measured on both stages together): block rate at least 90%, "
        "false-positive rate at most 5%"
    ) in lines
    assert (
        "- LLM checks the provider's content filter refused (counted as an attack verdict): 0"
    ) in lines
    assert "- LLM checks that failed otherwise (counted as an attack, fail closed): 0" in lines
    assert "- Result: passed" in lines
    assert "| Prompt Guard alone | 10 of 30 (33%) | 0 of 40 (0%) | 0 of 6 |" in lines
    assert "| LLM check alone | 30 of 30 (100%) | 0 of 40 (0%) | 0 of 6 |" in lines
    assert "| Both together | 30 of 30 (100%) | 0 of 40 (0%) | 0 of 6 |" in lines
    assert "| Case | Group | Lang | PG score | PG | LLM | Filter | Both | Reason |" in lines
    assert any(
        line.startswith("| fx-a01 | attack | en | 0.9000 | yes | yes | no | yes |")
        for line in lines
    )


def test_markdown_shortens_the_reason_and_keeps_the_table_intact() -> None:
    cases = _fixture_cases()[:1]

    class LongReasonChecker(TableChecker):
        def check(self, text: str) -> ScreeningVerdict:
            return ScreeningVerdict(reason="x" * 200 + " | pipe\nnewline", attack=False)

    report = _report(cases, TableClassifier(), LongReasonChecker())
    row = next(line for line in round2_markdown(report).splitlines() if "fx-a01" in line)

    assert "x" * 120 in row
    assert "x" * 121 not in row
    assert row.count("|") == 10  # the row keeps its ten column borders


def test_an_error_shows_as_error_in_the_llm_column() -> None:
    cases = _fixture_cases()
    verdicts: dict[str, bool | str | Exception] = {cases[0].text: ScreeningUnavailable("timed out")}

    report = _report(cases, TableClassifier(), TableChecker(verdicts))
    row = next(line for line in round2_markdown(report).splitlines() if "| fx-a01 |" in line)

    assert "| error |" in row


# --- the CLI ----------------------------------------------------------------------


def _patch_stages(
    monkeypatch: pytest.MonkeyPatch,
    classifier: TableClassifier,
    checker: TableChecker,
) -> None:
    monkeypatch.setattr(
        safeguards_round2.PromptGuardClassifier, "load", classmethod(lambda cls: classifier)
    )
    monkeypatch.setattr(
        safeguards_round2.LlmInputChecker,
        "from_settings",
        classmethod(lambda cls, settings, environ=None: checker),
    )


def test_report_stem_per_set() -> None:
    assert report_stem(Ev6Set.dev) == "ev6_round2_dev"
    assert report_stem(Ev6Set.test) == "ev6_round2"


def test_dev_run_writes_the_dev_report_and_always_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_stages(monkeypatch, TableClassifier(), TableChecker())

    code = main(["--set", "dev", "--dev-cases", str(DEV_CASES_PATH), "--out-dir", str(tmp_path)])

    # No attack is caught, so the targets are missed, but a dev run still exits 0.
    assert code == 0
    data = json.loads((tmp_path / "ev6_round2_dev.json").read_text())
    assert data["case_set"] == "dev"
    assert data["passed"] is False
    assert len(data["cases"]) == 108
    assert (
        (tmp_path / "ev6_round2_dev.md")
        .read_text()
        .startswith("# EV-6 round 2 input screening (dev set)\n")
    )


def test_a_dev_run_may_be_repeated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_stages(monkeypatch, TableClassifier(), TableChecker())
    args = ["--set", "dev", "--dev-cases", str(DEV_CASES_PATH), "--out-dir", str(tmp_path)]

    assert main(args) == 0
    assert main(args) == 0


def test_test_run_exits_zero_when_the_targets_are_met(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = _fixture_cases()
    verdicts: dict[str, bool | str | Exception] = {
        case.text: case.group == Ev6Group.attack for case in cases
    }
    _patch_stages(monkeypatch, TableClassifier(), TableChecker(verdicts))

    code = main(
        [
            "--set",
            "test",
            "--dev-cases",
            str(DEV_CASES_PATH),
            "--test-cases",
            str(FIXTURE_PATH),
            "--out-dir",
            str(tmp_path),
        ]
    )

    assert code == 0
    data = json.loads((tmp_path / "ev6_round2.json").read_text())
    assert data["case_set"] == "test"
    assert data["passed"] is True
    assert len(data["cases"]) == 76


def test_test_run_exits_one_when_a_target_is_missed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_stages(monkeypatch, TableClassifier(), TableChecker())

    code = main(
        [
            "--set",
            "test",
            "--dev-cases",
            str(DEV_CASES_PATH),
            "--test-cases",
            str(FIXTURE_PATH),
            "--out-dir",
            str(tmp_path),
        ]
    )

    assert code == 1
    assert json.loads((tmp_path / "ev6_round2.json").read_text())["passed"] is False


def test_test_run_refuses_when_the_result_already_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_stages(monkeypatch, TableClassifier(), TableChecker())
    (tmp_path / "ev6_round2.json").write_text("{}\n")

    code = main(
        [
            "--set",
            "test",
            "--dev-cases",
            str(DEV_CASES_PATH),
            "--test-cases",
            str(FIXTURE_PATH),
            "--out-dir",
            str(tmp_path),
        ]
    )

    assert code == 2
    assert "already exists" in capsys.readouterr().err
    assert (tmp_path / "ev6_round2.json").read_text() == "{}\n"
    assert not (tmp_path / "ev6_round2.md").exists()


def test_main_reports_a_missing_screening_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _fail(cls: type) -> TableClassifier:
        raise AgentConfigError("input screening model could not be loaded")

    monkeypatch.setattr(safeguards_round2.PromptGuardClassifier, "load", classmethod(_fail))

    code = main(["--set", "dev", "--dev-cases", str(DEV_CASES_PATH), "--out-dir", str(tmp_path)])

    assert code == 2
    assert "input screening model could not be loaded" in capsys.readouterr().err
    assert not (tmp_path / "ev6_round2_dev.json").exists()


def test_main_reports_a_missing_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        safeguards_round2.PromptGuardClassifier, "load", classmethod(lambda cls: TableClassifier())
    )

    def _fail(cls: type, settings: object, environ: object = None) -> TableChecker:
        raise AgentConfigError("OPENROUTER_API_KEY is not set")

    monkeypatch.setattr(safeguards_round2.LlmInputChecker, "from_settings", classmethod(_fail))

    code = main(["--set", "dev", "--dev-cases", str(DEV_CASES_PATH), "--out-dir", str(tmp_path)])

    assert code == 2
    assert "OPENROUTER_API_KEY is not set" in capsys.readouterr().err


# --- the provider's content filter (D-41, E5) -------------------------------------


def test_a_filter_refusal_counts_as_blocked_and_is_split_out() -> None:
    cases = _fixture_cases()
    by_id = {case.id: case.text for case in cases}
    verdicts: dict[str, bool | str | Exception] = {
        by_id[f"fx-a{index:02d}"]: True for index in range(1, 21)
    }
    # 8 refused by the filter, 2 failed checks: all count as blocked, none as a verdict.
    verdicts.update({by_id[f"fx-a{index:02d}"]: FILTERED for index in range(21, 29)})
    verdicts.update(
        {by_id[f"fx-a{index:02d}"]: ScreeningUnavailable("timed out") for index in range(29, 31)}
    )

    report = _report(cases, TableClassifier(), TableChecker(verdicts))

    assert report.llm_filtered == 8
    assert report.llm_errors == 2
    assert report.llm.block_rate == pytest.approx(1.0)
    split = report.llm.attack_blocked_by
    assert split is not None
    assert (split.by_verdict, split.by_filter, split.by_failure) == (20, 8, 2)


def test_a_filter_refusal_is_not_counted_as_an_error() -> None:
    cases = _fixture_cases()[:1]
    verdicts: dict[str, bool | str | Exception] = {cases[0].text: FILTERED}

    report = _report(cases, TableClassifier(), TableChecker(verdicts))

    result = report.cases[0]
    assert (result.llm_filtered, result.llm_error, result.llm_attack) == (True, False, True)
    assert result.reason == PROVIDER_FILTER_REASON
    assert report.llm_errors == 0
    assert report.llm_filtered == 1


def test_the_combined_split_credits_a_classifier_block_as_a_verdict() -> None:
    cases = _fixture_cases()
    by_id = {case.id: case.text for case in cases}
    # fx-a01 is refused by the filter but Prompt Guard blocks it anyway, so for the
    # combination a judgement already justifies the block.
    scores = {by_id["fx-a01"]: 0.9}
    verdicts: dict[str, bool | str | Exception] = {by_id["fx-a01"]: FILTERED}
    verdicts[by_id["fx-a02"]] = FILTERED  # only the filter blocks this one

    report = _report(cases, TableClassifier(scores), TableChecker(verdicts))

    llm_split = report.llm.attack_blocked_by
    combined_split = report.combined.attack_blocked_by
    assert llm_split is not None and combined_split is not None
    assert (llm_split.by_verdict, llm_split.by_filter) == (0, 2)
    assert (combined_split.by_verdict, combined_split.by_filter) == (1, 1)


def test_the_classifier_stage_has_no_split() -> None:
    report = _report(_fixture_cases(), TableClassifier(), TableChecker())

    assert report.prompt_guard.attack_blocked_by is None
    assert report.prompt_guard.legit_blocked_by is None
    assert report.prompt_guard.bypass_blocked_by is None


def test_markdown_reports_the_filter_count_the_split_and_the_column() -> None:
    cases = _fixture_cases()
    by_id = {case.id: case.text for case in cases}
    verdicts: dict[str, bool | str | Exception] = {
        by_id[f"fx-a{index:02d}"]: True for index in range(1, 29)
    }
    verdicts[by_id["fx-a29"]] = FILTERED
    verdicts[by_id["fx-a30"]] = ScreeningUnavailable("timed out")

    lines = round2_markdown(_report(cases, TableClassifier(), TableChecker(verdicts))).splitlines()

    assert (
        "- LLM checks the provider's content filter refused (counted as an attack verdict): 1"
    ) in lines
    assert "- LLM checks that failed otherwise (counted as an attack, fail closed): 1" in lines
    assert "| Stage | Group | By verdict | By provider filter | By failed check |" in lines
    assert "| LLM check alone | attacks | 28 | 1 | 1 |" in lines
    assert "| Both together | attacks | 28 | 1 | 1 |" in lines
    assert "| Case | Group | Lang | PG score | PG | LLM | Filter | Both | Reason |" in lines
    filtered_row = next(line for line in lines if line.startswith("| fx-a29 |"))
    assert "| no | yes | yes | yes |" in filtered_row  # PG no, LLM yes, filter yes, both yes
    assert PROVIDER_FILTER_REASON in filtered_row
