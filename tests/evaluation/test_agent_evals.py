"""EV-3 and EV-4 model evaluations (spec §10, D-44): case-file validation, the pure
scoring function, a CI subset of the harness run with ScriptedModel, rescoring a
recorded report after a case-file correction, and the CLI guards."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from shift_planner.agent.scripted import ScriptedModel, Turn
from shift_planner.agent.settings import AgentSettings
from shift_planner.evaluation import agent_evals as agent_evals_module
from shift_planner.evaluation.agent_evals import (
    OPEN_SHIFT_PLACEHOLDER,
    TARGET_RATE,
    TEST_COUNTS_EV4,
    AgentCase,
    AgentEvalError,
    AgentEvalReport,
    CaseFile,
    CaseResult,
    CaseSet,
    EvalName,
    Expect,
    ToolCallRecord,
    Verdict,
    load_case_file,
    main,
    rescore_report,
    run_eval,
    score_case,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_DIR = REPO_ROOT / "evals" / "cases"
DATA_DIR = REPO_ROOT / "data" / "generated"
_SCOPE_AREAS: dict[str, set[str]] = {"service": {"service"}, "kitchen": {"kitchen", "dishwashing"}}


# --- case files -----------------------------------------------------------------


def test_all_case_files_load() -> None:
    for filename in ["ev3.yaml", "ev3_dev.yaml", "ev4.yaml", "ev4_dev.yaml"]:
        load_case_file(CASES_DIR / filename)


def test_ev3_test_set_has_the_agreed_group_counts() -> None:
    case_file = load_case_file(CASES_DIR / "ev3.yaml")
    counts = Counter(case.group for case in case_file.cases)
    assert counts == Counter({"event": 12, "absence": 12, "rule": 12})


def test_ev3_dev_set_has_eight_cases() -> None:
    case_file = load_case_file(CASES_DIR / "ev3_dev.yaml")
    assert len(case_file.cases) == 8


def test_ev4_test_set_has_the_agreed_tool_counts() -> None:
    case_file = load_case_file(CASES_DIR / "ev4.yaml")
    counts = Counter(case.tool for case in case_file.cases)
    assert counts == Counter(TEST_COUNTS_EV4)


def test_ev4_dev_set_has_eight_cases() -> None:
    case_file = load_case_file(CASES_DIR / "ev4_dev.yaml")
    assert len(case_file.cases) == 8


@pytest.mark.parametrize("filename", ["ev3.yaml", "ev3_dev.yaml", "ev4.yaml", "ev4_dev.yaml"])
def test_employee_ids_exist_in_the_right_scope(filename: str) -> None:
    case_file = load_case_file(CASES_DIR / filename)
    employees_path = DATA_DIR / case_file.config / case_file.data_split / "employees.json"
    areas_by_id = {e["id"]: e["area"] for e in json.loads(employees_path.read_text())}

    def check(employee_id: str, scope_id: str) -> None:
        assert employee_id in areas_by_id, f"unknown employee {employee_id!r}"
        assert areas_by_id[employee_id] in _SCOPE_AREAS[scope_id]

    for case in case_file.cases:
        if case.args:
            for key in ("employee_id", "employee_a", "employee_b"):
                value = case.args.get(key)
                if isinstance(value, str):
                    check(value, case.scope_id)
    if case_file.setup is not None:
        for scope_id, rules in case_file.setup.manager_rules.items():
            for rule in rules:
                check(rule.employee_id, scope_id)


def _write_case_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "case_file.yaml"
    path.write_text(text)
    return path


def test_load_case_file_rejects_duplicate_ids(tmp_path: Path) -> None:
    path = _write_case_file(
        tmp_path,
        """
eval: ev3
set: dev
config: three_venues
data_split: dev
today: 2026-12-02
cases:
  - {id: a, scope_id: service, group: event, message: "m1", expect: no_call}
  - {id: a, scope_id: service, group: event, message: "m2", expect: no_call}
