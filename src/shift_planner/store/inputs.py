"""SQLite input store: events and absences entered via chat (FR-11, FR-13, D-23).

Standard library sqlite3 only, same connection pattern as store/rotas.py: one
connection per call, PRAGMA foreign_keys = ON, contextlib.closing, `with conn:`
for writes. EventStore and AbsenceStore may share a database file with
RotaStore; each creates only its own tables. Must not import anything from
shift_planner.solver or shift_planner.checker (AGENTS.md rule 2) - the only
event validation is the demand builder call in EventStore.add_event.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.planning import Event
from shift_planner.domain.staff import Absence, Employee

_EVENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    venue_id TEXT NOT NULL,
    on_date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    guests INTEGER NOT NULL,
    kind TEXT NOT NULL
);
"""

_ABSENCES_SCHEMA = """
CREATE TABLE IF NOT EXISTS absences (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    kind TEXT NOT NULL
);
"""


class InputStoreError(Exception):
    """An unknown id/number was given, or an id is already stored."""


class StoredAbsence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int
    absence: Absence


class EventStore:
    """SQLite-backed store for chat-entered events (D-23)."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(_EVENTS_SCHEMA)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def add_event(self, event: Event, *, config: PlanningConfig) -> None:
        with closing(self._connect()) as conn:
            existing = conn.execute(
                "SELECT 1 FROM events WHERE event_id = ?", (event.id,)
            ).fetchone()
        if existing is not None:
            raise InputStoreError(f"event id {event.id!r} is already stored")

        monday = event.on_date - timedelta(days=event.on_date.weekday())
        week_events = [*self.list_events(monday, monday + timedelta(days=6)), event]
        build_shift_instances(config, config.planning_scopes[0].id, monday, week_events)

        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO events "
                "(event_id, venue_id, on_date, start_time, end_time, guests, kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    event.id,
                    event.venue_id,
                    event.on_date.isoformat(),
                    event.start.strftime("%H:%M"),
                    event.end.strftime("%H:%M"),
                    event.guests,
                    event.kind,
                ),
            )

    def next_event_id(self, venue_id: str, on_date: date) -> str:
        prefix = f"{venue_id}-{on_date.isoformat()}-"
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT event_id FROM events WHERE event_id LIKE ?", (f"{prefix}%",)
            ).fetchall()
        used = {int(row[0][len(prefix) :]) for row in rows if row[0][len(prefix) :].isdigit()}
        n = 1
        while n in used:
            n += 1
        return f"{prefix}{n}"

    def delete_event(self, event_id: str) -> None:
        with closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute("DELETE FROM events WHERE event_id = ?", (event_id,))
            if cursor.rowcount == 0:
                raise InputStoreError(f"unknown event id {event_id!r}")

    def list_events(self, start: date, end: date) -> list[Event]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT event_id, venue_id, on_date, start_time, end_time, guests, kind "
                "FROM events WHERE on_date >= ? AND on_date <= ? ORDER BY seq",
                (start.isoformat(), end.isoformat()),
            ).fetchall()
        return [
            Event(
                id=row[0],
                venue_id=row[1],
                on_date=date.fromisoformat(row[2]),
                start=row[3],
                end=row[4],
                guests=row[5],
                kind=row[6],
            )
            for row in rows
        ]


class AbsenceStore:
    """SQLite-backed store for chat-entered absences (D-23); satisfies AbsenceSource."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(_ABSENCES_SCHEMA)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def add_absence(self, absence: Absence, *, employees: list[Employee]) -> int:
        if absence.employee_id not in {employee.id for employee in employees}:
            raise InputStoreError(f"unknown employee id {absence.employee_id!r}")

        with closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    "INSERT INTO absences (employee_id, start_date, end_date, kind) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        absence.employee_id,
                        absence.start_date.isoformat(),
                        absence.end_date.isoformat(),
                        absence.kind,
                    ),
                )
            number = cursor.lastrowid
        assert number is not None
        return number

    def delete_absence(self, number: int) -> None:
        with closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute("DELETE FROM absences WHERE number = ?", (number,))
            if cursor.rowcount == 0:
                raise InputStoreError(f"unknown absence number {number}")

    def list_absences(self, start: date, end: date) -> list[Absence]:
        return [entry.absence for entry in self.list_entries(start, end)]

    def list_entries(self, start: date, end: date) -> list[StoredAbsence]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT number, employee_id, start_date, end_date, kind FROM absences "
                "WHERE start_date <= ? AND end_date >= ? ORDER BY number",
                (end.isoformat(), start.isoformat()),
            ).fetchall()
        return [
            StoredAbsence(
                number=row[0],
                absence=Absence(
                    employee_id=row[1],
                    start_date=date.fromisoformat(row[2]),
                    end_date=date.fromisoformat(row[3]),
                    kind=row[4],
                ),
            )
            for row in rows
        ]


__all__ = [
    "AbsenceStore",
    "EventStore",
    "InputStoreError",
    "StoredAbsence",
]
