"""AGENTS.md rules 3 and 5: no venue names in code; sample data is never hand-edited."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import yaml

from shift_planner.config.loader import load_config
from shift_planner.data.generator import GeneratorProfile, Split, generate

REPO_ROOT = Path(__file__).resolve().parent.parent


def _venue_names() -> list[str]:
    names = []
    for config_path in sorted((REPO_ROOT / "config").glob("*.yaml")):
        data = yaml.safe_load(config_path.read_text())
        for venue in data["venues"]:
            names.append(venue["name"])
    return names


def test_no_venue_name_appears_under_src() -> None:
    names = _venue_names()
    assert names, "expected at least one venue name in config/*.yaml"

    src_files = list((REPO_ROOT / "src").rglob("*.py"))
    assert src_files, "expected source files under src/"

    md_files = list((REPO_ROOT / "src").rglob("*.md"))
    assert md_files, "expected at least one .md file under src/ (e.g. the system prompt)"
    src_files += md_files

    for path in src_files:
        text = path.read_text().lower()
        for name in names:
            assert name.lower() not in text, f"venue name {name!r} found in {path}"


def test_generated_data_is_byte_identical_to_a_fresh_generation() -> None:
    profile_paths = sorted((REPO_ROOT / "data" / "profiles").glob("*.yaml"))
    assert profile_paths, "expected at least one generator profile"

    for profile_path in profile_paths:
        stem = profile_path.stem
        profile = GeneratorProfile.model_validate(yaml.safe_load(profile_path.read_text()))
        config = load_config(REPO_ROOT / "config" / f"{stem}.yaml")

        for split in Split:
            employees, absences = generate(profile, config, split)
            committed_dir = REPO_ROOT / "data" / "generated" / stem / split.value

            expected_employees = (
                json.dumps([e.model_dump(mode="json") for e in employees], indent=2) + "\n"
            )
            expected_absences = (
                json.dumps([a.model_dump(mode="json") for a in absences], indent=2) + "\n"
            )

            assert (committed_dir / "employees.json").read_text() == expected_employees, (
                f"{committed_dir}/employees.json is stale, regenerate with "
                "`uv run python -m shift_planner.data.generator`"
            )
            assert (committed_dir / "absences.json").read_text() == expected_absences, (
                f"{committed_dir}/absences.json is stale, regenerate with "
                "`uv run python -m shift_planner.data.generator`"
            )


def test_checker_does_not_import_solver() -> None:
    checker_dir = REPO_ROOT / "src" / "shift_planner" / "checker"
    py_files = list(checker_dir.rglob("*.py"))
    assert py_files, "expected source files under src/shift_planner/checker/"

    for path in py_files:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("shift_planner.solver"), (
                        f"{path} imports {alias.name!r}"
                    )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert not module.startswith("shift_planner.solver"), (
                    f"{path} imports from {module!r}"
                )


def test_solver_does_not_import_checker() -> None:
    solver_dir = REPO_ROOT / "src" / "shift_planner" / "solver"
    py_files = list(solver_dir.rglob("*.py"))
    assert py_files, "expected source files under src/shift_planner/solver/"

    for path in py_files:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("shift_planner.checker"), (
                        f"{path} imports {alias.name!r}"
                    )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert not module.startswith("shift_planner.checker"), (
                    f"{path} imports from {module!r}"
                )
