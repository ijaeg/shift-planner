from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from shift_planner.config import __main__ as cli
from shift_planner.config.loader import ConfigError, load_config

REPO_ROOT = Path(__file__).resolve().parents[2]


def valid_config() -> dict[str, Any]:
    return {
        "areas": [
            {"area": "kitchen", "roles": ["cook"]},
            {"area": "service", "roles": ["service_lead", "station"]},
            {"area": "dishwashing", "roles": ["dishwasher"]},
        ],
        "extra_qualifications": ["bar_strong", "event_lead"],
        "venues": [
            {
                "id": "v1",
                "name": "Venue One",
                "type": "fixed_hours",
                "opening_hours": {
                    "mon": {"open": "10:00", "close": "20:00"},
                },
                "shift_templates": [
                    {
                        "id": "t1",
                        "weekdays": ["mon"],
                        "start": "10:00",
                        "end": "18:00",
                        "area": "service",
                        "role": "station",
                        "headcount": 1,
                    }
                ],
            },
            {
                "id": "v2",
                "name": "Venue Two",
                "type": "event_only",
                "opening_hours": {},
                "shift_templates": [],
            },
        ],
        "planning_scopes": [
            {"id": "s1", "name": "Scope One", "areas": ["service"]},
            {"id": "s2", "name": "Scope Two", "areas": ["kitchen", "dishwashing"]},
        ],
        "event_staffing": {
            "areas": {
                "kitchen": {"role": "cook", "guests_per_staff": 40},
                "service": {"role": "station", "guests_per_staff": 30},
                "dishwashing": {"role": "dishwasher", "fixed_headcount": 1},
            },
            "lead_area": "service",
            "lead_role": "service_lead",
            "lead_qualification": "event_lead",
            "lead_excluded_roles": ["station"],
            "latest_end": "02:00",
        },
        "labour_law": {
            "daily_max_min": 600,
            "rest_min": 660,
            "shortened_rest": None,
            "breaks": [
                {"worked_more_than_min": 360, "break_min": 30},
                {"worked_more_than_min": 540, "break_min": 45},
            ],
            "split_break_max_min": 180,
            "split_span_max_min": 540,
            "split_span_includes_break": True,
            "mini_job_monthly_cap_eur": 603,
        },
    }


def write_and_load(tmp_path: Path, data: dict[str, Any]) -> Any:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(data))
    return load_config(config_path)


def test_valid_base_config_loads(tmp_path: Path) -> None:
    write_and_load(tmp_path, valid_config())


def test_three_venues_sample_loads() -> None:
    load_config(REPO_ROOT / "config" / "three_venues.yaml")


def test_single_venue_sample_loads() -> None:
    load_config(REPO_ROOT / "config" / "single_venue.yaml")


def test_missing_file_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="could not read"):
        load_config(tmp_path / "does_not_exist.yaml")


def test_invalid_yaml_raises_config_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.yaml"
    path.write_text("areas: [unterminated\n")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(path)


def test_unknown_top_level_field_rejected(tmp_path: Path) -> None:
    data = valid_config()
    data["unknown_field"] = True
    with pytest.raises(ConfigError):
        write_and_load(tmp_path, data)


def _mutate(fn: Any) -> dict[str, Any]:
    data = copy.deepcopy(valid_config())
    fn(data)
    return data


