from __future__ import annotations

import io
from pathlib import Path

import pytest
from pypdf import PdfReader

from shift_planner.domain.demand import build_shift_instances
from shift_planner.evaluation.ev7_material import (
    Ev7Material,
    _build_ev7_material,
    build_ev7_material,
    main,
)
from shift_planner.evaluation.plan_quality import minus_minutes, plus_minutes
from shift_planner.ui.grid import build_venue_grid

REPO_ROOT = Path(__file__).resolve().parents[2]

_FORBIDDEN_WORDS = (
    "optimal",
    "good plan",
    "proposed",
    "published",
    "solver",
    "greedy",
    "baseline",
)


@pytest.fixture(scope="module")
def solver_first_build():
    return _build_ev7_material(REPO_ROOT, "solver")


@pytest.fixture(scope="module")
def greedy_first_build():
    return _build_ev7_material(REPO_ROOT, "greedy")


def _all_text(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    return "".join(page.extract_text() for page in reader.pages)


def _venue_page_count(build) -> int:
    shifts = build_shift_instances(
        build.config, "service", build.solver_rota.week_start, build.events
    )
    count = 0
    for venue in build.config.venues:
        rows = build_venue_grid(build.solver_rota, shifts, build.employees, build.config, venue.id)
        if rows:
            count += 1
    return count


def test_pdfs_are_valid_pdfs(solver_first_build) -> None:
    material = solver_first_build.material
    assert material.pdf_a.startswith(b"%PDF")
    assert material.pdf_b.startswith(b"%PDF")


def test_page_count_matches_venues_with_grid_rows(solver_first_build) -> None:
    material = solver_first_build.material
    expected_pages = _venue_page_count(solver_first_build) + 1

    reader_a = PdfReader(io.BytesIO(material.pdf_a))
    reader_b = PdfReader(io.BytesIO(material.pdf_b))
    assert len(reader_a.pages) == expected_pages
    assert len(reader_b.pages) == expected_pages


def test_pdfs_contain_expected_labels(solver_first_build) -> None:
    material = solver_first_build.material
    text_a = _all_text(material.pdf_a)
    text_b = _all_text(material.pdf_b)

    assert "Plan A" in text_a
    assert "Plan B" in text_b
    assert "External" in text_a
    assert "External" in text_b
    assert "Hours per person" in text_a
    assert "Hours per person" in text_b


def test_pdfs_contain_no_forbidden_words(solver_first_build) -> None:
    material = solver_first_build.material
    for data in (material.pdf_a, material.pdf_b):
        text = _all_text(data).lower()
        for word in _FORBIDDEN_WORDS:
            assert word not in text
        for status in ("optimal", "feasible", "infeasible", "unknown"):
            assert status not in text


def test_minus_and_plus_minutes_match_plan_quality(solver_first_build) -> None:
    build = solver_first_build
    material = build.material

    for rota, rows in (
        (build.solver_rota, material.hours_a),
        (build.baseline_rota, material.hours_b),
    ):
        expected_minus = minus_minutes(
            rota,
            config=build.config,
            employees=build.employees,
            absences=build.absences,
            events=build.events,
        )
        expected_plus = plus_minutes(
            rota,
            config=build.config,
            employees=build.employees,
            absences=build.absences,
            events=build.events,
        )

        permanent_rows = [r for r in rows if r.contract_type.value in ("full_time", "part_time")]
        minus = sum(max(0, r.target_min - r.planned_min) for r in permanent_rows)
        plus = sum(max(0, r.planned_min - r.target_min) for r in permanent_rows)

        assert minus == expected_minus
        assert plus == expected_plus


def test_greedy_as_plan_a_swaps_key_and_external_slots(greedy_first_build) -> None:
    build = greedy_first_build
    key = build.material.key

    assert key.plan_a == "greedy"
    assert key.plan_b == "solver"

    external_greedy = sum(1 for a in build.baseline_rota.assignments if a.employee_id is None)
    assert key.external_slots_a == external_greedy


def test_build_ev7_material_returns_material(solver_first_build) -> None:
    material = build_ev7_material(REPO_ROOT, "solver")
    assert isinstance(material, Ev7Material)


def test_cli_requires_plan_a() -> None:
    with pytest.raises(SystemExit) as exc_info:
        main([])
    assert exc_info.value.code == 2


def test_cli_rejects_invalid_plan_a() -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--plan-a", "bogus"])
    assert exc_info.value.code == 2


def test_cli_writes_material(tmp_path: Path) -> None:
    exit_code = main(["--plan-a", "solver", "--out-dir", str(tmp_path)])
    assert exit_code == 0
    assert (tmp_path / "plan_a.pdf").read_bytes().startswith(b"%PDF")
    assert (tmp_path / "plan_b.pdf").read_bytes().startswith(b"%PDF")
    assert (tmp_path / "ev7_key.json").exists()