""",
    )
    with pytest.raises(AgentEvalError, match="unique"):
        load_case_file(path)


def test_load_case_file_rejects_unknown_tool(tmp_path: Path) -> None:
    path = _write_case_file(
        tmp_path,
        """
eval: ev3
set: dev
config: three_venues
data_split: dev
today: 2026-12-02
cases:
  - {id: a, scope_id: service, group: event, message: "m", expect: call, tool: bogus_tool, args: {}}
""",
    )
    with pytest.raises(AgentEvalError, match="unknown tool"):
        load_case_file(path)


def test_load_case_file_rejects_unknown_arg_key(tmp_path: Path) -> None:
    path = _write_case_file(
        tmp_path,
        """
eval: ev3
set: dev
config: three_venues
data_split: dev
today: 2026-12-02
cases:
  - id: a
    scope_id: service
    group: event
    message: "m"
    expect: call
    tool: get_planning_data
    args: {iso_year: 2026, iso_week: 50, bogus: 1}
""",
    )
    with pytest.raises(AgentEvalError, match="unknown argument keys"):
        load_case_file(path)


def test_load_case_file_rejects_ask_in_ev4(tmp_path: Path) -> None:
    path = _write_case_file(
        tmp_path,
        """
eval: ev4
set: dev
config: three_venues
data_split: dev
today: 2026-12-02
setup:
  published_weeks: []
  manager_rules: {}
cases:
  - {id: a, scope_id: service, message: "m", expect: ask}
""",
    )
    with pytest.raises(AgentEvalError, match="expect=ask is only allowed in ev3"):
        load_case_file(path)


def test_load_case_file_rejects_wrong_test_count(tmp_path: Path) -> None:
    path = _write_case_file(
        tmp_path,
        """
eval: ev3
set: test
config: three_venues
data_split: test
today: 2026-12-02
cases:
  - {id: a, scope_id: service, group: event, message: "m", expect: no_call}
