from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import pytest
from pypdf import PdfReader

from shift_planner.agent.proposals import propose_week
from shift_planner.config.loader import load_config
from shift_planner.config.schema import PlanningConfig
from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource
from shift_planner.data.week_inputs import WeekInputs
from shift_planner.domain.models import Area
from shift_planner.domain.planning import Assignment, Rota, RotaStatus
from shift_planner.domain.staff import Employee
from shift_planner.store import RotaStore
from shift_planner.ui.pdf import (
    RotaExportError,
    build_rota_pdf,
    rota_pdf_filename,
    rota_pdf_title,
    to_latin1,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEK_START = date(2026, 12, 7)  # a Monday, ISO week 50
WEEK_END = date(2026, 12, 13)


def _load_config(stem: str) -> PlanningConfig:
    return load_config(REPO_ROOT / "config" / f"{stem}.yaml")


def _employees(stem: str) -> list[Employee]:
    base = REPO_ROOT / "data" / "generated" / stem / "dev"
    return FileEmployeeSource(base / "employees.json").list_employees()


def _absences(stem: str) -> list:
    base = REPO_ROOT / "data" / "generated" / stem / "dev"
    return FileAbsenceSource(base / "absences.json").list_absences(WEEK_START, WEEK_END)


def _publish_week50(
    tmp_path: Path, stem: str, scope_id: str
) -> tuple[Rota, list, list[Employee], PlanningConfig, RotaStore]:
    config = _load_config(stem)
    employees = _employees(stem)
    absences = _absences(stem)
    rota_store = RotaStore(tmp_path / f"{stem}.db")

    inputs = WeekInputs(
        scope_id=scope_id,
        week_start=WEEK_START,
        employees=employees,
        absences=absences,
        events=[],
        previous_work_end={},
    )
    result = propose_week(
        config,
        scope_id,
        WEEK_START,
        inputs=inputs,
        rota_store=rota_store,
        time_limit_s=20.0,
        num_workers=1,
        random_seed=0,
    )
    assert result.pending is not None
    rota_store.publish(
        result.pending.rota, config=config, employees=employees, absences=absences, events=[]
    )
    rota = rota_store.latest(scope_id, WEEK_START)
    assert rota is not None
    shifts = rota_store.shifts(scope_id, WEEK_START)
    return rota, shifts, employees, config, rota_store


def _first_lines(data: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(data))
    lines = []
    for page in reader.pages:
        text = page.extract_text()
        lines.append(text.splitlines()[0] if text else "")
    return lines


def test_three_venues_service(tmp_path: Path) -> None:
    rota, shifts, employees, config, _store = _publish_week50(tmp_path, "three_venues", "service")
    data = build_rota_pdf(rota, shifts, employees, config)

    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == 2
    for page in reader.pages:
        box = page.mediabox
        assert round(float(box.width)) == 842
        assert round(float(box.height)) == 595

    lines = _first_lines(data)
    assert lines[0] == "Demo Restaurant · Service · Week 50 (07.12.-13.12.2026) · Published v1"
    assert lines[1] == "Demo Bistro · Service · Week 50 (07.12.-13.12.2026) · Published v1"

    page1 = reader.pages[0].extract_text()
    needles = ("Emma Q.", "Noah V.", "Nina I.", "Hanna N.", "Mon 07.12.", "Sun 13.12.", "-15:00")
    for needle in needles:
        assert needle in page1
    assert "Nina D." not in page1

    page2 = reader.pages[1].extract_text()
    for needle in ("Noah V.", "Felix S.", "Hanna O.", "Nina D."):
        assert needle in page2

    full_text = "".join(page.extract_text() for page in reader.pages)
    assert "External" not in full_text
    assert "–" not in full_text


def test_three_venues_kitchen(tmp_path: Path) -> None:
    rota, shifts, employees, config, _store = _publish_week50(tmp_path, "three_venues", "kitchen")
    data = build_rota_pdf(rota, shifts, employees, config)

    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == 2
    page1 = reader.pages[0].extract_text()
    assert "Kitchen" in page1
    assert "Dishwashing" in page1
    assert "Max H." in page1


def test_three_venues_kitchen_dishwashing_dropped_without_assignments(tmp_path: Path) -> None:
    rota, shifts, employees, config, _store = _publish_week50(tmp_path, "three_venues", "kitchen")
    shifts_by_id = {shift.id: shift for shift in shifts}
    new_assignments = [
        Assignment(shift_id=a.shift_id, employee_id=None)
        if shifts_by_id[a.shift_id].area == Area.dishwashing
        else a
        for a in rota.assignments
    ]
    rota2 = rota.model_copy(update={"assignments": new_assignments})

    data = build_rota_pdf(rota2, shifts, employees, config)
    page1 = PdfReader(io.BytesIO(data)).pages[0].extract_text()
    assert "Kitchen" in page1
    assert "Dishwashing" not in page1


def test_single_venue_all_areas(tmp_path: Path) -> None:
    rota, shifts, employees, config, _store = _publish_week50(tmp_path, "single_venue", "all")
    data = build_rota_pdf(rota, shifts, employees, config)

    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == 1
    lines = _first_lines(data)
    assert lines[0] == "Demo Brasserie · All areas · Week 50 (07.12.-13.12.2026) · Published v1"


def test_proposed_rota_cannot_be_exported(tmp_path: Path) -> None:
    rota, shifts, employees, config, _store = _publish_week50(tmp_path, "three_venues", "service")
    proposed = rota.model_copy(update={"status": RotaStatus.proposed, "version": rota.version + 1})

    with pytest.raises(RotaExportError, match="only published rotas can be exported"):
        build_rota_pdf(proposed, shifts, employees, config)


def test_rota_without_any_person_assignment_cannot_be_exported(tmp_path: Path) -> None:
    rota, shifts, employees, config, _store = _publish_week50(tmp_path, "three_venues", "service")
    all_external = [Assignment(shift_id=a.shift_id, employee_id=None) for a in rota.assignments]
    rota2 = rota.model_copy(update={"assignments": all_external})

    with pytest.raises(RotaExportError, match="the rota has no shift assigned to a person"):
        build_rota_pdf(rota2, shifts, employees, config)


def test_rota_pdf_filename() -> None:
    rota = Rota(
        scope_id="service",
        week_start=date(2026, 12, 7),
        assignments=[],
        status=RotaStatus.published,
        version=2,
    )
    assert rota_pdf_filename("three_venues", rota) == "rota_three_venues_service_2026-W50_v2.pdf"

    rota_jan = rota.model_copy(update={"week_start": date(2026, 1, 5)})
    assert (
        rota_pdf_filename("three_venues", rota_jan) == "rota_three_venues_service_2026-W02_v2.pdf"
    )


def test_rota_pdf_title() -> None:
    rota = Rota(
        scope_id="service",
        week_start=date(2026, 12, 7),
        assignments=[],
        status=RotaStatus.published,
        version=1,
    )
    title = rota_pdf_title("Demo Restaurant", "Service", rota)
    assert title == "Demo Restaurant · Service · Week 50 (07.12.-13.12.2026) · Published v1"


def test_to_latin1() -> None:
    assert to_latin1("10:00–15:00 · 2× Jörg Łukasz") == "10:00-15:00 · 2× Jörg ?ukasz"
