"""SQLite manager-rule store: stored rules survive app restarts (FR-10, S-5, D-35).

Standard library sqlite3 only, same connection pattern as store/inputs.py: one
connection per call, PRAGMA foreign_keys = ON, contextlib.closing, `with conn:`
for writes. ManagerRuleStore may share a database file with RotaStore,
EventStore and AbsenceStore; it creates only its own table. Must not import
anything from shift_planner.solver or shift_planner.checker (AGENTS.md rule 2):
the store only validates a rule against the config and the employees, it never
decides rule compliance of a rota.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.rules import ManagerRule, ManagerRuleKind, StoredManagerRule
from shift_planner.domain.staff import Employee

_SCHEMA = """
CREATE TABLE IF NOT EXISTS manager_rules (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    venue_ids TEXT NOT NULL,
    weekdays TEXT NOT NULL,
    text TEXT NOT NULL,
    created_on TEXT NOT NULL
);
"""


class ManagerRuleError(Exception):
    """A rule refers to an unknown employee or venue, or an unknown number was given."""


class ManagerRuleStore:
    """SQLite-backed store for manager rules (FR-10, D-35)."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def validate_rule(
        self, rule: ManagerRule, *, config: PlanningConfig, employees: list[Employee]
    ) -> None:
        """Raise ManagerRuleError if the rule names an unknown employee or a venue that is
        unknown or not allowed for the employee; add_rule runs the same check."""
        employees_by_id = {employee.id: employee for employee in employees}
        employee = employees_by_id.get(rule.employee_id)
        if employee is None:
            raise ManagerRuleError(f"unknown employee id {rule.employee_id!r}")

        if rule.kind == ManagerRuleKind.only_venues:
            venue_ids = {venue.id for venue in config.venues}
            for venue_id in rule.venue_ids:
                if venue_id not in venue_ids:
                    raise ManagerRuleError(f"unknown venue id {venue_id!r}")
                if venue_id not in employee.allowed_venues:
                    raise ManagerRuleError(
                        f"employee {employee.id!r} is not allowed at venue {venue_id!r}"
                    )

    def add_rule(
        self, rule: ManagerRule, *, config: PlanningConfig, employees: list[Employee]
    ) -> int:
        self.validate_rule(rule, config=config, employees=employees)

        with closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    "INSERT INTO manager_rules "
                    "(kind, employee_id, venue_ids, weekdays, text, created_on) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        rule.kind.value,
                        rule.employee_id,
                        json.dumps(rule.venue_ids),
                        json.dumps([weekday.value for weekday in rule.weekdays]),
                        rule.text,
                        rule.created_on.isoformat(),
                    ),
                )
            number = cursor.lastrowid
        assert number is not None
        return number

    def delete_rule(self, number: int) -> None:
        with closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute("DELETE FROM manager_rules WHERE number = ?", (number,))
            if cursor.rowcount == 0:
                raise ManagerRuleError(f"unknown manager rule number {number}")

    def list_entries(self) -> list[StoredManagerRule]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT number, kind, employee_id, venue_ids, weekdays, text, created_on "
                "FROM manager_rules ORDER BY number"
            ).fetchall()
        return [
            StoredManagerRule(
                number=row[0],
                rule=ManagerRule(
                    kind=ManagerRuleKind(row[1]),
                    employee_id=row[2],
                    venue_ids=json.loads(row[3]),
                    weekdays=json.loads(row[4]),
                    text=row[5],
                    created_on=date.fromisoformat(row[6]),
                ),
            )
            for row in rows
        ]

    def list_rules(self) -> list[ManagerRule]:
        return [entry.rule for entry in self.list_entries()]


__all__ = [
    "ManagerRuleError",
    "ManagerRuleStore",
]
