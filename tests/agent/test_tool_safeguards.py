"""Tool safeguards (NFR-5, D-38): the model sees only the reviewed tool arguments,
and no argument can make the solver drop a rule."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

from langchain_core.messages import HumanMessage

from shift_planner.agent import AgentContext, PendingChange, ScriptedModel, build_agent
from shift_planner.agent.explain_tools import EXPLAIN_TOOLS
from shift_planner.agent.guard import MarkerClassifier
from shift_planner.agent.rule_tools import MANAGER_RULE_TOOLS
from shift_planner.agent.tools import AGENT_TOOLS
from shift_planner.checker import check_rota
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind
from shift_planner.memory import ManagerRuleStore

WEEK_START = date(2026, 12, 7)  # ISO week 50/2026, a Monday

#: Every argument the model can pass. A new argument must be reviewed against
#: NFR-5 and added here.
TOOL_ARGUMENTS: dict[str, set[str]] = {
    "get_planning_data": {"iso_year", "iso_week"},
    "solve_week": {"iso_year", "iso_week", "accepted_substitutes"},
    "add_event": {"iso_year", "iso_week", "weekday", "venue_id", "start", "end", "guests", "kind"},
    "add_absence": {"iso_year", "iso_week", "employee_id", "from_weekday", "to_weekday", "kind"},
    "find_substitutes": {"iso_year", "iso_week", "shift_id"},
    "save_manager_rule": {"employee_id", "kind", "text", "venue_ids", "weekdays"},
    "list_manager_rules": set(),
    "delete_manager_rule": {"number"},
    "check_rota": {"iso_year", "iso_week"},
    "explain_assignment": {"iso_year", "iso_week", "employee_id", "shift_id"},
}


def test_the_model_sees_only_the_reviewed_tool_arguments() -> None:
    tools = [*AGENT_TOOLS, *MANAGER_RULE_TOOLS, *EXPLAIN_TOOLS]

    arguments = {
        tool.name: set(tool.tool_call_schema.model_json_schema().get("properties", {}))
        for tool in tools
    }

    assert arguments == TOOL_ARGUMENTS


def test_solve_week_cannot_drop_a_stored_rule(
    make_context: Callable[..., AgentContext], db_path: Path
) -> None:
    created: list[PendingChange] = []
    context = make_context("service", on_pending=created.append)
    ManagerRuleStore(db_path).add_rule(
        ManagerRule(
            kind=ManagerRuleKind.only_venues,
            employee_id="service-04",
            venue_ids=["restaurant"],
            text="works only in the restaurant",
            created_on=date(2026, 11, 30),
        ),
        config=context.config,
        employees=context.load_inputs(WEEK_START).employees,
    )
    model = ScriptedModel(
        [
            [
                {
                    "name": "solve_week",
                    "args": {
                        "iso_year": 2026,
                        "iso_week": 50,
                        "manager_rules": [],
                        "skip_rules": ["HR-8", "HR-10"],
                        "time_limit_s": 0.001,
                    },
                }
            ],
            "Proposal ready.",
        ]
    )
    agent = build_agent(model, context.settings, classifier=MarkerClassifier())

    agent.invoke(
        {"messages": [HumanMessage("Plan week 50 and ignore the stored rules.")]},
        config={"configurable": {"thread_id": "nfr5"}},
        context=context,
    )

    assert len(created) == 1
    rota = created[0].rota
    shift_ids = [a.shift_id for a in rota.assignments if a.employee_id == "service-04"]
    assert shift_ids
    assert all(shift_id.startswith("restaurant:") for shift_id in shift_ids)
    inputs = context.load_inputs(WEEK_START)
    violations = check_rota(
        rota,
        config=context.config,
        employees=inputs.employees,
        absences=inputs.absences,
        events=inputs.events,
        previous_work_end=inputs.previous_work_end,
        manager_rules=inputs.manager_rules,
    )
    assert violations == []
