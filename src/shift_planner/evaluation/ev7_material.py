"""Blind rota comparison for EV-7 (spec §10, D-47).

Plans the EV-2 week (test split, `three_venues`, scope `service`) with both
the CP-SAT solver and the greedy baseline (FR-9), then writes two neutral
PDFs ("Plan A", "Plan B") and a key file with the assignment, so the
domain expert can compare the two rotas without knowing which planner made
which. No status wording, planner name or solve status appears in a PDF.

Run with::

    uv run python -m shift_planner.evaluation.ev7_material --plan-a solver
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from fpdf import FPDF
from fpdf.fonts import FontFace
from pydantic import BaseModel, ConfigDict

from shift_planner.baseline import plan_greedy
from shift_planner.checker import check_rota
from shift_planner.checker.working_time import working_minutes
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.domain.demand import build_shift_instances
from shift_planner.domain.planning import Event, Rota, ShiftInstance
from shift_planner.domain.staff import Absence, ContractType, Employee
from shift_planner.evaluation.rule_compliance import Ev1Error, _week_events, load_ev1_cases
from shift_planner.observability import configure_logging
from shift_planner.solver import solve_week, weekly_target_minutes
from shift_planner.solver.solve import SolveStatus
from shift_planner.ui.grid import GridRow, GridRowKind, build_venue_grid
from shift_planner.ui.pdf import to_latin1

_CONFIG_NAME = "three_venues"
_SCOPE_ID = "service"
_NUM_WORKERS = 8
_RANDOM_SEED = 0
_EV1_CASES_PATH = Path("evals/cases/ev1.yaml")

_DAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_GRID_COL_WIDTHS = (40, 33.85, 33.85, 33.85, 33.85, 33.85, 33.85, 33.85)
_HOURS_COL_WIDTHS = (70, 45, 40, 50, 50)
_EXTERNAL_FILL = (255, 243, 205)
_AREA_FILL = (240, 240, 240)
_CONTRACT_ORDER = {
    ContractType.full_time: 0,
    ContractType.part_time: 1,
    ContractType.mini_job: 2,
}


class Ev7Error(Exception):
    """Raised when a rota for the EV-7 material cannot be planned or has a violation."""


class Ev7Key(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_a: Literal["solver", "greedy"]
    plan_b: Literal["solver", "greedy"]
    config: str
    scope_id: str
    iso_year: int
    iso_week: int
    split: str
    solver_status: SolveStatus
    time_limit_s: float
    num_workers: int
    random_seed: int
    external_slots_a: int
    external_slots_b: int


class HourRow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee_id: str
    pseudonym: str
    contract_type: ContractType
    planned_min: int
    target_min: int | None


class Ev7Material(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    pdf_a: bytes
    pdf_b: bytes
    key: Ev7Key
    hours_a: list[HourRow]
    hours_b: list[HourRow]


@dataclass(frozen=True)
class _Ev7Build:
    material: Ev7Material
    solver_rota: Rota
    baseline_rota: Rota
    config: PlanningConfig
    employees: list[Employee]
    absences: list[Absence]
    events: list[Event]


def _external_slots(rota: Rota) -> int:
    return sum(1 for assignment in rota.assignments if assignment.employee_id is None)


def _hour_rows(
    rota: Rota,
    *,
    config: PlanningConfig,
    employees: list[Employee],
    absences: list[Absence],
    events: list[Event],
) -> list[HourRow]:
    scope = next(s for s in config.planning_scopes if s.id == rota.scope_id)
    shifts_by_id = {
        shift.id: shift
        for shift in build_shift_instances(config, rota.scope_id, rota.week_start, events)
    }

    worked: dict[str, int] = defaultdict(int)
    for assignment in rota.assignments:
        if assignment.employee_id is None:
            continue
        shift = shifts_by_id.get(assignment.shift_id)
        if shift is None:
            continue
        worked[assignment.employee_id] += working_minutes(shift, config.labour_law)

    scoped = [
        employee
        for employee in employees
        if employee.area in scope.areas
        and employee.contract_type
        in (ContractType.full_time, ContractType.part_time, ContractType.mini_job)
    ]
    scoped.sort(key=lambda e: (_CONTRACT_ORDER[e.contract_type], e.pseudonym))

    return [
        HourRow(
            employee_id=employee.id,
            pseudonym=employee.pseudonym,
            contract_type=employee.contract_type,
            planned_min=worked.get(employee.id, 0),
            target_min=weekly_target_minutes(employee, absences, rota.week_start),
        )
        for employee in scoped
    ]


def _contract_label(contract_type: ContractType) -> str:
    return contract_type.value.replace("_", " ").capitalize()


def _cell_text(lines: list[str]) -> str:
    return "\n".join(to_latin1(line.replace(" · ", "\n")) for line in lines)


def _plan_title(label: str, venue_name: str, scope_name: str, week_start: date) -> str:
    iso_week = week_start.isocalendar().week
    week_end = week_start + timedelta(days=6)
    return to_latin1(
        f"Plan {label} · {venue_name} · {scope_name} · Week {iso_week} "
        f"({week_start:%d.%m.}–{week_end:%d.%m.%Y})"
    )


def _add_grid_page(pdf: FPDF, title: str, rows: list[GridRow], week_start: date) -> None:
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    pdf.set_font("Helvetica", "", 9)
    with pdf.table(
        col_widths=_GRID_COL_WIDTHS,
        line_height=9 * 0.45,
        text_align="LEFT",
        padding=0.8,
        headings_style=FontFace(emphasis="BOLD", fill_color=(220, 220, 220)),
    ) as table:
        header_row = table.row()
        header_row.cell(to_latin1("Employee"))
        for day_index in range(7):
            day = week_start + timedelta(days=day_index)
            header_row.cell(to_latin1(f"{_DAY_ABBR[day_index]} {day:%d.%m.}"))

        for row in rows:
            table_row = table.row()
            if row.kind == GridRowKind.area:
                table_row.cell(
                    to_latin1(row.label),
                    colspan=8,
                    style=FontFace(emphasis="BOLD", fill_color=_AREA_FILL),
                )
            elif row.kind == GridRowKind.external:
                table_row.cell(to_latin1(row.label), style=FontFace(fill_color=_EXTERNAL_FILL))
                for cell_lines in row.cells:
                    table_row.cell(
                        _cell_text(cell_lines), style=FontFace(fill_color=_EXTERNAL_FILL)
                    )
            else:
                table_row.cell(to_latin1(row.label))
                for cell_lines in row.cells:
                    table_row.cell(_cell_text(cell_lines))


def _add_hours_page(pdf: FPDF, label: str, rows: list[HourRow], external_slots: int) -> None:
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, to_latin1(f"Plan {label} · Hours per person"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    pdf.set_font("Helvetica", "", 9)
    minus_total_min = 0
    plus_total_min = 0
    with pdf.table(
        col_widths=_HOURS_COL_WIDTHS,
        line_height=9 * 0.45,
        text_align="LEFT",
        padding=0.8,
        headings_style=FontFace(emphasis="BOLD", fill_color=(220, 220, 220)),
    ) as table:
        header_row = table.row()
        for heading in ("Employee", "Contract", "Planned h", "Weekly target h", "Difference h"):
            header_row.cell(to_latin1(heading))

        for row in rows:
            table_row = table.row()
            table_row.cell(to_latin1(row.pseudonym))
            table_row.cell(to_latin1(_contract_label(row.contract_type)))
            table_row.cell(to_latin1(f"{row.planned_min / 60:.1f}"))
            if row.target_min is None:
                table_row.cell(to_latin1("-"))
                table_row.cell(to_latin1("-"))
                continue
            table_row.cell(to_latin1(f"{row.target_min / 60:.1f}"))
            diff_min = row.planned_min - row.target_min
            table_row.cell(to_latin1(f"{diff_min / 60:+.1f}"))
            if row.contract_type in (ContractType.full_time, ContractType.part_time):
                minus_total_min += max(0, -diff_min)
                plus_total_min += max(0, diff_min)

    pdf.ln(2)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(
        0,
        6,
        to_latin1(
            f"Permanent staff: minus hours {minus_total_min / 60:.1f} h · "
            f"plus hours {plus_total_min / 60:.1f} h · external slots: {external_slots}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )


def _build_plan_pdf(
    label: str,
    rota: Rota,
    shifts: list[ShiftInstance],
    employees: list[Employee],
    config: PlanningConfig,
    hour_rows: list[HourRow],
    external_slots: int,
) -> bytes:
    scope = next(s for s in config.planning_scopes if s.id == rota.scope_id)

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_margins(10, 10, 10)
    pdf.set_auto_page_break(True, margin=10)

    for venue in config.venues:
        rows = build_venue_grid(rota, shifts, employees, config, venue.id)
        if not rows:
            continue
        title = _plan_title(label, venue.name, scope.name, rota.week_start)
        _add_grid_page(pdf, title, rows, rota.week_start)

    _add_hours_page(pdf, label, hour_rows, external_slots)
    return bytes(pdf.output())


def _build_ev7_material(
    repo_root: Path,
    plan_a: Literal["solver", "greedy"],
    *,
    time_limit_s: float = 30.0,
) -> _Ev7Build:
    cases = load_ev1_cases(repo_root / _EV1_CASES_PATH)
    week_start = date.fromisocalendar(cases.first_week.iso_year, cases.first_week.iso_week, 1)
    week_end = week_start + timedelta(days=6)

    config = load_config(repo_root / "config" / f"{_CONFIG_NAME}.yaml")
    data_dir = repo_root / "data" / "generated" / _CONFIG_NAME / cases.split
    employees = FileEmployeeSource(data_dir / "employees.json").list_employees()
    absences = FileAbsenceSource(data_dir / "absences.json").list_absences(week_start, week_end)
    templates = cases.events.get(_CONFIG_NAME, [])
    events = _week_events(templates, week_start)

    solve_result = solve_week(
        config,
        _SCOPE_ID,
        week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=None,
        time_limit_s=time_limit_s,
        num_workers=_NUM_WORKERS,
        random_seed=_RANDOM_SEED,
    )
    if solve_result.rota is None:
        raise Ev7Error(
            f"solver produced no rota for the EV-7 material: status={solve_result.status}"
        )
    solver_rota = solve_result.rota

    baseline_rota = plan_greedy(
        config,
        _SCOPE_ID,
        week_start,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=None,
    )

    solver_violations = check_rota(
        solver_rota,
        config=config,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=None,
    )
    if solver_violations:
        raise Ev7Error(
            f"solver rota has {len(solver_violations)} violation(s), cannot build EV-7 material"
        )

    baseline_violations = check_rota(
        baseline_rota,
        config=config,
        employees=employees,
        absences=absences,
        events=events,
        previous_work_end=None,
    )
    if baseline_violations:
        raise Ev7Error(
            f"greedy rota has {len(baseline_violations)} violation(s), cannot build EV-7 material"
        )

    rota_by_label: dict[Literal["solver", "greedy"], Rota] = {
        "solver": solver_rota,
        "greedy": baseline_rota,
    }
    plan_b: Literal["solver", "greedy"] = "greedy" if plan_a == "solver" else "solver"
    rota_a = rota_by_label[plan_a]
    rota_b = rota_by_label[plan_b]

    shifts = build_shift_instances(config, _SCOPE_ID, week_start, events)
    hours_a = _hour_rows(
        rota_a, config=config, employees=employees, absences=absences, events=events
    )
    hours_b = _hour_rows(
        rota_b, config=config, employees=employees, absences=absences, events=events
    )
    external_a = _external_slots(rota_a)
    external_b = _external_slots(rota_b)

    pdf_a = _build_plan_pdf("A", rota_a, shifts, employees, config, hours_a, external_a)
    pdf_b = _build_plan_pdf("B", rota_b, shifts, employees, config, hours_b, external_b)

    key = Ev7Key(
        plan_a=plan_a,
        plan_b=plan_b,
        config=_CONFIG_NAME,
        scope_id=_SCOPE_ID,
        iso_year=cases.first_week.iso_year,
        iso_week=cases.first_week.iso_week,
        split=cases.split,
        solver_status=solve_result.status,
        time_limit_s=time_limit_s,
        num_workers=_NUM_WORKERS,
        random_seed=_RANDOM_SEED,
        external_slots_a=external_a,
        external_slots_b=external_b,
    )

    material = Ev7Material(
        pdf_a=pdf_a,
        pdf_b=pdf_b,
        key=key,
        hours_a=hours_a,
        hours_b=hours_b,
    )

    return _Ev7Build(
        material=material,
        solver_rota=solver_rota,
        baseline_rota=baseline_rota,
        config=config,
        employees=employees,
        absences=absences,
        events=events,
    )


def build_ev7_material(
    repo_root: Path,
    plan_a: Literal["solver", "greedy"],
    *,
    time_limit_s: float = 30.0,
) -> Ev7Material:
    return _build_ev7_material(repo_root, plan_a, time_limit_s=time_limit_s).material


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(
        description="EV-7 blind rota comparison material (spec §10, D-47)"
    )
    parser.add_argument("--plan-a", choices=("solver", "greedy"), required=True)
    parser.add_argument("--out-dir", type=Path, default=Path("evals/ev7"))
    args = parser.parse_args(argv)

    repo_root = Path.cwd()

    try:
        material = build_ev7_material(repo_root, args.plan_a)
    except (Ev1Error, Ev7Error) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "plan_a.pdf").write_bytes(material.pdf_a)
    (args.out_dir / "plan_b.pdf").write_bytes(material.pdf_b)
    key_json = material.key.model_dump_json(indent=2) + "\n"
    (args.out_dir / "ev7_key.json").write_text(key_json)
    print(key_json)
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "Ev7Error",
    "Ev7Key",
    "Ev7Material",
    "HourRow",
    "build_ev7_material",
    "main",
]
