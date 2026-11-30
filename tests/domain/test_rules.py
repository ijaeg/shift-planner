from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from shift_planner.domain.rules import ManagerRule, ManagerRuleKind, StoredManagerRule

CREATED_ON = date(2026, 11, 30)


# --- valid rules of every kind ---------------------------------------------------


def test_no_split_shift_rule_defaults_to_empty_lists() -> None:
    rule = ManagerRule(
        kind=ManagerRuleKind.no_split_shift,
        employee_id="service-04",
        text="no split shifts",
        created_on=CREATED_ON,
    )

    assert rule.kind == ManagerRuleKind.no_split_shift
    assert rule.venue_ids == []
    assert rule.weekdays == []
    assert rule.created_on == CREATED_ON


def test_only_venues_rule_keeps_its_venues() -> None:
    rule = ManagerRule(
        kind=ManagerRuleKind.only_venues,
        employee_id="service-04",
        venue_ids=["restaurant"],
        text="works only in the restaurant",
        created_on=CREATED_ON,
    )

    assert rule.venue_ids == ["restaurant"]
    assert rule.weekdays == []


def test_not_on_weekdays_rule_keeps_its_weekdays() -> None:
    rule = ManagerRule(
        kind=ManagerRuleKind.not_on_weekdays,
        employee_id="service-04",
        weekdays=["sun"],
        text="never on Sundays",
        created_on=CREATED_ON,
    )

    assert rule.weekdays == ["sun"]
    assert rule.venue_ids == []


def test_stored_manager_rule_carries_its_number() -> None:
    rule = ManagerRule(
        kind=ManagerRuleKind.no_split_shift,
        employee_id="service-04",
        text="no split shifts",
        created_on=CREATED_ON,
    )

    assert StoredManagerRule(number=3, rule=rule).number == 3


# --- the seven invalid cases ------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        (
            {"kind": "no_split_shift", "text": "   "},
            "manager rule: text must not be empty",
        ),
        (
            {"kind": "only_venues", "venue_ids": ["restaurant", "restaurant"]},
            "manager rule: venue_ids must not contain duplicates",
        ),
        (
            {"kind": "not_on_weekdays", "weekdays": ["sun", "sun"]},
            "manager rule: weekdays must not contain duplicates",
        ),
        (
            {"kind": "only_venues"},
            "manager rule only_venues: venue_ids must be non-empty",
        ),
        (
            {"kind": "no_split_shift", "venue_ids": ["restaurant"]},
            "manager rule no_split_shift: venue_ids must be empty",
        ),
        (
            {"kind": "not_on_weekdays"},
            "manager rule not_on_weekdays: weekdays must be non-empty",
        ),
        (
            {"kind": "only_venues", "venue_ids": ["restaurant"], "weekdays": ["sun"]},
            "manager rule only_venues: weekdays must be empty",
        ),
    ],
)
def test_invalid_manager_rule_raises(kwargs: dict[str, object], message: str) -> None:
    data: dict[str, object] = {
        "employee_id": "service-04",
        "text": "some instruction",
        "created_on": CREATED_ON,
    }
    data.update(kwargs)

    with pytest.raises(ValidationError, match=message):
        ManagerRule.model_validate(data)
