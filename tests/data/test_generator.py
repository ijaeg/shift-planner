from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from shift_planner.config.loader import load_config
from shift_planner.data.consistency import check_staff_data
from shift_planner.data.generator import GeneratorProfile, Split, balance_report, generate
from shift_planner.domain.staff import ContractType

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILE_CONFIG_STEMS = ["three_venues", "single_venue"]


def _load_profile(stem: str) -> GeneratorProfile:
    path = REPO_ROOT / "data" / "profiles" / f"{stem}.yaml"
    return GeneratorProfile.model_validate(yaml.safe_load(path.read_text()))


@pytest.mark.parametrize("stem", PROFILE_CONFIG_STEMS)
def test_same_seed_gives_identical_output(stem: str) -> None:
    profile = _load_profile(stem)
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")

    employees_a, absences_a = generate(profile, config, Split.dev)
    employees_b, absences_b = generate(profile, config, Split.dev)

    assert [e.model_dump() for e in employees_a] == [e.model_dump() for e in employees_b]
    assert [a.model_dump() for a in absences_a] == [a.model_dump() for a in absences_b]


@pytest.mark.parametrize("stem", PROFILE_CONFIG_STEMS)
def test_dev_and_test_splits_differ(stem: str) -> None:
    profile = _load_profile(stem)
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")

    employees_dev, _ = generate(profile, config, Split.dev)
    employees_test, _ = generate(profile, config, Split.test)

    assert [e.model_dump() for e in employees_dev] != [e.model_dump() for e in employees_test]


@pytest.mark.parametrize("stem", PROFILE_CONFIG_STEMS)
@pytest.mark.parametrize("split", [Split.dev, Split.test])
def test_counts_per_area_and_contract_type_match_profile(stem: str, split: Split) -> None:
    profile = _load_profile(stem)
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")

    employees, _ = generate(profile, config, split)

    expected: Counter[tuple[str, str]] = Counter()
    for area, groups in profile.staff_groups.items():
        for group in groups:
            expected[(area.value, group.contract.value)] += group.count

    actual: Counter[tuple[str, str]] = Counter(
        (e.area.value, e.contract_type.value) for e in employees
    )
    assert actual == expected


@pytest.mark.parametrize("stem", PROFILE_CONFIG_STEMS)
@pytest.mark.parametrize("split", [Split.dev, Split.test])
def test_all_dates_within_horizon(stem: str, split: Split) -> None:
    profile = _load_profile(stem)
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")

    employees, absences = generate(profile, config, split)

    horizon_start = profile.horizon.start
    horizon_end = profile.horizon.dates[-1]

    for absence in absences:
        assert horizon_start <= absence.start_date <= horizon_end
        assert horizon_start <= absence.end_date <= horizon_end

    for employee in employees:
        for wish in employee.wishes:
            assert horizon_start <= wish.on_date <= horizon_end


@pytest.mark.parametrize("stem", PROFILE_CONFIG_STEMS)
@pytest.mark.parametrize("split", [Split.dev, Split.test])
def test_check_staff_data_passes(stem: str, split: Split) -> None:
    profile = _load_profile(stem)
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")

    employees, absences = generate(profile, config, split)

    check_staff_data(config, employees, absences)


@pytest.mark.parametrize("stem", PROFILE_CONFIG_STEMS)
def test_balance_ratio_at_most_one_for_every_scope(stem: str) -> None:
    profile = _load_profile(stem)
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")

    for row in balance_report(profile, config):
        assert row.ratio <= 1.0, f"{stem}/{row.scope_id}: ratio {row.ratio} exceeds 1.0"


def test_three_venues_expected_ratios() -> None:
    profile = _load_profile("three_venues")
    config = load_config(REPO_ROOT / "config" / "three_venues.yaml")

    ratios = {row.scope_id: row.ratio for row in balance_report(profile, config)}

    assert ratios["kitchen"] == pytest.approx(0.78, abs=0.02)
    assert ratios["service"] == pytest.approx(0.76, abs=0.02)


def test_single_venue_expected_ratio() -> None:
    profile = _load_profile("single_venue")
    config = load_config(REPO_ROOT / "config" / "single_venue.yaml")

    ratios = {row.scope_id: row.ratio for row in balance_report(profile, config)}

    assert ratios["all"] == pytest.approx(0.84, abs=0.02)


def test_horizon_start_must_be_a_monday() -> None:
    profile_path = REPO_ROOT / "data" / "profiles" / "three_venues.yaml"
    profile_data = yaml.safe_load(profile_path.read_text())
    profile_data["horizon"]["start"] = "2026-12-08"  # a Tuesday
    with pytest.raises(ValidationError, match="must be a Monday"):
        GeneratorProfile.model_validate(profile_data)


def test_staff_group_rejects_external_contract() -> None:
    profile_path = REPO_ROOT / "data" / "profiles" / "three_venues.yaml"
    profile_data = yaml.safe_load(profile_path.read_text())
    profile_data["staff_groups"]["kitchen"][0]["contract"] = "external"
    with pytest.raises(ValidationError, match="external"):
        GeneratorProfile.model_validate(profile_data)


@pytest.mark.parametrize("stem", PROFILE_CONFIG_STEMS)
@pytest.mark.parametrize("split", [Split.dev, Split.test])
def test_mini_job_employees_have_zero_balance_and_a_wage(stem: str, split: Split) -> None:
    profile = _load_profile(stem)
    config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")

    employees, _ = generate(profile, config, split)

    mini_jobbers = [e for e in employees if e.contract_type == ContractType.mini_job]
    assert mini_jobbers, "expected at least one mini-jobber in the sample profiles"
    for employee in mini_jobbers:
        assert employee.hour_balance_min == 0
        assert employee.hourly_wage_eur == profile.mini_job_hourly_wage_eur
        assert employee.contract_hours_per_month is None