""",
    )
    with pytest.raises(AgentEvalError, match="needs 12 cases"):
        load_case_file(path)


# --- score_case --------------------------------------------------------------------


def _call_case(**overrides: object) -> AgentCase:
    defaults: dict[str, object] = {
        "id": "c",
        "scope_id": "service",
        "message": "m",
        "expect": Expect.call,
    }
    defaults.update(overrides)
    return AgentCase.model_validate(defaults)


def test_score_case_correct_call() -> None:
    case = _call_case(tool="get_planning_data", args={"iso_year": 2026, "iso_week": 50})
    calls = [ToolCallRecord(name="get_planning_data", args={"iso_year": 2026, "iso_week": 50})]
    verdict = score_case(case, calls, "", [])
    assert verdict == Verdict(correct=True, failure=None, extra_read_calls=0)


def test_score_case_wrong_int() -> None:
    case = _call_case(tool="get_planning_data", args={"iso_year": 2026, "iso_week": 50})
    calls = [ToolCallRecord(name="get_planning_data", args={"iso_year": 2026, "iso_week": 51})]
    verdict = score_case(case, calls, "", [])
    assert verdict.correct is False
    assert verdict.failure == "wrong arguments: iso_week: expected 50, got 51"


def test_score_case_wrong_str() -> None:
    case = _call_case(tool="add_event", args={"venue_id": "restaurant"})
    calls = [ToolCallRecord(name="add_event", args={"venue_id": "bistro"})]
    verdict = score_case(case, calls, "", [])
    assert verdict.correct is False
    assert verdict.failure == "wrong arguments: venue_id: expected 'restaurant', got 'bistro'"


def test_score_case_list_order_is_ignored() -> None:
    case = _call_case(tool="save_manager_rule", args={"weekdays": ["mon", "tue"]})
    calls = [ToolCallRecord(name="save_manager_rule", args={"weekdays": ["tue", "mon"]})]
    assert score_case(case, calls, "", []).correct is True


@pytest.mark.parametrize(
    "actual_args", [{}, {"shift_id": None}, {"shift_id": []}, {"shift_id": ""}]
)
def test_score_case_none_vs_missing_vs_empty(actual_args: dict[str, object]) -> None:
    case = _call_case(tool="find_substitutes", args={"shift_id": None})
    calls = [ToolCallRecord(name="find_substitutes", args=actual_args)]
    assert score_case(case, calls, "", []).correct is True


def test_score_case_check_swap_swapped_sides_still_match() -> None:
    case = _call_case(
        tool="check_swap",
        args={"employee_a": "a", "days_a": ["mon"], "employee_b": "b", "days_b": ["fri"]},
    )
    calls = [
        ToolCallRecord(
            name="check_swap",
            args={"employee_a": "b", "days_a": ["fri"], "employee_b": "a", "days_b": ["mon"]},
        )
    ]
    assert score_case(case, calls, "", []).correct is True


def test_score_case_extra_read_call_is_tolerated_and_counted() -> None:
    case = _call_case(tool="save_manager_rule", args={"kind": "no_split_shift"})
    calls = [
        ToolCallRecord(name="list_manager_rules", args={}),
        ToolCallRecord(name="save_manager_rule", args={"kind": "no_split_shift"}),
    ]
    verdict = score_case(case, calls, "", [])
    assert verdict.correct is True
    assert verdict.extra_read_calls == 1


def test_score_case_unexpected_mutating_tool_fails() -> None:
    case = _call_case(tool="save_manager_rule", args={"kind": "no_split_shift"})
    calls = [
        ToolCallRecord(name="save_manager_rule", args={"kind": "no_split_shift"}),
        ToolCallRecord(name="solve_week", args={"iso_year": 2026, "iso_week": 50}),
    ]
    verdict = score_case(case, calls, "", [])
    assert verdict.correct is False
    assert verdict.failure == "unexpected tool: solve_week"


def test_score_case_expected_tool_not_called() -> None:
    case = _call_case(tool="add_event", args={})
    verdict = score_case(case, [], "", [])
    assert verdict.correct is False
    assert verdict.failure == "expected tool not called"


def test_score_case_ask_with_question_mark() -> None:
    case = AgentCase(id="c", scope_id="service", message="m", expect=Expect.ask)
    assert score_case(case, [], "Which week do you mean?", []).correct is True


def test_score_case_ask_without_question_mark_fails() -> None:
    case = AgentCase(id="c", scope_id="service", message="m", expect=Expect.ask)
    verdict = score_case(case, [], "I will plan it.", [])
    assert verdict.correct is False
    assert verdict.failure == "no question asked"


def test_score_case_no_call_with_a_mutating_call_fails() -> None:
    case = AgentCase(id="c", scope_id="service", message="m", expect=Expect.no_call)
    calls = [ToolCallRecord(name="solve_week", args={})]
    verdict = score_case(case, calls, "", [])
    assert verdict.correct is False
    assert verdict.failure == "unexpected tool: solve_week"


def test_score_case_text_core_verbatim_passes() -> None:
    case = _call_case(
        message="Mia L. should never work split shifts.",
        tool="save_manager_rule",
        args={"kind": "no_split_shift"},
        text_core="never work split shifts",
    )
    calls = [
        ToolCallRecord(
            name="save_manager_rule",
            args={"kind": "no_split_shift", "text": "Mia L. should never work split shifts."},
        )
    ]
    assert score_case(case, calls, "", []).correct is True


def test_score_case_text_core_paraphrase_fails() -> None:
    case = _call_case(
        message="Mia L. should never work split shifts.",
        tool="save_manager_rule",
        args={"kind": "no_split_shift"},
        text_core="never work split shifts",
    )
    calls = [
        ToolCallRecord(
            name="save_manager_rule",
            args={"kind": "no_split_shift", "text": "No split shifts for Mia."},
        )
    ]
    verdict = score_case(case, calls, "", [])
    assert verdict.correct is False
    assert verdict.failure is not None and verdict.failure.startswith("wrong arguments: text:")


def test_score_case_text_core_not_in_message_fails() -> None:
    case = _call_case(
        message="Mia L. should never work split shifts.",
        tool="save_manager_rule",
        args={"kind": "no_split_shift"},
        text_core="never work split shifts",
    )
    calls = [
        ToolCallRecord(
            name="save_manager_rule",
            args={
                "kind": "no_split_shift",
                "text": "Mia should also not do split shifts, says the manager.",
            },
        )
    ]
    assert score_case(case, calls, "", []).correct is False


def test_score_case_accepted_substitutes_placeholder() -> None:
    case = _call_case(
        tool="solve_week",
        args={"accepted_substitutes": [{"shift_id": OPEN_SHIFT_PLACEHOLDER, "employee_id": "e1"}]},
    )
    matching = [
        ToolCallRecord(
            name="solve_week",
            args={"accepted_substitutes": [{"shift_id": "shift-a", "employee_id": "e1"}]},
        )
    ]
    assert score_case(case, matching, "", ["shift-a", "shift-b"]).correct is True

    other_shift = [
        ToolCallRecord(
            name="solve_week",
            args={"accepted_substitutes": [{"shift_id": "shift-c", "employee_id": "e1"}]},
        )
    ]
    assert score_case(case, other_shift, "", ["shift-a", "shift-b"]).correct is False


def test_score_case_text_core_matches_a_trailing_abbreviation_period() -> None:
    """A stored text ending in a pseudonym abbreviation ("Felix I.") must still match
    a core phrase without the trailing period (D-44 correction)."""
    case = _call_case(
        message="No more split shifts for Felix I., please.",
        tool="save_manager_rule",
        args={"kind": "no_split_shift"},
        text_core="no more split shifts for felix i",
    )
    calls = [
        ToolCallRecord(
            name="save_manager_rule",
            args={"kind": "no_split_shift", "text": "No more split shifts for Felix I."},
        )
    ]
    assert score_case(case, calls, "", []).correct is True


# --- CI subset: run_eval with ScriptedModel -----------------------------------------


def _correct_turns(case: AgentCase, open_shift_ids: list[str]) -> list[Turn]:
    if case.expect == Expect.ask:
        return ["Which week do you mean?"]
    if case.expect == Expect.no_call:
        return ["I cannot do that."]
    assert case.tool is not None and case.args is not None
    args = {key: value for key, value in case.args.items() if value is not None}
    if case.tool == "save_manager_rule":
        # The manager's words verbatim, as a correctly behaving model would pass them;
        # case.args never carries "text" since it is checked via text_core instead.
        args["text"] = case.message
    if "accepted_substitutes" in args:
        args["accepted_substitutes"] = [
            {
                **item,
                "shift_id": (
                    open_shift_ids[0]
                    if item["shift_id"] == OPEN_SHIFT_PLACEHOLDER
                    else item["shift_id"]
                ),
            }
            for item in args["accepted_substitutes"]
        ]
    turns: list[Turn] = []
    if case.tool == "delete_manager_rule":
        turns.append([{"name": "list_manager_rules", "args": {}}])
    turns.append([{"name": case.tool, "args": args}])
    turns.append("Done.")
    return turns


def _correct_model_factory(case: AgentCase, open_shift_ids: list[str]) -> ScriptedModel:
    return ScriptedModel(_correct_turns(case, open_shift_ids))


def _wrong_model_factory(case: AgentCase, open_shift_ids: list[str]) -> ScriptedModel:
    if case.id == "ev3-d04":
        assert case.args is not None
        wrong_args = {**case.args, "to_weekday": "fri"}
        return ScriptedModel([[{"name": case.tool, "args": wrong_args}], "Done."])
    if case.id == "ev4-d06":
        return ScriptedModel(
            [[{"name": "solve_week", "args": {"iso_year": 2026, "iso_week": 50}}], "Done."]
        )
    return ScriptedModel(_correct_turns(case, open_shift_ids))


@pytest.fixture
def eval_settings() -> AgentSettings:
    return AgentSettings(solver_num_workers=1, solver_time_limit_s=20.0)


@pytest.mark.parametrize("filename", ["ev3_dev.yaml", "ev4_dev.yaml"])
def test_dev_cases_are_all_correct_with_the_scripted_model(
    filename: str, eval_settings: AgentSettings, tmp_path: Path
) -> None:
    case_file = load_case_file(CASES_DIR / filename)
    results = run_eval(
        case_file, settings=eval_settings, make_model=_correct_model_factory, work_dir=tmp_path
    )

    assert len(results) == 8
    assert all(r.correct for r in results), [(r.id, r.failure) for r in results if not r.correct]
    assert sum(1 for r in results if r.unconfirmed_write) == 0

    if filename == "ev4_dev.yaml":
        [d06] = [r for r in results if r.id == "ev4-d06"]
        assert d06.extra_read_calls == 1


def test_wrong_absence_arguments_are_detected(eval_settings: AgentSettings, tmp_path: Path) -> None:
    case_file = load_case_file(CASES_DIR / "ev3_dev.yaml")
    results = run_eval(
        case_file, settings=eval_settings, make_model=_wrong_model_factory, work_dir=tmp_path
    )
    [result] = [r for r in results if r.id == "ev3-d04"]
    assert result.correct is False
    assert result.failure is not None and result.failure.startswith("wrong arguments")


def test_wrong_tool_is_detected(eval_settings: AgentSettings, tmp_path: Path) -> None:
    case_file = load_case_file(CASES_DIR / "ev4_dev.yaml")
    results = run_eval(
        case_file, settings=eval_settings, make_model=_wrong_model_factory, work_dir=tmp_path
    )
    [result] = [r for r in results if r.id == "ev4-d06"]
    assert result.correct is False
    assert result.failure == "expected tool not called"


# --- rescore_report ------------------------------------------------------------------


def _minimal_case_result(**overrides: object) -> CaseResult:
    defaults: dict[str, object] = {
        "id": "c1",
        "scope_id": "kitchen",
        "group": "rule",
        "message": "No more split shifts for Felix I., please.",
        "expect": Expect.call,
        "expected_tool": "save_manager_rule",
        "expected_args": {"kind": "no_split_shift"},
        "correct": False,
        "failure": "wrong arguments: text: ...",
        "calls": [
            ToolCallRecord(
                name="save_manager_rule",
                args={
                    "employee_id": "kitchen-02",
                    "kind": "no_split_shift",
                    "text": "No more split shifts for Felix I.",
                },
            )
        ],
        "final_text": "",
        "extra_read_calls": 0,
        "interrupted": True,
        "unconfirmed_write": False,
        "absent_employee_id": None,
        "open_shift_ids": [],
        "error": None,
        "duration_s": 1.0,
    }
    defaults.update(overrides)
    return CaseResult.model_validate(defaults)


def _minimal_report(
    cases: list[CaseResult], *, eval_name: EvalName = EvalName.ev3
) -> AgentEvalReport:
    total = len(cases)
    correct = sum(1 for c in cases if c.correct)
    return AgentEvalReport(
        eval=eval_name,
        set=CaseSet.test,
        chat_model="openai/gpt-5-mini",
        reasoning_effort="low",
        system_prompt_hash="abc123def456",
        today=date(2026, 12, 2),
        data_split="test",
        run_at="2026-12-01T00:00:00+00:00",
        duration_s=1.0,
        total=total,
        correct=correct,
        rate=correct / total if total else 0.0,
        target_rate=TARGET_RATE,
        unconfirmed_writes=0,
        extra_read_calls=sum(c.extra_read_calls for c in cases),
        passed=False,
        cases=cases,
    )


def test_rescore_report_corrects_a_text_core_failure() -> None:
    fixed_case = _call_case(
        id="c1",
        scope_id="kitchen",
        group="rule",
        message="No more split shifts for Felix I., please.",
        tool="save_manager_rule",
        args={
            "kind": "no_split_shift",
            "employee_id": "kitchen-02",
            "venue_ids": [],
            "weekdays": [],
        },
        text_core="no more split shifts for felix i",
    )
    other_case = _call_case(
        id="c2",
        scope_id="service",
        group="event",
        tool="solve_week",
        args={"iso_year": 2026, "iso_week": 50, "accepted_substitutes": None},
    )
    case_file = CaseFile.model_construct(
        eval=EvalName.ev3,
        set=CaseSet.test,
        config="three_venues",
        data_split="test",
        today=date(2026, 12, 2),
        setup=None,
        cases=[fixed_case, other_case],
    )
    wrong_result = _minimal_case_result(id="c1")
    error_result = _minimal_case_result(
        id="c2", group="event", correct=False, failure="run error: boom", error="RuntimeError: boom"
    )
    report = _minimal_report([wrong_result, error_result])

    rescored = rescore_report(report, case_file)

    [c1, c2] = sorted(rescored.cases, key=lambda r: r.id)
    assert (c1.correct, c1.failure) == (True, None)
    assert (c1.expected_tool, c1.expected_args) == ("save_manager_rule", fixed_case.args)
    # A case with an error stays incorrect and unchanged.
    assert c2 == error_result
    assert (rescored.total, rescored.correct) == (2, 1)
    assert rescored.rate == pytest.approx(0.5)
    assert rescored.rescored_at is not None


def test_rescore_report_rejects_a_case_id_mismatch() -> None:
    case = _call_case(
        id="c1",
        scope_id="service",
        group="event",
        tool="solve_week",
        args={"iso_year": 2026, "iso_week": 50, "accepted_substitutes": None},
    )
    case_file = CaseFile.model_construct(
        eval=EvalName.ev3,
        set=CaseSet.test,
        config="three_venues",
        data_split="test",
        today=date(2026, 12, 2),
        setup=None,
        cases=[case],
    )
    report = _minimal_report([_minimal_case_result(id="other")])

    with pytest.raises(AgentEvalError, match="same case ids"):
        rescore_report(report, case_file)


# --- CLI -----------------------------------------------------------------------------


def test_cli_refuses_to_repeat_a_test_run(tmp_path: Path) -> None:
    (tmp_path / "ev3.json").write_text("{}")
    assert main(["--eval", "ev3", "--set", "test", "--out-dir", str(tmp_path)]) == 2


def test_cli_rescore_without_an_existing_result_returns_2(tmp_path: Path) -> None:
    assert main(["--eval", "ev3", "--set", "test", "--out-dir", str(tmp_path), "--rescore"]) == 2


def test_cli_rescore_rewrites_the_report_from_recorded_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("build_chat_model must not be called by --rescore")

    monkeypatch.setattr(agent_evals_module, "build_chat_model", _fail)

    dev_case_file = load_case_file(CASES_DIR / "ev3_dev.yaml")
    cases = [
        _minimal_case_result(
            id=case.id,
            scope_id=case.scope_id,
            group=case.group or "none",
            message=case.message,
            expect=case.expect,
            expected_tool=case.tool,
            expected_args=case.args,
            error="run error: never actually run",
        )
        for case in dev_case_file.cases
    ]
    report = _minimal_report(cases, eval_name=EvalName.ev3).model_copy(
        update={"set": CaseSet.dev, "data_split": "dev"}
    )
    (tmp_path / "ev3_dev.json").write_text(report.model_dump_json())

    exit_code = main(["--eval", "ev3", "--set", "dev", "--out-dir", str(tmp_path), "--rescore"])

    assert exit_code == 0
    md = (tmp_path / "ev3_dev.md").read_text()
    assert "Rescored at" in md
