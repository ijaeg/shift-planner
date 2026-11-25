"""Print a summary of a planning config file, or its error.

Usage: uv run python -m shift_planner.config <path>
"""

from __future__ import annotations

import sys
from pathlib import Path

from shift_planner.config.loader import ConfigError, load_config


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m shift_planner.config <path>", file=sys.stderr)
        return 1

    try:
        config = load_config(Path(argv[0]))
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1

    print("Venues:")
    for venue in config.venues:
        print(f"  {venue.id} ({venue.type}): {len(venue.shift_templates)} shift template(s)")

    print("Planning scopes:")
    for scope in config.planning_scopes:
        areas = ", ".join(a.value for a in scope.areas)
        print(f"  {scope.id}: {areas}")

    print("Labour law:")
    law = config.labour_law
    print(f"  daily_max_min={law.daily_max_min}, rest_min={law.rest_min}")
    print(
        f"  split_break_max_min={law.split_break_max_min}, "
        f"split_span_max_min={law.split_span_max_min}"
    )
    print(f"  mini_job_monthly_cap_eur={law.mini_job_monthly_cap_eur}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
