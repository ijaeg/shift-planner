"""SQLite rota store: only confirmed, checker-passed rotas are persisted (NFR-10, FR-3,
FR-21, D-22).

Standard library sqlite3 only. Must not import anything from shift_planner.solver
(AGENTS.md rule 2): publishing re-checks a rota with the independent checker, it does
not solve anything.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from shift_planner.checker import Violation, check_rota
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError, build_shift_instances
from shift_planner.domain.planning import Assignment, Event, Rota, RotaStatus, ShiftInstance
from shift_planner.domain.rules import ManagerRule
from shift_planner.domain.staff import Absence, Employee

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rota_versions (
    scope_id TEXT NOT NULL,
    week_start TEXT NOT NULL,
    version INTEGER NOT NULL,
    published_at TEXT NOT NULL,
    PRIMARY KEY (scope_id, week_start, version)
);

CREATE TABLE IF NOT EXISTS rota_assignments (
    scope_id TEXT NOT NULL,
    week_start TEXT NOT NULL,
    version INTEGER NOT NULL,
    position INTEGER NOT NULL,
    shift_id TEXT NOT NULL,
    employee_id TEXT,
    PRIMARY KEY (scope_id, week_start, version, position),
    FOREIGN KEY (scope_id, week_start, version)
        REFERENCES rota_versions (scope_id, week_start, version)
);

CREATE TABLE IF NOT EXISTS rota_shifts (
    scope_id TEXT NOT NULL,
    week_start TEXT NOT NULL,
    version INTEGER NOT NULL,
    position INTEGER NOT NULL,
    shift_id TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (scope_id, week_start, version, position),
    FOREIGN KEY (scope_id, week_start, version)
        REFERENCES rota_versions (scope_id, week_start, version)
);
"""


class RotaStoreError(Exception):
    """Base class for rota store errors."""


class RotaVersionError(RotaStoreError):
    """A wrong or already used version number was given."""


class RotaRejectedError(RotaStoreError):
    """The checker found violations; the rota was not stored."""

    def __init__(self, violations: list[Violation]) -> None:
        rule_ids = ", ".join(violation.rule_id for violation in violations)
        super().__init__(f"rota rejected by checker: {rule_ids}")
        self.violations = violations


class WeekBoundaryError(RotaStoreError):
    """Publishing would push a later end of work into an already published next week."""

    def __init__(self, employee_ids: list[str], next_week_start: date) -> None:
        super().__init__(
            f"employees {employee_ids} would end work later than in the published rota "
            f"of week {next_week_start}, or did not work in it"
        )
        self.employee_ids = employee_ids
        self.next_week_start = next_week_start


def _require_monday(week_start: date) -> None:
    if week_start.weekday() != 0:
        raise PlanningDataError(f"week_start {week_start} must be a Monday")


def _latest_ends(rota: Rota, shifts_by_id: dict[str, ShiftInstance]) -> dict[str, datetime]:
    """Per employee the latest ends_at of their assigned shifts (external slots ignored)."""
    result: dict[str, datetime] = {}
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        shift = shifts_by_id.get(assignment.shift_id)
        if shift is None:
            continue
        current = result.get(assignment.employee_id)
        if current is None or shift.ends_at > current:
            result[assignment.employee_id] = shift.ends_at
    return result


