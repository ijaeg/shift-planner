from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from datetime import date

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.types import Command

from shift_planner.agent import AgentContext, ScriptedModel, build_agent
from shift_planner.agent import rule_tools as rule_tools_module
from shift_planner.agent import tools as tools_module
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.data.sources import DataSourceError
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.domain.staff import Employee

TODAY = date(2026, 11, 26)  # a Thursday, ISO week 48/2026
TODAY_WEEK_START = date(2026, 11, 23)  # the Monday of TODAY's week

NO_SPLIT_ARGS = {
    "kind": "no_split_shift",
    "employee_id": "service-04",
    "text": "Noah does no split shifts.",
}
NO_SPLIT_TEXT = 'Save rule: Noah V. – no split shifts ("Noah does no split shifts.")'


def _pause(context: AgentContext, name: str, args: dict, thread: str = "t") -> tuple:
    model = ScriptedModel([[{"name": name, "args": args}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    config = {"configurable": {"thread_id": thread}}
    agent.invoke({"messages": [HumanMessage("go")]}, config=config, context=context)
    return agent, config


def _resume(agent, config: dict, context: AgentContext, value: object) -> dict:
    state = agent.get_state(config)
    resume = {item.id: value for item in state.interrupts}
    return agent.invoke(Command(resume=resume), config=config, context=context)


def _run_single_turn(context: AgentContext, name: str, args: dict) -> ToolMessage:
    model = ScriptedModel([[{"name": name, "args": args}], "done"])
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())
    result = agent.invoke(
        {"messages": [HumanMessage("go")]},
        config={"configurable": {"thread_id": "single"}},
        context=context,
    )
    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    return tool_messages[0]


def _employees(context: AgentContext) -> list[Employee]:
    return context.load_inputs(TODAY_WEEK_START).employees


def _store_rule(context: AgentContext, **rule_kwargs: object) -> int:
    data: dict[str, object] = {"created_on": TODAY}
    data.update(rule_kwargs)
    return context.rule_store.add_rule(
        ManagerRule.model_validate(data), config=context.config, employees=_employees(context)
    )


def _tool_result(result: dict) -> dict:
    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    return json.loads(tool_messages[0].content)


# --- save_manager_rule: pause, confirm, reject (D-36) -----------------------------


def test_save_manager_rule_pauses_with_confirmation(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    agent, config = _pause(context, "save_manager_rule", NO_SPLIT_ARGS)

    state = agent.get_state(config)
    assert [item.value for item in state.interrupts] == [
        {"kind": "save_manager_rule", "text": NO_SPLIT_TEXT}
    ]
    assert [m for m in state.values["messages"] if isinstance(m, ToolMessage)] == []
    assert context.rule_store.list_entries() == []


def test_save_manager_rule_confirmed_is_stored(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    agent, config = _pause(context, "save_manager_rule", NO_SPLIT_ARGS)

    result = _resume(agent, config, context, True)

    assert _tool_result(result) == {
        "status": "stored",
        "change": NO_SPLIT_TEXT,
        "number": 1,
        "note": rule_tools_module.RULE_STORED_NOTE,
    }
    entries = context.rule_store.list_entries()
    assert len(entries) == 1
    assert entries[0].number == 1
    assert entries[0].rule == ManagerRule(
        kind=ManagerRuleKind.no_split_shift,
        employee_id="service-04",
        text="Noah does no split shifts.",
        created_on=TODAY,
    )
    assert agent.get_state(config).interrupts == ()
    assert result["messages"][-1].content == "done"


def test_save_manager_rule_rejected_stores_nothing(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    agent, config = _pause(context, "save_manager_rule", NO_SPLIT_ARGS)

    result = _resume(agent, config, context, False)

    assert _tool_result(result) == {
        "status": "rejected",
        "change": NO_SPLIT_TEXT,
        "number": None,
        "note": tools_module.REJECTED_NOTE,
    }
    assert context.rule_store.list_entries() == []


@pytest.mark.parametrize(
    ("args", "expected_text"),
    [
        (
            {
                "kind": "only_venues",
                "employee_id": "service-04",
                "venue_ids": ["bistro", "restaurant"],
                "text": "Noah works only in the restaurant and the bistro.",
            },
            "Save rule: Noah V. – only Demo Restaurant, Demo Bistro "
            '("Noah works only in the restaurant and the bistro.")',
        ),
        (
            {
                "kind": "not_on_weekdays",
                "employee_id": "service-04",
                "weekdays": ["sun", "sat"],
                "text": "Noah never works weekends.",
            },
            'Save rule: Noah V. – not on Sat, Sun ("Noah never works weekends.")',
        ),
    ],
)
def test_save_manager_rule_confirmation_texts(
    make_context: Callable[..., AgentContext], args: dict, expected_text: str
) -> None:
    context = make_context("service")
    agent, config = _pause(context, "save_manager_rule", args)

    state = agent.get_state(config)
    assert [item.value for item in state.interrupts] == [
        {"kind": "save_manager_rule", "text": expected_text}
    ]


@pytest.mark.parametrize(
    ("args", "expected_message"),
    [
        (
            {
                "kind": "no_split_shift",
                "employee_id": "kitchen-06",
                "text": "Max does no split shifts.",
            },
            "unknown employee id 'kitchen-06' in planning scope 'service'",
        ),
        (
            {
                "kind": "only_venues",
                "employee_id": "service-03",
                "venue_ids": ["bistro"],
                "text": "Emma works only in the bistro.",
            },
            "employee 'service-03' is not allowed at venue 'bistro'",
        ),
        (
            {
                "kind": "only_venues",
                "employee_id": "service-04",
                "venue_ids": ["nowhere"],
                "text": "Noah works only nowhere.",
            },
            "unknown venue id 'nowhere'",
        ),
        (
            {
                "kind": "only_venues",
                "employee_id": "service-04",
                "text": "Noah works only in some venues.",
            },
            "Value error, manager rule only_venues: venue_ids must be non-empty",
        ),
        (
            {
                "kind": "no_split_shift",
                "employee_id": "service-04",
                "weekdays": ["sun"],
                "text": "Noah does no split shifts.",
            },
            "Value error, manager rule no_split_shift: weekdays must be empty",
        ),
    ],
)
def test_save_manager_rule_invalid_returns_error_without_pausing(
    make_context: Callable[..., AgentContext], args: dict, expected_message: str
) -> None:
    context = make_context("service")

    message = _run_single_turn(context, "save_manager_rule", args)

    assert json.loads(message.content) == {"error": expected_message}
    assert context.rule_store.list_entries() == []


# --- list_manager_rules (D-36) ----------------------------------------------------


def test_list_manager_rules_empty(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")

    message = _run_single_turn(context, "list_manager_rules", {})

    assert json.loads(message.content) == {
        "scope_id": "service",
        "rules": [],
        "note": rule_tools_module.NO_RULES_NOTE,
    }


def test_list_manager_rules_per_scope(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    assert (
        _store_rule(
            context,
            kind="not_on_weekdays",
            employee_id="service-04",
            weekdays=["sun"],
            text="Noah never works Sundays.",
        )
        == 1
    )
    assert (
        _store_rule(
            context,
            kind="no_split_shift",
            employee_id="kitchen-06",
            text="Max does no split shifts.",
        )
        == 2
    )

    message = _run_single_turn(context, "list_manager_rules", {})

    assert json.loads(message.content) == {
        "scope_id": "service",
        "rules": [
            {
                "number": 1,
                "employee_id": "service-04",
                "pseudonym": "Noah V.",
                "kind": "not_on_weekdays",
                "venue_ids": [],
                "weekdays": ["sun"],
                "summary": "not on Sun",
                "text": "Noah never works Sundays.",
                "created_on": "2026-11-26",
            }
        ],
        "note": rule_tools_module.RULES_NOTE,
    }

    kitchen_message = _run_single_turn(make_context("kitchen"), "list_manager_rules", {})
    kitchen_rules = json.loads(kitchen_message.content)["rules"]
    assert [(rule["number"], rule["pseudonym"], rule["summary"]) for rule in kitchen_rules] == [
        (2, "Max H.", "no split shifts")
    ]


def test_list_manager_rules_data_error(make_context: Callable[..., AgentContext]) -> None:
    def _failing_load_inputs(week_start: date) -> None:
        raise DataSourceError("employees file unreadable")

    context = dataclasses.replace(
        make_context("service"),
        load_inputs=_failing_load_inputs,  # type: ignore[arg-type]
    )

    message = _run_single_turn(context, "list_manager_rules", {})

    assert json.loads(message.content) == {"error": "employees file unreadable"}


# --- delete_manager_rule: pause, confirm, reject (D-36) ---------------------------

DELETE_TEXT = 'Delete rule 1: Noah V. – no split shifts ("Noah does no split shifts.")'


def test_delete_manager_rule_confirmed_deletes(make_context: Callable[..., AgentContext]) -> None:
    context = make_context("service")
    _store_rule(
        context,
        kind="no_split_shift",
        employee_id="service-04",
        text="Noah does no split shifts.",
    )

    agent, config = _pause(context, "delete_manager_rule", {"number": 1})

    state = agent.get_state(config)
    assert [item.value for item in state.interrupts] == [
        {"kind": "delete_manager_rule", "text": DELETE_TEXT}
    ]
    assert [entry.number for entry in context.rule_store.list_entries()] == [1]

    result = _resume(agent, config, context, True)

    assert _tool_result(result) == {
        "status": "deleted",
        "change": DELETE_TEXT,
        "number": 1,
        "note": rule_tools_module.RULE_DELETED_NOTE,
    }
    assert context.rule_store.list_entries() == []


def test_delete_manager_rule_rejected_keeps_the_rule(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _store_rule(
        context,
        kind="no_split_shift",
        employee_id="service-04",
        text="Noah does no split shifts.",
    )

    agent, config = _pause(context, "delete_manager_rule", {"number": 1})
    result = _resume(agent, config, context, False)

    assert _tool_result(result) == {
        "status": "rejected",
        "change": DELETE_TEXT,
        "number": 1,
        "note": tools_module.REJECTED_NOTE,
    }
    assert [entry.number for entry in context.rule_store.list_entries()] == [1]


def test_delete_manager_rule_outside_the_scope_returns_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    assert (
        _store_rule(
            context,
            kind="no_split_shift",
            employee_id="kitchen-06",
            text="Max does no split shifts.",
        )
        == 1
    )

    for number in (1, 2):
        message = _run_single_turn(context, "delete_manager_rule", {"number": number})

        assert json.loads(message.content) == {
            "error": f"unknown manager rule number {number} in planning scope 'service'"
        }
    assert [entry.number for entry in context.rule_store.list_entries()] == [1]


def test_delete_manager_rule_gone_before_the_resume_returns_error(
    make_context: Callable[..., AgentContext],
) -> None:
    context = make_context("service")
    _store_rule(
        context,
        kind="no_split_shift",
        employee_id="service-04",
        text="Noah does no split shifts.",
    )
    agent, config = _pause(context, "delete_manager_rule", {"number": 1})

    context.rule_store.delete_rule(1)
    result = _resume(agent, config, context, True)

    assert _tool_result(result) == {
        "error": "unknown manager rule number 1 in planning scope 'service'"
    }
