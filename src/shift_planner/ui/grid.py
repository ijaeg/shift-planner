"""Rota grid view model and warnings (FR-15, FR-17, UX-2, UX-3, UX-5, UX-6, D-24).

No streamlit import here: this module only turns a Rota/ShiftInstance list into plain
data the UI renders. app.py wires it to Streamlit.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from shift_planner.checker.working_time import working_minutes
from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.demand import PlanningDataError
from shift_planner.domain.models import Area
from shift_planner.domain.planning import Rota, RotaStatus, ShiftInstance
from shift_planner.domain.staff import ContractType, Employee
from shift_planner.solver.replan import ShiftChange
from shift_planner.solver.solve import SolveStatus

#: SG-4/HR-9 warning share: a mini-jobber is flagged once earnings reach this
#: share of their weekly cap share, since HR-9 makes exceeding it impossible (D-24).
MINI_JOB_WARNING_SHARE = 0.9

_AREA_ORDER = (Area.service, Area.kitchen, Area.dishwashing)
_DAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class GridRowKind(StrEnum):
    area = "area"
    person = "person"
    external = "external"


class GridRow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: GridRowKind
    label: str
    cells: list[list[str]]


class ExternalSlotWarning(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shift_id: str
    venue_id: str
    on_date: date
    time_range: str
    role: str
    count: int


class UnmetWishWarning(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    pseudonym: str
    on_date: date


class MiniJobWarning(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    pseudonym: str
    earnings_eur: float
    cap_eur: float


class RotaWarnings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    external: list[ExternalSlotWarning]
    unmet_wishes: list[UnmetWishWarning]
    mini_job: list[MiniJobWarning]


class ChangeRow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    day: str
    venue: str
    time_range: str
    role: str
    before: str
    after: str


class RotaSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    slots: int
    internal: int
    external: int


def _day_index(on_date: date, week_start: date) -> int:
    return (on_date - week_start).days


def _time_range(shift: ShiftInstance) -> str:
    start = shift.starts_at.time().strftime("%H:%M")
    end = shift.ends_at.time().strftime("%H:%M")
    return f"{start}–{end}"


def _line_text(shift: ShiftInstance, *, show_role: bool) -> str:
    if not show_role:
        return _time_range(shift)
    return f"{_time_range(shift)} · {shift.role.replace('_', ' ')}"


def _assignments_by_shift(rota: Rota) -> dict[str, list[str | None]]:
    result: dict[str, list[str | None]] = defaultdict(list)
    for assignment in rota.assignments:
        result[assignment.shift_id].append(assignment.employee_id)
    return result


def build_venue_grid(
    rota: Rota,
    shifts: list[ShiftInstance],
    employees: list[Employee],
    config: PlanningConfig,
    venue_id: str,
) -> list[GridRow]:
    week_start = rota.week_start
    venue_shifts = [shift for shift in shifts if shift.venue_id == venue_id]
    assignments_by_shift = _assignments_by_shift(rota)
    roles_by_area = {area_config.area: area_config.roles for area_config in config.areas}

    rows: list[GridRow] = []
    for area in _AREA_ORDER:
        area_shifts = sorted(
            (shift for shift in venue_shifts if shift.area == area), key=lambda s: s.starts_at
        )
        if not area_shifts:
            continue
        show_role = len(roles_by_area.get(area, [])) > 1

        person_rows: list[GridRow] = []
        for employee in employees:
            if employee.area != area:
                continue
            cells: list[list[str]] = [[] for _ in range(7)]
            assigned = False
            for shift in area_shifts:
                if employee.id not in assignments_by_shift.get(shift.id, []):
                    continue
                assigned = True
                cells[_day_index(shift.on_date, week_start)].append(
                    _line_text(shift, show_role=show_role)
                )
            if assigned:
                person_rows.append(
                    GridRow(kind=GridRowKind.person, label=employee.pseudonym, cells=cells)
                )

        external_cells: list[list[str]] = [[] for _ in range(7)]
        has_external = False
        for shift in area_shifts:
            count = sum(1 for emp_id in assignments_by_shift.get(shift.id, []) if emp_id is None)
            if count == 0:
                continue
            has_external = True
            external_cells[_day_index(shift.on_date, week_start)].append(
                f"{count}× {_line_text(shift, show_role=show_role)}"
            )

        if not person_rows and not has_external:
            continue

        rows.append(GridRow(kind=GridRowKind.area, label=area.value.capitalize(), cells=[]))
        rows.extend(person_rows)
        if has_external:
            rows.append(
                GridRow(kind=GridRowKind.external, label="External – book", cells=external_cells)
            )

    return rows


def build_warnings(
    rota: Rota,
    shifts: list[ShiftInstance],
    employees: list[Employee],
    config: PlanningConfig,
) -> RotaWarnings:
    shifts_by_id = {shift.id: shift for shift in shifts}
    assignments_by_shift = _assignments_by_shift(rota)

    assigned_shifts_by_employee: dict[str, list[ShiftInstance]] = defaultdict(list)
    assigned_dates_by_employee: dict[str, set[date]] = defaultdict(set)
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        shift = shifts_by_id[assignment.shift_id]
        assigned_shifts_by_employee[assignment.employee_id].append(shift)
        assigned_dates_by_employee[assignment.employee_id].add(shift.on_date)

    external: list[ExternalSlotWarning] = []
    for venue in config.venues:
        for shift in shifts:
            if shift.venue_id != venue.id:
                continue
            count = sum(1 for emp_id in assignments_by_shift.get(shift.id, []) if emp_id is None)
            if count == 0:
                continue
            external.append(
                ExternalSlotWarning(
                    shift_id=shift.id,
                    venue_id=shift.venue_id,
                    on_date=shift.on_date,
                    time_range=_time_range(shift),
                    role=shift.role.replace("_", " "),
                    count=count,
                )
            )

    unmet_wishes: list[UnmetWishWarning] = []
    for employee in employees:
        for wish in sorted(employee.wishes, key=lambda w: w.on_date):
            if wish.on_date in assigned_dates_by_employee.get(employee.id, set()):
                unmet_wishes.append(
                    UnmetWishWarning(
                        employee_id=employee.id,
                        pseudonym=employee.pseudonym,
                        on_date=wish.on_date,
                    )
                )

    mini_job: list[MiniJobWarning] = []
    for employee in employees:
        if employee.contract_type != ContractType.mini_job:
            continue
        assert employee.hourly_wage_eur is not None
        minutes = sum(
            working_minutes(shift, config.labour_law)
            for shift in assigned_shifts_by_employee.get(employee.id, [])
        )
        earnings_eur = round(minutes * employee.hourly_wage_eur / 60, 2)
        cap_eur = round(config.labour_law.mini_job_monthly_cap_eur * 12 / 52, 2)
        if earnings_eur >= MINI_JOB_WARNING_SHARE * cap_eur:
            mini_job.append(
                MiniJobWarning(
                    employee_id=employee.id,
                    pseudonym=employee.pseudonym,
                    earnings_eur=earnings_eur,
                    cap_eur=cap_eur,
                )
            )

    return RotaWarnings(external=external, unmet_wishes=unmet_wishes, mini_job=mini_job)


def plan_status_label(
    rota_status: RotaStatus,
    version: int,
    solve_status: SolveStatus | None = None,
    *,
    swap: bool = False,
) -> str:
    if swap and rota_status == RotaStatus.proposed and solve_status is None:
        return f"Swap · proposed v{version}"
    if solve_status == SolveStatus.optimal:
        return f"Optimal plan · proposed v{version}"
    if solve_status == SolveStatus.feasible:
        return f"Good plan (time limit reached) · proposed v{version}"
    if solve_status is None and rota_status == RotaStatus.published:
        return f"Published v{version}"
    raise ValueError(
        f"no plan status label for rota_status={rota_status!r}, solve_status={solve_status!r}"
    )


def _pseudonym(employee_id: str | None, employees_by_id: dict[str, Employee]) -> str:
    if employee_id is None:
        return "External – book"
    employee = employees_by_id.get(employee_id)
    return employee.pseudonym if employee is not None else employee_id


def _join_pseudonyms(employee_ids: list[str | None], employees_by_id: dict[str, Employee]) -> str:
    if not employee_ids:
        return "–"
    return ", ".join(_pseudonym(employee_id, employees_by_id) for employee_id in employee_ids)


def build_change_rows(
    changes: list[ShiftChange],
    shifts: list[ShiftInstance],
    previous_shifts: list[ShiftInstance],
    employees: list[Employee],
    config: PlanningConfig,
) -> list[ChangeRow]:
    shifts_by_id = {shift.id: shift for shift in shifts}
    previous_shifts_by_id = {shift.id: shift for shift in previous_shifts}
    venue_names_by_id = {venue.id: venue.name for venue in config.venues}
    employees_by_id = {employee.id: employee for employee in employees}

    rows: list[ChangeRow] = []
    for change in changes:
        shift = shifts_by_id.get(change.shift_id) or previous_shifts_by_id.get(change.shift_id)
        if shift is None:
            raise PlanningDataError(f"unknown shift id {change.shift_id!r}")

        rows.append(
            ChangeRow(
                day=f"{_DAY_ABBR[shift.on_date.weekday()]} {shift.on_date.strftime('%d.%m.')}",
                venue=venue_names_by_id[shift.venue_id],
                time_range=_time_range(shift),
                role=shift.role.replace("_", " "),
                before=_join_pseudonyms(change.removed, employees_by_id),
                after=_join_pseudonyms(change.added, employees_by_id),
            )
        )
    return rows


def summarize_rota(rota: Rota) -> RotaSummary:
    external = sum(1 for assignment in rota.assignments if assignment.employee_id is None)
    slots = len(rota.assignments)
    return RotaSummary(slots=slots, internal=slots - external, external=external)


__all__ = [
    "MINI_JOB_WARNING_SHARE",
    "ChangeRow",
    "ExternalSlotWarning",
    "GridRow",
    "GridRowKind",
    "MiniJobWarning",
    "RotaSummary",
    "RotaWarnings",
    "UnmetWishWarning",
    "build_change_rows",
    "build_venue_grid",
    "build_warnings",
    "plan_status_label",
    "summarize_rota",
]
