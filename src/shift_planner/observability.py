"""Logging setup for the app's own loggers (NFR-2, D-31)."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

LOG_LEVEL_ENV = "SHIFT_PLANNER_LOG_LEVEL"
DEFAULT_LOG_LEVEL = "INFO"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def configure_logging(environ: Mapping[str, str] | None = None) -> None:
    env = environ if environ is not None else os.environ
    raw_value = env.get(LOG_LEVEL_ENV, "").strip()
    level_name = raw_value.upper() if raw_value else DEFAULT_LOG_LEVEL

    level_map = logging.getLevelNamesMapping()
    unknown = level_name not in level_map
    level = level_map["INFO"] if unknown else level_map[level_name]

    logging.basicConfig(format=LOG_FORMAT)
    logging.getLogger("shift_planner").setLevel(level)

    if unknown:
        logging.getLogger("shift_planner").warning(
            "unknown SHIFT_PLANNER_LOG_LEVEL %r, using INFO", raw_value
        )


__all__ = ["LOG_LEVEL_ENV", "DEFAULT_LOG_LEVEL", "LOG_FORMAT", "configure_logging"]
