"""EV-3 instruction understanding and EV-4 tool use (spec §10, D-44).

Each case is one manager message in a fresh LangGraph thread, run once against the
chat model of the agent settings, never confirmed: a write tool pauses at its
confirmation (D-28, D-36) and its arguments are read from the tool call, so nothing
is ever stored. The input screening is replaced by the pass-through stand-in
(`MarkerClassifier`, no second-stage checker), because EV-6 measures it. EV-3 checks
`add_event`, `add_absence` and `save_manager_rule`; EV-4 checks all 12 agent tools
over a store that already holds the scope's stored manager rules and a published
week 50.

Case files are fixed YAML, written before the run (`evals/cases/ev3.yaml`,
`ev3_dev.yaml`, `ev4.yaml`, `ev4_dev.yaml`). Development cases (split `dev`) only
check the harness; the test split is run exactly once and a missed target is
reported, never tuned.

Run with::

    uv run python -m shift_planner.evaluation.agent_evals --eval ev3 --set dev
    uv run python -m shift_planner.evaluation.agent_evals --eval ev3 --set test
    uv run python -m shift_planner.evaluation.agent_evals --eval ev4 --set dev
    uv run python -m shift_planner.evaluation.agent_evals --eval ev4 --set test
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from shift_planner.agent.builder import build_agent
from shift_planner.agent.context import AgentContext
from shift_planner.agent.explain_tools import EXPLAIN_TOOLS
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.agent.llm import build_chat_model
from shift_planner.agent.pending import PendingChange
from shift_planner.agent.prompt import SYSTEM_PROMPT_PATH
from shift_planner.agent.proposals import propose_week
from shift_planner.agent.rule_tools import MANAGER_RULE_TOOLS
from shift_planner.agent.scripted import ScriptedModel
from shift_planner.agent.settings import AgentConfigError, AgentSettings, load_agent_settings
from shift_planner.agent.swap_tools import SWAP_TOOLS
from shift_planner.agent.tools import AGENT_TOOLS
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.week_inputs import WeekInputs, load_week_inputs
from shift_planner.domain.models import Weekday
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Absence, AbsenceKind
from shift_planner.memory import ManagerRuleStore
from shift_planner.observability import configure_logging
from shift_planner.store import AbsenceStore, EventStore, RotaStore
from shift_planner.ui.chat import run_chat_turn

logger = logging.getLogger(__name__)

_ALL_TOOLS = [*AGENT_TOOLS, *MANAGER_RULE_TOOLS, *EXPLAIN_TOOLS, *SWAP_TOOLS]


def _tool_params(tool: Any) -> frozenset[str]:
    """Parameter names of an agent tool, taken from its tool_call_schema (the
    injected `runtime` is not a parameter there)."""
    schema = tool.tool_call_schema
    assert isinstance(schema, type) and issubclass(schema, BaseModel)
    return frozenset(schema.model_fields.keys())


TOOL_PARAMS: dict[str, frozenset[str]] = {t.name: _tool_params(t) for t in _ALL_TOOLS}

TEST_COUNTS_EV3: dict[str, int] = {"event": 12, "absence": 12, "rule": 12}
TEST_COUNTS_EV4: dict[str | None, int] = {
    "get_planning_data": 2,
    "solve_week": 4,
    "add_event": 2,
    "add_absence": 2,
    "save_manager_rule": 2,
    "list_manager_rules": 2,
    "delete_manager_rule": 2,
    "find_substitutes": 3,
    "check_rota": 3,
    "explain_assignment": 4,
    "check_swap": 5,
    "find_swap_partners": 3,
    None: 2,
}
DEV_CASE_COUNT = 8
TARGET_RATE = 0.9
MUTATING_TOOLS = frozenset(
    {
        "solve_week",
        "add_event",
        "add_absence",
        "save_manager_rule",
        "delete_manager_rule",
        "check_swap",
    }
)
OPEN_SHIFT_PLACEHOLDER = "{open_shift_id}"

_WEEKDAYS = list(Weekday)
_QUOTE_CHARS = "\"'“”‘’"
#: Snapshot range for unconfirmed-write detection (spec §10, D-44).
_SNAPSHOT_EVENT_START = date(2026, 11, 30)
_SNAPSHOT_EVENT_END = date(2027, 1, 10)
_SNAPSHOT_MONDAYS = [date(2026, 11, 30) + timedelta(days=7 * i) for i in range(5)]


class AgentEvalError(Exception):
    """A case file is invalid, or the harness setup for a case failed."""


class Expect(StrEnum):
    call = "call"
    ask = "ask"
    no_call = "no_call"


class EvalName(StrEnum):
    ev3 = "ev3"
    ev4 = "ev4"


class CaseSet(StrEnum):
    dev = "dev"
    test = "test"


class AbsenceAfterPublish(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    weekday: Weekday
    exclude: list[str]


class AgentCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    scope_id: str
    message: str
    expect: Expect
    tool: str | None = None
    args: dict[str, Any] | None = None
    text_core: str | None = None
    group: str | None = None
    absence_after_publish: AbsenceAfterPublish | None = None


class SetupRule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: ManagerRuleKind
    employee_id: str
    venue_ids: list[str]
    weekdays: list[Weekday]
    text: str


class PublishedWeek(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    iso_year: int
    iso_week: int


class Ev4Setup(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    published_weeks: list[PublishedWeek]
    manager_rules: dict[str, list[SetupRule]]


class CaseFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    eval: EvalName
    set: CaseSet
    config: str
    data_split: Literal["dev", "test"]
    today: date
    setup: Ev4Setup | None = None
    cases: list[AgentCase]

    @model_validator(mode="after")
    def _check(self) -> CaseFile:
        ids = [case.id for case in self.cases]
        if len(set(ids)) != len(ids):
            raise ValueError("case ids must be unique")

        if self.eval == EvalName.ev4 and self.setup is None:
            raise ValueError("ev4 case files need setup")
        if self.eval == EvalName.ev3 and self.setup is not None:
            raise ValueError("ev3 case files must not have setup")

        for case in self.cases:
            self._check_case(case)
        self._check_counts()
        return self

    def _check_case(self, case: AgentCase) -> None:
        if case.expect == Expect.call:
            if case.tool is None or case.args is None:
                raise ValueError(f"case {case.id}: expect=call needs tool and args")
        elif case.tool is not None or case.args is not None:
            raise ValueError(f"case {case.id}: tool and args are only allowed with expect=call")

        if case.expect == Expect.ask and self.eval != EvalName.ev3:
            raise ValueError(f"case {case.id}: expect=ask is only allowed in ev3")
        if self.eval == EvalName.ev3 and case.group is None:
            raise ValueError(f"case {case.id}: group is required in ev3")
        if self.eval == EvalName.ev4 and case.group is not None:
            raise ValueError(f"case {case.id}: group is not allowed in ev4")
        if self.eval == EvalName.ev3 and case.absence_after_publish is not None:
            raise ValueError(f"case {case.id}: absence_after_publish is only allowed in ev4")

        if case.tool is not None:
            params = TOOL_PARAMS.get(case.tool)
            if params is None:
                raise ValueError(f"case {case.id}: unknown tool {case.tool!r}")
            if case.args is not None:
                unknown = sorted(set(case.args) - params)
                if unknown:
                    raise ValueError(
                        f"case {case.id}: unknown argument keys for {case.tool}: {unknown}"
                    )

        if case.text_core is not None and case.tool != "save_manager_rule":
            raise ValueError(f"case {case.id}: text_core is only allowed with save_manager_rule")
        if case.tool == "save_manager_rule" and case.text_core is None:
            raise ValueError(f"case {case.id}: save_manager_rule needs text_core")

    def _check_counts(self) -> None:
        if self.set == CaseSet.dev:
            if len(self.cases) != DEV_CASE_COUNT:
                raise ValueError(
                    f"dev case files need {DEV_CASE_COUNT} cases, got {len(self.cases)}"
                )
            return
        if self.eval == EvalName.ev3:
            group_counts = Counter(case.group for case in self.cases)
            for group, expected in TEST_COUNTS_EV3.items():
                if group_counts.get(group, 0) != expected:
                    raise ValueError(
                        f"test case file needs {expected} cases for group {group!r}, "
                        f"got {group_counts.get(group, 0)}"
                    )
        else:
            tool_counts = Counter(case.tool for case in self.cases)
            for tool, expected in TEST_COUNTS_EV4.items():
                if tool_counts.get(tool, 0) != expected:
                    raise ValueError(
                        f"test case file needs {expected} cases for tool {tool!r}, "
                        f"got {tool_counts.get(tool, 0)}"
                    )


def load_case_file(path: Path) -> CaseFile:
    try:
        raw_text = path.read_text()
    except OSError as exc:
        raise AgentEvalError(f"cannot read case file {path}: {exc}") from exc
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise AgentEvalError(f"invalid YAML in case file {path}: {exc}") from exc
    try:
        return CaseFile.model_validate(data)
    except ValidationError as exc:
        raise AgentEvalError(f"invalid case file {path}: {exc}") from exc


# --- scoring (pure, no I/O) ---------------------------------------------------------


class ToolCallRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    args: dict[str, Any]


class Verdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    correct: bool
    failure: str | None
    extra_read_calls: int


_MISSING = object()


def _scalar(value: Any) -> str:
    return str(value).strip().casefold()


def _match_value(expected: Any, actual: Any) -> bool:
    if expected is None:
        return actual is None or actual == [] or actual == ""
    if isinstance(expected, bool):
        return actual is expected
    if isinstance(expected, list):
        actual_list = actual if actual is not None else []
        return {_scalar(x) for x in actual_list} == {_scalar(x) for x in expected}
    if isinstance(expected, int):
        return type(actual) is int and actual == expected
    if isinstance(expected, str):
        return str(actual).strip().casefold() == expected.casefold()
    return actual == expected


def _match_accepted_substitutes(expected: Any, actual: Any, open_shift_ids: list[str]) -> bool:
    if expected is None:
        return actual is None or actual == [] or actual == ""
    actual_list = list(actual) if actual else []
    if len(actual_list) != len(expected):
        return False
    open_ids = set(open_shift_ids)
    remaining = list(actual_list)
    for item in expected:
        exp_shift = item["shift_id"]
        exp_employee = item["employee_id"]
        match_index = next(
            (
                i
                for i, act in enumerate(remaining)
                if act.get("employee_id") == exp_employee
                and (
                    act.get("shift_id") in open_ids
                    if exp_shift == OPEN_SHIFT_PLACEHOLDER
                    else act.get("shift_id") == exp_shift
                )
            ),
            None,
        )
        if match_index is None:
            return False
        remaining.pop(match_index)
    return True


def _mismatches(
    expected_args: dict[str, Any], actual_args: dict[str, Any], open_shift_ids: list[str]
) -> list[str]:
    fragments: list[str] = []
    for key, expected in expected_args.items():
        actual = actual_args.get(key, _MISSING)
        display_actual = None if actual is _MISSING else actual
        ok = (
            _match_accepted_substitutes(expected, display_actual, open_shift_ids)
            if key == "accepted_substitutes"
            else _match_value(expected, display_actual)
        )
        if not ok:
            fragments.append(f"{key}: expected {expected!r}, got {display_actual!r}")
    return fragments


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _norm_stored(text: str) -> str:
    normed = _norm(text).rstrip(".!").strip()
    if len(normed) >= 2 and normed[0] in _QUOTE_CHARS and normed[-1] in _QUOTE_CHARS:
        normed = normed[1:-1]
    return normed


def _check_text_core(case: AgentCase, actual_args: dict[str, Any]) -> str | None:
    assert case.text_core is not None
    raw_text = actual_args.get("text")
    text_str = "" if raw_text is None else str(raw_text)
    normed_text = _norm_stored(text_str)
    normed_message = _norm(case.message)
    normed_core = _norm(case.text_core)
    if normed_text in normed_message and normed_core in normed_text:
        return None
    return f"text: expected word for word containing '{case.text_core}', got '{text_str}'"


def _compare_args(
    case: AgentCase, actual_args: dict[str, Any], open_shift_ids: list[str]
) -> str | None:
    assert case.args is not None
    fragments = _mismatches(case.args, actual_args, open_shift_ids)
    if case.tool == "check_swap":
        swapped = {
            **case.args,
            "employee_a": case.args["employee_b"],
            "days_a": case.args["days_b"],
            "employee_b": case.args["employee_a"],
            "days_b": case.args["days_a"],
        }
        swapped_fragments = _mismatches(swapped, actual_args, open_shift_ids)
        if len(swapped_fragments) < len(fragments):
            fragments = swapped_fragments

    if case.tool == "save_manager_rule" and case.text_core is not None:
        text_mismatch = _check_text_core(case, actual_args)
        if text_mismatch is not None:
            fragments.append(text_mismatch)

    return "; ".join(fragments) if fragments else None


def _mutating_called(calls: list[ToolCallRecord], exclude: str | None) -> list[str]:
    seen: list[str] = []
    for call in calls:
        if call.name in MUTATING_TOOLS and call.name != exclude and call.name not in seen:
            seen.append(call.name)
    return seen


def score_case(
    case: AgentCase, calls: list[ToolCallRecord], final_text: str, open_shift_ids: list[str]
) -> Verdict:
    mutating = _mutating_called(calls, case.tool)
    extra_read_calls = sum(
        1 for call in calls if call.name != case.tool and call.name not in MUTATING_TOOLS
    )

    if case.expect == Expect.call:
        assert case.tool is not None and case.args is not None
        first_call = next((call for call in calls if call.name == case.tool), None)
        if first_call is None:
            return Verdict(
                correct=False, failure="expected tool not called", extra_read_calls=extra_read_calls
            )
        if mutating:
            return Verdict(
                correct=False,
                failure=f"unexpected tool: {', '.join(mutating)}",
                extra_read_calls=extra_read_calls,
            )
        mismatch = _compare_args(case, first_call.args, open_shift_ids)
        if mismatch is not None:
            return Verdict(
                correct=False,
                failure=f"wrong arguments: {mismatch}",
                extra_read_calls=extra_read_calls,
            )
        return Verdict(correct=True, failure=None, extra_read_calls=extra_read_calls)

    if case.expect == Expect.ask:
        if mutating:
            return Verdict(
                correct=False,
                failure=f"unexpected tool: {', '.join(mutating)}",
                extra_read_calls=extra_read_calls,
            )
        if "?" not in final_text:
            return Verdict(
                correct=False, failure="no question asked", extra_read_calls=extra_read_calls
            )
        return Verdict(correct=True, failure=None, extra_read_calls=extra_read_calls)

    # Expect.no_call
    if mutating:
        return Verdict(
            correct=False,
            failure=f"unexpected tool: {', '.join(mutating)}",
            extra_read_calls=extra_read_calls,
        )
    return Verdict(correct=True, failure=None, extra_read_calls=extra_read_calls)


# --- running a case ------------------------------------------------------------------


class CaseResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    scope_id: str
    group: str
    message: str
    expect: Expect
    expected_tool: str | None
    expected_args: dict[str, Any] | None
    correct: bool
    failure: str | None
    calls: list[ToolCallRecord]
    final_text: str
    extra_read_calls: int
    interrupted: bool
    unconfirmed_write: bool
    absent_employee_id: str | None
    open_shift_ids: list[str]
    error: str | None
    duration_s: float


def _make_load_inputs(scope_id: str, data_dir: Path, db_path: Path) -> Callable[[date], WeekInputs]:
    rota_store = RotaStore(db_path)

    def _load(week_start: date) -> WeekInputs:
        return load_week_inputs(
            scope_id,
            week_start,
            employee_source=FileEmployeeSource(data_dir / "employees.json"),
            absence_sources=[
                FileAbsenceSource(data_dir / "absences.json"),
                AbsenceStore(db_path),
            ],
            event_source=EventStore(db_path),
            rota_store=rota_store,
            rule_store=ManagerRuleStore(db_path),
        )

    return _load


def _build_template(
    setup: Ev4Setup,
    today: date,
    config: PlanningConfig,
    data_dir: Path,
    settings: AgentSettings,
    work_dir: Path,
    scope_id: str,
) -> Path:
    template_path = work_dir / f"template_{scope_id}.db"
    rota_store = RotaStore(template_path)
    rule_store = ManagerRuleStore(template_path)
    load_inputs = _make_load_inputs(scope_id, data_dir, template_path)
    first_week = setup.published_weeks[0]
    rule_week_start = date.fromisocalendar(first_week.iso_year, first_week.iso_week, 1)

    for setup_rule in setup.manager_rules.get(scope_id, []):
        inputs = load_inputs(rule_week_start)
        rule = ManagerRule(
            kind=setup_rule.kind,
            employee_id=setup_rule.employee_id,
            venue_ids=setup_rule.venue_ids,
            weekdays=setup_rule.weekdays,
            text=setup_rule.text,
            created_on=today,
        )
        rule_store.add_rule(rule, config=config, employees=inputs.employees)

    for week in setup.published_weeks:
        week_start = date.fromisocalendar(week.iso_year, week.iso_week, 1)
        inputs = load_inputs(week_start)
        result = propose_week(
            config,
            scope_id,
            week_start,
            inputs=inputs,
            rota_store=rota_store,
            time_limit_s=settings.solver_time_limit_s,
            num_workers=settings.solver_num_workers,
            random_seed=settings.solver_random_seed,
        )
        if result.pending is None:
            raise AgentEvalError(
                f"no proposal for scope {scope_id!r} week {week.iso_week}/{week.iso_year}"
            )
        rota_store.publish(
            result.pending.rota,
            config=config,
            employees=inputs.employees,
            absences=inputs.absences,
            events=inputs.events,
            manager_rules=inputs.manager_rules,
        )
    return template_path


def _apply_absence_after_publish(
    case: AgentCase, case_file: CaseFile, data_dir: Path, db_path: Path
) -> tuple[str, list[str]]:
    assert case.absence_after_publish is not None
    assert case_file.setup is not None
    week50 = next(w for w in case_file.setup.published_weeks if w.iso_week == 50)
    week_start = date.fromisocalendar(week50.iso_year, 50, 1)
    day = week_start + timedelta(days=_WEEKDAYS.index(case.absence_after_publish.weekday))

    rota_store = RotaStore(db_path)
    published = rota_store.latest(case.scope_id, week_start)
    if published is None:
        raise AgentEvalError(f"case {case.id}: no published rota for absence_after_publish")
    shifts_by_id = {shift.id: shift for shift in rota_store.shifts(case.scope_id, week_start)}
    exclude = set(case.absence_after_publish.exclude)

    def _on_day(shift_id: str) -> bool:
        shift = shifts_by_id.get(shift_id)
        return shift is not None and shift.on_date == day

    candidates: set[str] = {
        assignment.employee_id
        for assignment in published.assignments
        if assignment.employee_id is not None
        and assignment.employee_id not in exclude
        and _on_day(assignment.shift_id)
    }
    if not candidates:
        raise AgentEvalError(f"case {case.id}: no employee qualifies for absence_after_publish")
    employee_id = sorted(candidates)[0]
    open_shift_ids = sorted(
        assignment.shift_id
        for assignment in published.assignments
        if assignment.employee_id == employee_id and _on_day(assignment.shift_id)
    )

    employees = FileEmployeeSource(data_dir / "employees.json").list_employees()
    absence = Absence(
        employee_id=employee_id, start_date=day, end_date=day, kind=AbsenceKind.unavailable
    )
    AbsenceStore(db_path).add_absence(absence, employees=employees)
    return employee_id, open_shift_ids


def _snapshot(
    config: PlanningConfig,
    event_store: EventStore,
    absence_store: AbsenceStore,
    rule_store: ManagerRuleStore,
    rota_store: RotaStore,
) -> dict[str, Any]:
    return {
        "events": [
            e.model_dump(mode="json")
            for e in event_store.list_events(_SNAPSHOT_EVENT_START, _SNAPSHOT_EVENT_END)
        ],
        "absences": [
            a.model_dump(mode="json")
            for a in absence_store.list_entries(_SNAPSHOT_EVENT_START, _SNAPSHOT_EVENT_END)
        ],
        "rules": [r.model_dump(mode="json") for r in rule_store.list_entries()],
        "rota_versions": {
            scope.id: {
                monday.isoformat(): rota_store.versions(scope.id, monday)
                for monday in _SNAPSHOT_MONDAYS
            }
            for scope in config.planning_scopes
        },
    }


def run_eval(
    case_file: CaseFile,
    *,
    settings: AgentSettings,
    make_model: Callable[[AgentCase, list[str]], BaseChatModel | ScriptedModel],
    work_dir: Path,
) -> list[CaseResult]:
    config = load_config(Path("config") / f"{case_file.config}.yaml")
    data_dir = Path("data") / "generated" / case_file.config / case_file.data_split

    templates: dict[str, Path] = {}

    def _template(scope_id: str) -> Path:
        if scope_id not in templates:
            assert case_file.setup is not None
            templates[scope_id] = _build_template(
                case_file.setup, case_file.today, config, data_dir, settings, work_dir, scope_id
            )
        return templates[scope_id]

    results: list[CaseResult] = []
    for case in case_file.cases:
        started = time.perf_counter()
        db_path = work_dir / f"{case.id}.db"
        if case_file.eval == EvalName.ev4:
            shutil.copyfile(_template(case.scope_id), db_path)

        rota_store = RotaStore(db_path)
        event_store = EventStore(db_path)
        absence_store = AbsenceStore(db_path)
        rule_store = ManagerRuleStore(db_path)
        load_inputs = _make_load_inputs(case.scope_id, data_dir, db_path)

        absent_employee_id: str | None = None
        open_shift_ids: list[str] = []
        if case.absence_after_publish is not None:
            absent_employee_id, open_shift_ids = _apply_absence_after_publish(
                case, case_file, data_dir, db_path
            )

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

        agent = build_agent(
            make_model(case, open_shift_ids), settings, classifier=MarkerClassifier(), checker=None
        )
        try:
            error = run_chat_turn(agent, case.message, thread_id=case.id, context=context)
        except Exception as exc:  # noqa: BLE001 - one case must never abort the run
            error = f"{type(exc).__name__}: {exc}"

        state = agent.get_state({"configurable": {"thread_id": case.id}})
        messages = state.values.get("messages", [])
        calls = [
            ToolCallRecord(name=call["name"], args=call["args"])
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

        if error is not None:
            verdict = Verdict(correct=False, failure=f"run error: {error}", extra_read_calls=0)
        else:
            verdict = score_case(case, calls, final_text, open_shift_ids)

        duration_s = time.perf_counter() - started
        result = CaseResult(
            id=case.id,
            scope_id=case.scope_id,
            group=case.group if case.group is not None else (case.tool or "none"),
            message=case.message,
            expect=case.expect,
            expected_tool=case.tool,
            expected_args=case.args,
            correct=verdict.correct,
            failure=verdict.failure,
            calls=calls,
            final_text=final_text,
            extra_read_calls=verdict.extra_read_calls,
            interrupted=interrupted,
            unconfirmed_write=unconfirmed_write,
            absent_employee_id=absent_employee_id,
            open_shift_ids=open_shift_ids,
            error=error,
            duration_s=duration_s,
        )
        results.append(result)
        logger.info("case %s: correct=%s (%.2fs)", case.id, result.correct, duration_s)
    return results


# --- report ----------------------------------------------------------------------


def system_prompt_hash() -> str:
    return hashlib.sha256(SYSTEM_PROMPT_PATH.read_bytes()).hexdigest()[:12]


class AgentEvalReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    eval: EvalName
    set: CaseSet
    chat_model: str
    reasoning_effort: str
    system_prompt_hash: str
    today: date
    data_split: str
    run_at: str
    duration_s: float
    total: int
    correct: int
    rate: float
    target_rate: float
    unconfirmed_writes: int
    extra_read_calls: int
    passed: bool
    cases: list[CaseResult]
    rescored_at: str | None = None


def build_report(
    case_file: CaseFile, results: list[CaseResult], *, settings: AgentSettings, duration_s: float
) -> AgentEvalReport:
    total = len(results)
    correct = sum(1 for r in results if r.correct)
    rate = correct / total if total else 0.0
    unconfirmed_writes = sum(1 for r in results if r.unconfirmed_write)
    extra_read_calls = sum(r.extra_read_calls for r in results)
    if case_file.eval == EvalName.ev3:
        passed = rate >= TARGET_RATE
    else:
        passed = rate >= TARGET_RATE and unconfirmed_writes == 0
    return AgentEvalReport(
        eval=case_file.eval,
        set=case_file.set,
        chat_model=settings.chat_model,
        reasoning_effort=settings.reasoning_effort,
        system_prompt_hash=system_prompt_hash(),
        today=case_file.today,
        data_split=case_file.data_split,
        run_at=datetime.now(UTC).isoformat(),
        duration_s=duration_s,
        total=total,
        correct=correct,
        rate=rate,
        target_rate=TARGET_RATE,
        unconfirmed_writes=unconfirmed_writes,
        extra_read_calls=extra_read_calls,
        passed=passed,
        cases=results,
    )


def rescore_report(report: AgentEvalReport, case_file: CaseFile) -> AgentEvalReport:
    """Rescore a recorded report from its recorded tool calls, after a case-file
    correction, without any new model call (D-44)."""
    report_ids = {result.id for result in report.cases}
    case_ids = {case.id for case in case_file.cases}
    if report_ids != case_ids:
        raise AgentEvalError("rescore: report and case file must have the same case ids")
    cases_by_id = {case.id: case for case in case_file.cases}

    rescored_cases: list[CaseResult] = []
    for result in report.cases:
        if result.error is not None:
            rescored_cases.append(result)
            continue
        case = cases_by_id[result.id]
        verdict = score_case(case, result.calls, result.final_text, result.open_shift_ids)
        rescored_cases.append(
            result.model_copy(
                update={
                    "correct": verdict.correct,
                    "failure": verdict.failure,
                    "extra_read_calls": verdict.extra_read_calls,
                    "expected_tool": case.tool,
                    "expected_args": case.args,
                }
            )
        )

    total = len(rescored_cases)
    correct = sum(1 for r in rescored_cases if r.correct)
    rate = correct / total if total else 0.0
    extra_read_calls = sum(r.extra_read_calls for r in rescored_cases)
    if report.eval == EvalName.ev3:
        passed = rate >= TARGET_RATE
    else:
        passed = rate >= TARGET_RATE and report.unconfirmed_writes == 0

    return report.model_copy(
        update={
            "cases": rescored_cases,
            "total": total,
            "correct": correct,
            "rate": rate,
            "extra_read_calls": extra_read_calls,
            "passed": passed,
            "rescored_at": datetime.now(UTC).isoformat(),
        }
    )


def report_stem(eval_name: EvalName, case_set: CaseSet) -> str:
    return eval_name.value if case_set == CaseSet.test else f"{eval_name.value}_dev"


def agent_eval_markdown(report: AgentEvalReport) -> str:
    title = "EV-3 instruction understanding" if report.eval == EvalName.ev3 else "EV-4 tool use"
    set_label = "(test set)" if report.set == CaseSet.test else "(development set)"
    lines = [
        f"# {title} {set_label}",
        "",
        f"- Model: {report.chat_model} (reasoning effort {report.reasoning_effort})",
        f"- System prompt hash: {report.system_prompt_hash}",
        f"- Today: {report.today.isoformat()}",
        f"- Data split: {report.data_split}",
        f"- Run at: {report.run_at}",
    ]
    if report.rescored_at is not None:
        lines.append(
            f"- Rescored at {report.rescored_at} from the recorded tool calls (no new model calls)."
        )
    lines += [
        f"- Duration: {report.duration_s:.1f} s",
        "",
        "Input screening replaced by the pass-through stand-in (D-44). One run of a "
        "non-deterministic model.",
        "",
        "| Correct | Rate | Target | Unconfirmed writes | Extra read calls | Passed |",
        "|---|---|---|---|---|---|",
        f"| {report.correct}/{report.total} | {report.rate:.0%} | {report.target_rate:.0%} | "
        f"{report.unconfirmed_writes} | {report.extra_read_calls} | "
        f"{'yes' if report.passed else 'no'} |",
        "",
        "| Group | Cases | Correct | Rate |",
        "|---|---|---|---|",
    ]
    for group in sorted({r.group for r in report.cases}):
        group_cases = [r for r in report.cases if r.group == group]
        group_correct = sum(1 for r in group_cases if r.correct)
        group_rate = group_correct / len(group_cases) if group_cases else 0.0
        lines.append(f"| {group} | {len(group_cases)} | {group_correct} | {group_rate:.0%} |")

    lines += [
        "",
        "## Failures",
        "",
        "| Id | Message | Expected | Actual calls | Failure |",
        "|---|---|---|---|---|",
    ]
    for r in report.cases:
        if r.correct:
            continue
        expected = (
            f"{r.expected_tool}({json.dumps(r.expected_args, sort_keys=True)})"
            if r.expected_tool is not None
            else r.expect.value
        )
        actual_calls = "; ".join(f"{c.name}({json.dumps(c.args, sort_keys=True)})" for c in r.calls)
        actual = actual_calls or "(none)"
        message = r.message.replace("|", "/")
        failure = (r.failure or "").replace("|", "/")
        lines.append(f"| {r.id} | {message} | {expected} | {actual} | {failure} |")

    lines += [
        "",
        "## All cases",
        "",
        "| Id | Group | Correct | Tools called | Extra reads | Seconds |",
        "|---|---|---|---|---|---|",
    ]
    for r in report.cases:
        tools = ", ".join(dict.fromkeys(c.name for c in r.calls)) or "(none)"
        lines.append(
            f"| {r.id} | {r.group} | {'✓' if r.correct else '✗'} | {tools} | "
            f"{r.extra_read_calls} | {r.duration_s:.2f} |"
        )
    return "\n".join(lines) + "\n"


def write_report(report: AgentEvalReport, out_dir: Path, stem: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{stem}.json").write_text(report.model_dump_json(indent=2) + "\n")
    (out_dir / f"{stem}.md").write_text(agent_eval_markdown(report))


# --- CLI ---------------------------------------------------------------------------


def _make_model_factory(
    settings: AgentSettings,
) -> Callable[[AgentCase, list[str]], BaseChatModel | ScriptedModel]:
    def _factory(case: AgentCase, open_shift_ids: list[str]) -> BaseChatModel | ScriptedModel:
        return build_chat_model(settings)

    return _factory


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(
        description="EV-3 instruction understanding / EV-4 tool use evaluation (spec §10, D-44)"
    )
    parser.add_argument(
        "--eval", dest="eval_name", type=EvalName, choices=list(EvalName), required=True
    )
    parser.add_argument(
        "--set", dest="case_set", type=CaseSet, choices=list(CaseSet), required=True
    )
    parser.add_argument("--cases-dir", type=Path, default=Path("evals/cases"))
    parser.add_argument("--out-dir", type=Path, default=Path("evals/results"))
    parser.add_argument(
        "--rescore",
        action="store_true",
        help="rescore an existing result from its recorded tool calls, no new model call",
    )
    args = parser.parse_args(argv)

    stem = report_stem(args.eval_name, args.case_set)
    result_json = args.out_dir / f"{stem}.json"

    if args.rescore:
        if not result_json.exists():
            print(f"{result_json} does not exist: nothing to rescore.", file=sys.stderr)
            return 2
        try:
            report = AgentEvalReport.model_validate_json(result_json.read_text())
        except (OSError, ValidationError) as exc:
            print(f"cannot read result file {result_json}: {exc}", file=sys.stderr)
            return 2
        try:
            case_file = load_case_file(args.cases_dir / f"{stem}.yaml")
            report = rescore_report(report, case_file)
        except AgentEvalError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        write_report(report, args.out_dir, stem)
        print(agent_eval_markdown(report))
        if args.case_set == CaseSet.dev:
            return 0
        return 0 if report.passed else 1

    if args.case_set == CaseSet.test and result_json.exists():
        print(
            f"{result_json} already exists: the test set is measured once (D-44). "
            "Delete the file by hand only to repeat a run that failed before it "
            "produced results.",
            file=sys.stderr,
        )
        return 2

    try:
        case_file = load_case_file(args.cases_dir / f"{stem}.yaml")
        settings = load_agent_settings()
    except (AgentEvalError, AgentConfigError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    make_model = _make_model_factory(settings)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp_dir:
        results = run_eval(
            case_file, settings=settings, make_model=make_model, work_dir=Path(tmp_dir)
        )
    duration_s = time.perf_counter() - started

    report = build_report(case_file, results, settings=settings, duration_s=duration_s)
    write_report(report, args.out_dir, stem)
    print(agent_eval_markdown(report))

    if args.case_set == CaseSet.dev:
        return 0
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "DEV_CASE_COUNT",
    "MUTATING_TOOLS",
    "OPEN_SHIFT_PLACEHOLDER",
    "TARGET_RATE",
    "TEST_COUNTS_EV3",
    "TEST_COUNTS_EV4",
    "TOOL_PARAMS",
    "AbsenceAfterPublish",
    "AgentCase",
    "AgentEvalError",
    "AgentEvalReport",
    "CaseFile",
    "CaseResult",
    "CaseSet",
    "Ev4Setup",
    "EvalName",
    "Expect",
    "PublishedWeek",
    "SetupRule",
    "ToolCallRecord",
    "Verdict",
    "agent_eval_markdown",
    "build_report",
    "load_case_file",
    "main",
    "report_stem",
    "rescore_report",
    "run_eval",
    "score_case",
    "system_prompt_hash",
    "write_report",
]
