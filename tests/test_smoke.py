"""Smoke test: every subpackage of shift_planner must import cleanly."""

from __future__ import annotations

import importlib

SUBPACKAGES = [
    "shift_planner",
    "shift_planner.domain",
    "shift_planner.config",
    "shift_planner.data",
    "shift_planner.data.sources",
    "shift_planner.data.adapters",
    "shift_planner.solver",
    "shift_planner.checker",
    "shift_planner.agent",
    "shift_planner.memory",
    "shift_planner.ui",
]


def test_all_subpackages_import() -> None:
    for name in SUBPACKAGES:
        importlib.import_module(name)
