"""Load and validate a planning configuration from a YAML file (FR-14)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from shift_planner.config.schema import PlanningConfig


class ConfigError(Exception):
    """Raised when a config file is missing, invalid YAML, or fails validation."""


def load_config(path: Path) -> PlanningConfig:
    try:
        raw_text = path.read_text()
    except OSError as exc:
        raise ConfigError(f"could not read config file {path}: {exc}") from exc

    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in config file {path}: {exc}") from exc

    try:
        return PlanningConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"invalid config in file {path}: {exc}") from exc