class RotaStore:
    """SQLite-backed store for published rotas (D-22). Every call opens and closes its
    own connection; writes happen in a single transaction."""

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

    def next_version(self, scope_id: str, week_start: date) -> int:
        _require_monday(week_start)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT MAX(version) FROM rota_versions WHERE scope_id = ? AND week_start = ?",
                (scope_id, week_start.isoformat()),
            ).fetchone()
        highest = row[0] if row is not None else None
        return 1 if highest is None else int(highest) + 1

    def versions(self, scope_id: str, week_start: date) -> list[int]:
        _require_monday(week_start)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT version FROM rota_versions WHERE scope_id = ? AND week_start = ? "
                "ORDER BY version",
                (scope_id, week_start.isoformat()),
            ).fetchall()
        return [row[0] for row in rows]

    def latest(self, scope_id: str, week_start: date) -> Rota | None:
        _require_monday(week_start)
        with closing(self._connect()) as conn:
            version_row = conn.execute(
                "SELECT version FROM rota_versions WHERE scope_id = ? AND week_start = ? "
                "ORDER BY version DESC LIMIT 1",
                (scope_id, week_start.isoformat()),
            ).fetchone()
            if version_row is None:
                return None
            version = version_row[0]
            rows = conn.execute(
                "SELECT shift_id, employee_id FROM rota_assignments WHERE scope_id = ? "
                "AND week_start = ? AND version = ? ORDER BY position",
                (scope_id, week_start.isoformat(), version),
            ).fetchall()
        assignments = [Assignment(shift_id=row[0], employee_id=row[1]) for row in rows]
        return Rota(
            scope_id=scope_id,
            week_start=week_start,
            assignments=assignments,
            status=RotaStatus.published,
            version=version,
        )

    def shifts(
        self, scope_id: str, week_start: date, version: int | None = None
    ) -> list[ShiftInstance]:
        _require_monday(week_start)
        with closing(self._connect()) as conn:
            resolved_version = version
            if resolved_version is None:
                version_row = conn.execute(
                    "SELECT version FROM rota_versions WHERE scope_id = ? AND week_start = ? "
                    "ORDER BY version DESC LIMIT 1",
                    (scope_id, week_start.isoformat()),
                ).fetchone()
                if version_row is None:
                    return []
                resolved_version = version_row[0]
            rows = conn.execute(
                "SELECT data FROM rota_shifts WHERE scope_id = ? AND week_start = ? "
                "AND version = ? ORDER BY position",
                (scope_id, week_start.isoformat(), resolved_version),
            ).fetchall()
        return [ShiftInstance.model_validate_json(row[0]) for row in rows]

    def previous_work_end(self, scope_id: str, week_start: date) -> dict[str, datetime]:
        _require_monday(week_start)
        previous_week_start = week_start - timedelta(days=7)
        rota = self.latest(scope_id, previous_week_start)
        if rota is None:
            return {}
        shifts_by_id = {shift.id: shift for shift in self.shifts(scope_id, previous_week_start)}
        return _latest_ends(rota, shifts_by_id)

    def publish(
        self,
        rota: Rota,
        *,
        config: PlanningConfig,
        employees: list[Employee],
        absences: list[Absence],
        events: list[Event],
        manager_rules: list[ManagerRule] | None = None,
    ) -> Rota:
        if rota.status != RotaStatus.proposed:
            raise RotaStoreError(f"publish requires a proposed rota, got status {rota.status!r}")

        expected_version = self.next_version(rota.scope_id, rota.week_start)
        if rota.version != expected_version:
            raise RotaVersionError(
                f"rota version {rota.version} for scope {rota.scope_id!r} week "
                f"{rota.week_start} must be {expected_version}"
            )

        previous_work_end = self.previous_work_end(rota.scope_id, rota.week_start) or None
        violations = check_rota(
            rota,
            config=config,
            employees=employees,
            absences=absences,
            events=events,
            previous_work_end=previous_work_end,
            manager_rules=manager_rules,
        )
        if violations:
            raise RotaRejectedError(violations)

        current_shifts = build_shift_instances(config, rota.scope_id, rota.week_start, events)

        following_week_start = rota.week_start + timedelta(days=7)
        following = self.latest(rota.scope_id, following_week_start)
        if following is not None:
            old_rota = self.latest(rota.scope_id, rota.week_start)
            old_end: dict[str, datetime] = {}
            if old_rota is not None:
                old_shifts_by_id = {
                    shift.id: shift for shift in self.shifts(rota.scope_id, rota.week_start)
                }
                old_end = _latest_ends(old_rota, old_shifts_by_id)

            new_shifts_by_id = {shift.id: shift for shift in current_shifts}
            new_end = _latest_ends(rota, new_shifts_by_id)

            following_internal_ids = {
                assignment.employee_id
                for assignment in following.assignments
                if assignment.employee_id is not None
            }
            employee_order = {employee.id: index for index, employee in enumerate(employees)}
            unknown_rank = len(employees)

            offender_ids = sorted(
                (
                    employee_id
                    for employee_id in new_end
                    if employee_id in following_internal_ids
                    and (employee_id not in old_end or new_end[employee_id] > old_end[employee_id])
                ),
                key=lambda employee_id: employee_order.get(employee_id, unknown_rank),
            )
            if offender_ids:
                raise WeekBoundaryError(offender_ids, following_week_start)

        published_at = datetime.now(UTC).isoformat()
        with closing(self._connect()) as conn:
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO rota_versions "
                        "(scope_id, week_start, version, published_at) VALUES (?, ?, ?, ?)",
                        (rota.scope_id, rota.week_start.isoformat(), rota.version, published_at),
                    )
                    conn.executemany(
                        "INSERT INTO rota_assignments "
                        "(scope_id, week_start, version, position, shift_id, employee_id) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        [
                            (
                                rota.scope_id,
                                rota.week_start.isoformat(),
                                rota.version,
                                position,
                                assignment.shift_id,
                                assignment.employee_id,
                            )
                            for position, assignment in enumerate(rota.assignments)
                        ],
                    )
                    conn.executemany(
                        "INSERT INTO rota_shifts "
                        "(scope_id, week_start, version, position, shift_id, data) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        [
                            (
                                rota.scope_id,
                                rota.week_start.isoformat(),
                                rota.version,
                                position,
                                shift.id,
                                shift.model_dump_json(),
                            )
                            for position, shift in enumerate(current_shifts)
                        ],
                    )
            except sqlite3.IntegrityError as exc:
                raise RotaVersionError(
                    f"rota version {rota.version} for scope {rota.scope_id!r} week "
                    f"{rota.week_start} is already stored"
                ) from exc

        return rota.model_copy(update={"status": RotaStatus.published})
