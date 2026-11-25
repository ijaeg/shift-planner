"""AGENTS.md rule 3: no venue names in code, prompts or tool schemas."""

from __future__ import annotations

from pathlib import Path

import yaml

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

    for path in src_files:
        text = path.read_text().lower()
        for name in names:
            assert name.lower() not in text, f"venue name {name!r} found in {path}"
