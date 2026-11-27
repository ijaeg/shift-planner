from __future__ import annotations

import logging

import pytest

from shift_planner.observability import LOG_LEVEL_ENV, configure_logging


@pytest.fixture(autouse=True)
def _restore_shift_planner_log_level() -> None:
    logger = logging.getLogger("shift_planner")
    original_level = logger.level
    yield
    logger.setLevel(original_level)


def test_configure_logging_default_is_info() -> None:
    configure_logging({})

    assert logging.getLogger("shift_planner").level == logging.INFO


def test_configure_logging_reads_env_case_insensitively() -> None:
    configure_logging({LOG_LEVEL_ENV: "debug"})

    assert logging.getLogger("shift_planner").level == logging.DEBUG


def test_configure_logging_unknown_level_warns(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="shift_planner"):
        configure_logging({LOG_LEVEL_ENV: "LOUD"})

    assert logging.getLogger("shift_planner").level == logging.INFO
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "LOUD" in warnings[0].getMessage()
