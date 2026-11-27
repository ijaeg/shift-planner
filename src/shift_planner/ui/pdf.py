"""PDF export of a published rota: A4 landscape, one page per venue with shifts
(FR-18, D-12, D-29); same grid rows as the app without the rows for external slots,
because the PDF is meant for staff and booking external staff is the manager's task;
Helvetica covers only Latin-1, so every text goes through to_latin1; a cell shows
time and role of each shift on separate lines, as in the app.
"""

from __future__ import annotations

from datetime import timedelta

from fpdf import FPDF
from fpdf.fonts import FontFace

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.planning import Rota, RotaStatus, ShiftInstance
from shift_planner.domain.staff import Employee
from shift_planner.ui.grid import GridRow, GridRowKind, build_venue_grid, plan_status_label

_DAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_COL_WIDTHS = (40, 33.85, 33.85, 33.85, 33.85, 33.85, 33.85, 33.85)


class RotaExportError(Exception):
    """The rota cannot be exported (not published, or no shift assigned to a person)."""


def to_latin1(text: str) -> str:
    return text.replace("–", "-").encode("latin-1", errors="replace").decode("latin-1")


def rota_pdf_filename(stem: str, rota: Rota) -> str:
    iso_year, iso_week, _ = rota.week_start.isocalendar()
    return f"rota_{stem}_{rota.scope_id}_{iso_year}-W{iso_week:02d}_v{rota.version}.pdf"


def rota_pdf_title(venue_name: str, scope_name: str, rota: Rota) -> str:
    iso_year, iso_week, _ = rota.week_start.isocalendar()
    week_end = rota.week_start + timedelta(days=6)
    status_label = plan_status_label(rota.status, rota.version)
    return to_latin1(
        f"{venue_name} · {scope_name} · Week {iso_week} "
        f"({rota.week_start:%d.%m.}–{week_end:%d.%m.%Y}) · {status_label}"
    )


def _staff_rows(rows: list[GridRow]) -> list[GridRow]:
    non_external = [row for row in rows if row.kind != GridRowKind.external]
    result: list[GridRow] = []
    for index, row in enumerate(non_external):
        if row.kind == GridRowKind.area:
            next_row = non_external[index + 1] if index + 1 < len(non_external) else None
            if next_row is None or next_row.kind != GridRowKind.person:
                continue
        result.append(row)
    return result


def _cell_text(lines: list[str]) -> str:
    return "\n".join(to_latin1(line.replace(" · ", "\n")) for line in lines)


def build_rota_pdf(
    rota: Rota,
    shifts: list[ShiftInstance],
    employees: list[Employee],
    config: PlanningConfig,
) -> bytes:
    if rota.status != RotaStatus.published:
        raise RotaExportError("only published rotas can be exported")
    scope = next(scope for scope in config.planning_scopes if scope.id == rota.scope_id)

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_margins(10, 10, 10)
    pdf.set_auto_page_break(True, margin=10)

    any_page = False
    for venue in config.venues:
        rows = _staff_rows(build_venue_grid(rota, shifts, employees, config, venue.id))
        if not rows:
            continue
        any_page = True

        pdf.add_page()
        title = rota_pdf_title(venue.name, scope.name, rota)
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

        pdf.set_font("Helvetica", "", 9)
        with pdf.table(
            col_widths=_COL_WIDTHS,
            line_height=9 * 0.45,
            text_align="LEFT",
            padding=0.8,
            headings_style=FontFace(emphasis="BOLD", fill_color=(220, 220, 220)),
        ) as table:
            header_row = table.row()
            header_row.cell(to_latin1("Employee"))
            for day_index in range(7):
                day = rota.week_start + timedelta(days=day_index)
                header_row.cell(to_latin1(f"{_DAY_ABBR[day_index]} {day:%d.%m.}"))

            for row in rows:
                table_row = table.row()
                if row.kind == GridRowKind.area:
                    table_row.cell(
                        to_latin1(row.label),
                        colspan=8,
                        style=FontFace(emphasis="BOLD", fill_color=(240, 240, 240)),
                    )
                else:
                    table_row.cell(to_latin1(row.label))
                    for cell_lines in row.cells:
                        table_row.cell(_cell_text(cell_lines))

    if not any_page:
        raise RotaExportError("the rota has no shift assigned to a person")

    return bytes(pdf.output())


__all__ = [
    "RotaExportError",
    "build_rota_pdf",
    "rota_pdf_filename",
    "rota_pdf_title",
    "to_latin1",
]