NEGATIVE_CASES: dict[str, Any] = {
    "area_missing": lambda d: d["areas"].pop(),
    "area_duplicated": lambda d: d["areas"].append(copy.deepcopy(d["areas"][0])),
    "role_id_collides_across_areas": lambda d: d["areas"][1]["roles"].append("cook"),
    "extra_qualification_collides_with_role": lambda d: d["extra_qualifications"].append("cook"),
    "venue_id_not_unique": lambda d: d["venues"][1].__setitem__("id", d["venues"][0]["id"]),
    "venue_name_not_unique": lambda d: d["venues"][1].__setitem__("name", d["venues"][0]["name"]),
    "shift_template_id_not_unique": lambda d: d["venues"][0]["shift_templates"].append(
        copy.deepcopy(d["venues"][0]["shift_templates"][0])
    ),
    "template_role_not_in_area": lambda d: d["venues"][0]["shift_templates"][0].__setitem__(
        "role", "cook"
    ),
    "requires_qualification_unknown": lambda d: d["venues"][0]["shift_templates"][0].__setitem__(
        "requires_qualification", "unknown_qual"
    ),
    "template_weekday_without_opening_hours": lambda d: d["venues"][0]["shift_templates"][
        0
    ].__setitem__("weekdays", ["tue"]),
    "event_only_venue_has_opening_hours": lambda d: d["venues"][1].__setitem__(
        "opening_hours", {"mon": {"open": "10:00", "close": "20:00"}}
    ),
    "event_only_venue_has_templates": lambda d: d["venues"][1].__setitem__(
        "shift_templates", copy.deepcopy(d["venues"][0]["shift_templates"])
    ),
    "fixed_hours_venue_missing_opening_hours": lambda d: d["venues"][0].__setitem__(
        "opening_hours", {}
    ),
    "fixed_hours_venue_missing_templates": lambda d: d["venues"][0].__setitem__(
        "shift_templates", []
    ),
    "planning_scope_id_not_unique": lambda d: d["planning_scopes"][1].__setitem__(
        "id", d["planning_scopes"][0]["id"]
    ),
    "area_in_two_scopes": lambda d: d["planning_scopes"][1]["areas"].append("service"),
    "area_in_no_scope": lambda d: d["planning_scopes"][1].__setitem__("areas", ["kitchen"]),
    "event_lead_role_not_in_lead_area": lambda d: d["event_staffing"].__setitem__(
        "lead_role", "cook"
    ),
    "event_area_unknown_area_key": lambda d: d["event_staffing"]["areas"].__setitem__(
        "unknown_area", {"role": "cook", "guests_per_staff": 25}
    ),
    "event_area_role_not_in_area": lambda d: d["event_staffing"]["areas"]["kitchen"].__setitem__(
        "role", "station"
    ),
    "event_area_neither_number_set": lambda d: d["event_staffing"]["areas"]["kitchen"].pop(
        "guests_per_staff"
    ),
    "event_area_both_numbers_set": lambda d: d["event_staffing"]["areas"]["kitchen"].__setitem__(
        "fixed_headcount", 1
    ),
    "event_area_value_below_one": lambda d: d["event_staffing"]["areas"]["kitchen"].__setitem__(
        "guests_per_staff", 0
    ),
    "event_lead_qualification_not_extra_qualification": lambda d: d["event_staffing"].__setitem__(
        "lead_qualification", "not_a_known_qualification"
    ),
    "event_lead_excluded_roles_empty": lambda d: d["event_staffing"].__setitem__(
        "lead_excluded_roles", []
    ),
    "event_lead_excluded_roles_duplicate": lambda d: d["event_staffing"].__setitem__(
        "lead_excluded_roles", ["station", "station"]
    ),
    "event_lead_excluded_roles_not_role_of_lead_area": lambda d: d["event_staffing"].__setitem__(
        "lead_excluded_roles", ["cook"]
    ),
    "event_lead_role_in_excluded_roles": lambda d: d["event_staffing"].__setitem__(
        "lead_excluded_roles", ["service_lead"]
    ),
}


@pytest.mark.parametrize("name", sorted(NEGATIVE_CASES))
def test_negative_case_raises_config_error(tmp_path: Path, name: str) -> None:
    data = _mutate(NEGATIVE_CASES[name])
    with pytest.raises(ConfigError):
        write_and_load(tmp_path, data)


def test_cli_exits_zero_on_valid_file() -> None:
    assert cli.main([str(REPO_ROOT / "config" / "three_venues.yaml")]) == 0


def test_cli_exits_one_on_invalid_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.yaml"
    assert cli.main([str(missing)]) == 1


def test_cli_exits_one_on_wrong_argument_count() -> None:
    assert cli.main([]) == 1
