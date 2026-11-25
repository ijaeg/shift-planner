"""Venue, labour-law and generator configuration, validated at startup (FR-14, FR-20)."""

from shift_planner.config.loader import ConfigError, load_config
from shift_planner.config.schema import PlanningConfig

__all__ = [
    "ConfigError",
    "PlanningConfig",
    "load_config",
]
