"""WP-03 fixture generator: runs the WP-02 solver spike to produce the rota
data the click dummy shows (spikes/ux_dummy/app.py never solves at runtime).

Run with:  uv run python spikes/ux_dummy/make_fixtures.py

Every displayed rota is solver-produced and rule-compliant. This script
never modifies spikes/solver_spike/; it imports it by inserting its
directory into sys.path inside a function (keeps ruff E402 clean) and reuses
its sample data, LaborLawParams (rest 11 h) and two-phase solving pattern
(phase 2 only on INFEASIBLE, no objective, 1 worker) unchanged.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _load_solver_spike() -> tuple[Any, ...]:
    """Import the WP-02 spike modules without modifying spikes/solver_spike/."""
    spike_dir = str(Path(__file__).resolve().parents[1] / "solver_spike")
    if spike_dir not in sys.path:
        sys.path.insert(0, spike_dir)
    import cpsat_model as cm
    import sample_data as sd
    import spike as sp
    from ortools.sat.python import cp_model

    return sd, sp, cm, cp_model


sd, sp, cm, cp_model = _load_solver_spike()

TIME_LIMIT_SEC = sp.TIME_LIMIT_SEC


def _status_name(status: int) -> str:
    return {
        cp_model.OPTIMAL: "OPTIMAL",
        cp_model.FEASIBLE: "FEASIBLE",
        cp_model.INFEASIBLE: "INFEASIBLE",
        cp_model.UNKNOWN: "UNKNOWN",
        cp_model.MODEL_INVALID: "MODEL_INVALID",
    }.get(status, str(status))


def _extract_assignments(solver: Any, built: Any) -> list[dict[str, Any]]:
    assignments = []
    for (emp_id, inst_id), var in built.x.items():
        if solver.value(var):
            inst = built.instances_by_id[inst_id]
            assignments.append(
                {
                    "employee_id": emp_id,
                    "instance_id": inst_id,
                    "venue": inst.venue,
                    "day": inst.day,
                    "start_min": inst.start_min,
                    "end_min": inst.end_min,
                    "area": inst.area,
                    "role": inst.role,
                }
            )
    return assignments


def _extract_external(solver: Any, built: Any) -> list[dict[str, Any]]:
    slots = []
    for inst_id, var in built.ext.items():
        count = solver.value(var)
        if count > 0:
            inst = built.instances_by_id[inst_id]
            slots.append(
                {
                    "instance_id": inst_id,
                    "venue": inst.venue,
                    "day": inst.day,
                    "start_min": inst.start_min,
                    "end_min": inst.end_min,
                    "area": inst.area,
                    "role": inst.role,
                    "count": count,
                }
            )
    return slots


def _employee_minutes(
    employees: list[Any], assignments: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    totals: dict[str, int] = {}
    for a in assignments:
        totals[a["employee_id"]] = totals.get(a["employee_id"], 0) + (a["end_min"] - a["start_min"])
    result = {}
    for emp in employees:
        entry: dict[str, Any] = {
            "minutes": totals.get(emp.id, 0),
            "weekly_target_min": emp.weekly_target_min,
            "area": emp.area,
            "contract_type": emp.contract_type,
            "mini_job_cap_min": emp.mini_job_weekly_cap_min,
        }
        result[emp.id] = entry
    return result


@dataclass
class SolveResult:
    status: str
    wall_time_sec: float
    assignments: list[dict[str, Any]]
    external_slots: list[dict[str, Any]]
    employee_minutes: dict[str, dict[str, Any]]
    phase2_status: str | None
    conflicting_groups: list[str] | None
    built: Any


def solve(
    employees: list[Any],
    instances: list[Any],
    labor_law: Any,
    fixtures: list[Any] | None = None,
) -> SolveResult:
    """Two-phase solve matching spike.py: phase 2 only on INFEASIBLE, no
    objective, 1 worker."""
    fixtures = fixtures or []
    built1 = cm.build_model(
        employees, instances, labor_law, use_assumptions=False, fixtures=fixtures
    )
    solver1 = cp_model.CpSolver()
    solver1.parameters.num_search_workers = 8
    solver1.parameters.max_time_in_seconds = TIME_LIMIT_SEC
    status1 = solver1.solve(built1.model)

    assignments: list[dict[str, Any]] = []
    external_slots: list[dict[str, Any]] = []
    employee_minutes: dict[str, dict[str, Any]] = {}
    if status1 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        assignments = _extract_assignments(solver1, built1)
        external_slots = _extract_external(solver1, built1)
        employee_minutes = _employee_minutes(employees, assignments)

    phase2_status: str | None = None
    conflicting_groups: list[str] | None = None
    if status1 == cp_model.INFEASIBLE:
        built2 = cm.build_model(
            employees,
            instances,
            labor_law,
            use_assumptions=True,
            fixtures=fixtures,
            include_objective=False,
        )
        solver2 = cp_model.CpSolver()
        solver2.parameters.num_search_workers = 1
        solver2.parameters.max_time_in_seconds = TIME_LIMIT_SEC
        status2 = solver2.solve(built2.model)
        phase2_status = _status_name(status2)
        conflicting_groups = []
        if status2 == cp_model.INFEASIBLE:
            index_to_name = {lit.index: name for name, lit in built2.group_literals.items()}
            conflicting_groups = [
                index_to_name[idx]
                for idx in solver2.sufficient_assumptions_for_infeasibility()
                if idx in index_to_name
            ]

    return SolveResult(
        status=_status_name(status1),
        wall_time_sec=solver1.wall_time,
        assignments=assignments,
        external_slots=external_slots,
        employee_minutes=employee_minutes,
        phase2_status=phase2_status,
        conflicting_groups=conflicting_groups,
        built=built1,
    )


def _labor_law_default() -> Any:
    return cm.LaborLawParams(
        daily_max_min=sd.DAILY_MAX_MIN,
        rest_min=sd.REST_MIN_DEFAULT,
        split_break_max_min=sd.SPLIT_BREAK_MAX_MIN,
        split_span_max_min=sd.SPLIT_SPAN_MAX_MIN,
    )


def _result_to_json(result: SolveResult) -> dict[str, Any]:
    return {
        "status": result.status,
        "wall_time_sec": result.wall_time_sec,
        "assignments": result.assignments,
        "external_slots": result.external_slots,
        "employee_minutes": result.employee_minutes,
    }


# --- S-1: scenario R2 (base week + Saturday event) -------------------------


def build_s1_base() -> tuple[dict[str, Any], SolveResult]:
    employees = sd.build_employees()
    instances = sd.build_instances(include_event=True)
    labor_law = _labor_law_default()
    result = solve(employees, instances, labor_law)
    if result.status not in ("OPTIMAL", "FEASIBLE"):
        raise RuntimeError(f"s1_base: expected a feasible plan, got {result.status}")
    return _result_to_json(result), result


# --- S-2: absence scenario ---------------------------------------------------


def build_s2_replan(s1_result: SolveResult) -> dict[str, Any]:
    employees = sd.build_employees()
    instances = sd.build_instances(include_event=True)
    labor_law = _labor_law_default()

    s1_assignments = s1_result.assignments

    sick_cook_id = None
    for emp in employees:
        if not emp.id.startswith("COOK"):
            continue
        has_friday = any(
            a["employee_id"] == emp.id and a["day"] == sd.FRIDAY for a in s1_assignments
        )
        if has_friday:
            sick_cook_id = emp.id
            break
    if sick_cook_id is None:
        raise RuntimeError("s2_replan: no cook (role cook, not head chef) has a Friday shift")

    vacated_instance_ids = [
        a["instance_id"]
        for a in s1_assignments
        if a["employee_id"] == sick_cook_id and a["day"] == sd.FRIDAY
    ]

    base_fixtures = [
        cm.ScenarioFixture(employee_id=a["employee_id"], instance_id=a["instance_id"])
        for a in s1_assignments
        if not (a["employee_id"] == sick_cook_id and a["day"] == sd.FRIDAY)
    ]

    # Mark the sick cook unavailable on Friday so the solver has no free
    # variable left to refill the vacated seat with them: _eligible() (and
    # therefore variable creation in build_model) checks unavailable_days.
    sick_emp = next(e for e in employees if e.id == sick_cook_id)
    sick_emp_friday_off = replace(
        sick_emp, unavailable_days=sick_emp.unavailable_days | {sd.FRIDAY}
    )
    employees_s2 = [sick_emp_friday_off if e.id == sick_cook_id else e for e in employees]

    # Employees already covering a vacated (multi-headcount) instance
    # already hold a seat on it and cannot take a second one there.
    already_on_vacated = {
        a["employee_id"] for a in s1_assignments if a["instance_id"] in vacated_instance_ids
    }

    instances_by_id = {i.id: i for i in instances}
    candidates_pool = [
        emp
        for emp in employees_s2
        if emp.id not in already_on_vacated
        and emp.area == sd.KITCHEN
        and sd.COOK in emp.qualifications
        and all(cm._eligible(emp, instances_by_id[inst_id]) for inst_id in vacated_instance_ids)
    ]

    s1_minutes = s1_result.employee_minutes
    candidate_results: list[dict[str, Any]] = []
    feasible_solved: dict[str, SolveResult] = {}
    for emp in candidates_pool:
        fixtures = base_fixtures + [
            cm.ScenarioFixture(employee_id=emp.id, instance_id=inst_id)
            for inst_id in vacated_instance_ids
        ]
        result = solve(employees_s2, instances, labor_law, fixtures=fixtures)
        feasible = result.status in ("OPTIMAL", "FEASIBLE")
        remaining_min = s1_minutes[emp.id]["weekly_target_min"] - s1_minutes[emp.id]["minutes"]
        entry = {
            "employee_id": emp.id,
            "contract_type": emp.contract_type,
            "feasible": feasible,
            "remaining_to_target_min": remaining_min,
        }
        if feasible:
            feasible_solved[emp.id] = result
        else:
            entry["conflicting_groups"] = result.conflicting_groups
        candidate_results.append(entry)

    # AC-2.2 order: contract group (all kitchen candidates here are
    # full_time), then within a group most-under-target first.
    feasible_ranked = sorted(
        [c for c in candidate_results if c["feasible"]],
        key=lambda c: -c["remaining_to_target_min"],
    )
    infeasible_rest = [c for c in candidate_results if not c["feasible"]]
    ranked_candidates = feasible_ranked + infeasible_rest

    # AC-2.2: external last. Not an actual substitute employee, so it is
    # appended after ranking, not sorted into it; not selectable in the
    # dummy.
    if all(instances_by_id[inst_id].external_allowed for inst_id in vacated_instance_ids):
        ranked_candidates.append(
            {"employee_id": "EXTERNAL", "contract_type": "external", "feasible": True}
        )

    if not feasible_ranked:
        raise RuntimeError("s2_replan: no feasible candidate found for the vacated Friday shift(s)")

    top_id = feasible_ranked[0]["employee_id"]
    top_result = feasible_solved[top_id]

    assert not any(
        a["employee_id"] == sick_cook_id and a["day"] == sd.FRIDAY for a in top_result.assignments
    ), "s2_replan: sick cook still assigned on Friday in the re-plan"

    # Diff restricted to the vacated instances: everyone else assigned to
    # those (possibly multi-headcount) instances is unchanged.
    old_on_vacated = {
        (a["employee_id"], a["instance_id"])
        for a in s1_assignments
        if a["instance_id"] in vacated_instance_ids
    }
    new_on_vacated = {
        (a["employee_id"], a["instance_id"])
        for a in top_result.assignments
        if a["instance_id"] in vacated_instance_ids
    }
    removed = [
        a
        for a in s1_assignments
        if (a["employee_id"], a["instance_id"]) in old_on_vacated - new_on_vacated
    ]
    added = [
        a
        for a in top_result.assignments
        if (a["employee_id"], a["instance_id"]) in new_on_vacated - old_on_vacated
    ]

    return {
        "sick_employee_id": sick_cook_id,
        "vacated_instance_ids": vacated_instance_ids,
        "candidates": ranked_candidates,
        "chosen_candidate_id": top_id,
        "replan": _result_to_json(top_result),
        "diff": {"removed": removed, "added": added},
    }


# --- S-4: service lead fixed on Sunday opening, event lead rest conflict ---


def build_s4_conflict() -> dict[str, Any]:
    employees = sd.build_employees()
    instances = sd.build_instances(include_event=True, r4_fixtures=True)
    labor_law = _labor_law_default()
    fixtures = [cm.ScenarioFixture(employee_id="SVCLEAD1", instance_id="fixed_sunday_opening")]
    result = solve(employees, instances, labor_law, fixtures=fixtures)
    if result.status != "INFEASIBLE":
        raise RuntimeError(f"s4_conflict: expected INFEASIBLE, got {result.status}")

    instances_by_id = {i.id: i for i in instances}
    sat_shift = instances_by_id["event_lead"]
    sun_shift = instances_by_id["fixed_sunday_opening"]
    actual_rest_min = sun_shift.start_min - sat_shift.end_min

    return {
        "phase1_status": result.status,
        "wall_time_sec": result.wall_time_sec,
        "phase2_status": result.phase2_status,
        "conflicting_groups": result.conflicting_groups,
        "person": "SVCLEAD1",
        "shift_a": {
            "instance_id": sat_shift.id,
            "venue": sat_shift.venue,
            "day": sat_shift.day,
            "start_min": sat_shift.start_min,
            "end_min": sat_shift.end_min,
            "area": sat_shift.area,
            "role": sat_shift.role,
        },
        "shift_b": {
            "instance_id": sun_shift.id,
            "venue": sun_shift.venue,
            "day": sun_shift.day,
            "start_min": sun_shift.start_min,
            "end_min": sun_shift.end_min,
            "area": sun_shift.area,
            "role": sun_shift.role,
        },
        "required_rest_min": labor_law.rest_min,
        "actual_rest_min": actual_rest_min,
    }


def build_s4_external(s1_result: SolveResult) -> dict[str, Any]:
    """Build on the published s1_base rota: fix every s1_base assignment
    except SVCLEAD1 on event_lead (the external lead takes that seat), plus
    SVCLEAD1 on the new fixed Sunday opening."""
    instances = (
        sd._restaurant_lunch_instances()
        + sd._restaurant_dinner_instances()
        + sd._dishwasher_instances()
        + sd._bistro_instances()
        + sd._event_instances(external_allowed_for_lead=True)
        + [sd._r4_fixed_sunday_shift()]
    )
    employees = sd.build_employees()
    labor_law = _labor_law_default()
    fixtures = [
        cm.ScenarioFixture(employee_id=a["employee_id"], instance_id=a["instance_id"])
        for a in s1_result.assignments
        if not (a["employee_id"] == "SVCLEAD1" and a["instance_id"] == "event_lead")
    ]
    fixtures.append(cm.ScenarioFixture(employee_id="SVCLEAD1", instance_id="fixed_sunday_opening"))
    result = solve(employees, instances, labor_law, fixtures=fixtures)
    if result.status not in ("OPTIMAL", "FEASIBLE"):
        raise RuntimeError(
            f"s4_external: expected a feasible plan built on s1_base, got {result.status} "
            f"(conflicting_groups={result.conflicting_groups})"
        )
    return _result_to_json(result)


def _r4_later_start_shift() -> Any:
    start = sd.at(sd.SUNDAY, 13, 0)
    return sd.ShiftInstance(
        id="fixed_sunday_opening",
        venue=sd.RESTAURANT,
        day=sd.SUNDAY,
        start_min=start,
        end_min=start + 8 * 60,
        area=sd.SERVICE,
        role=sd.SERVICE_LEAD,
        headcount=1,
        external_allowed=False,
    )


def build_s4_later_start(s1_result: SolveResult) -> dict[str, Any]:
    """Build on the published s1_base rota: fix every s1_base assignment
    (SVCLEAD1 stays on event_lead) plus SVCLEAD1 on the later Sunday
    opening."""
    instances = (
        sd._restaurant_lunch_instances()
        + sd._restaurant_dinner_instances()
        + sd._dishwasher_instances()
        + sd._bistro_instances()
        + sd._event_instances(external_allowed_for_lead=False)
        + [_r4_later_start_shift()]
    )
    employees = sd.build_employees()
    labor_law = _labor_law_default()
    fixtures = [
        cm.ScenarioFixture(employee_id=a["employee_id"], instance_id=a["instance_id"])
        for a in s1_result.assignments
    ]
    fixtures.append(cm.ScenarioFixture(employee_id="SVCLEAD1", instance_id="fixed_sunday_opening"))
    result = solve(employees, instances, labor_law, fixtures=fixtures)
    if result.status not in ("OPTIMAL", "FEASIBLE"):
        raise RuntimeError(
            f"s4_later_start: expected a feasible plan built on s1_base, got {result.status} "
            f"(conflicting_groups={result.conflicting_groups})"
        )
    payload = _result_to_json(result)
    payload["phase2_status"] = result.phase2_status
    payload["conflicting_groups"] = result.conflicting_groups
    return payload


def _assignment_diff_counts(
    before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> tuple[int, int]:
    before_keys = {(a["employee_id"], a["instance_id"]) for a in before}
    after_keys = {(a["employee_id"], a["instance_id"]) for a in after}
    return len(before_keys - after_keys), len(after_keys - before_keys)


def _write(name: str, payload: dict[str, Any]) -> None:
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    path = FIXTURES_DIR / name
    path.write_text(json.dumps(payload, indent=2))


def _summarise(name: str, payload: dict[str, Any]) -> None:
    status = payload.get("status") or payload.get("phase1_status")
    wall_time = payload.get("wall_time_sec")
    external = payload.get("external_slots")
    diff = payload.get("diff")
    groups = payload.get("conflicting_groups")
    parts = [f"{name}:"]
    if status is not None:
        parts.append(f"status={status}")
    if wall_time is not None:
        parts.append(f"time={wall_time:.3f}s")
    if external is not None:
        parts.append(f"external_slots={len(external)}")
    if diff is not None:
        parts.append(f"diff(removed={len(diff['removed'])},added={len(diff['added'])})")
    if groups is not None:
        parts.append(f"conflicting_groups={groups}")
    print(" ".join(parts))


def main() -> None:
    s1_payload, s1_result = build_s1_base()
    _write("s1_base.json", s1_payload)
    _summarise("s1_base", s1_payload)

    s2_payload = build_s2_replan(s1_result)
    _write("s2_replan.json", s2_payload)
    print(
        f"s2_replan: sick={s2_payload['sick_employee_id']} "
        f"vacated={s2_payload['vacated_instance_ids']} "
        f"candidates={[(c['employee_id'], c['feasible']) for c in s2_payload['candidates']]} "
        f"chosen={s2_payload['chosen_candidate_id']}"
    )
    _summarise("s2_replan", s2_payload)

    s4_conflict_payload = build_s4_conflict()
    _write("s4_conflict.json", s4_conflict_payload)
    _summarise("s4_conflict", s4_conflict_payload)
    print(
        f"  actual_rest_min={s4_conflict_payload['actual_rest_min']} "
        f"required_rest_min={s4_conflict_payload['required_rest_min']}"
    )

    s4_external_payload = build_s4_external(s1_result)
    _write("s4_external.json", s4_external_payload)
    _summarise("s4_external", s4_external_payload)
    removed, added = _assignment_diff_counts(
        s1_payload["assignments"], s4_external_payload["assignments"]
    )
    print(f"  diff vs s1_base: removed={removed} added={added}")

    s4_later_start_payload = build_s4_later_start(s1_result)
    _write("s4_later_start.json", s4_later_start_payload)
    _summarise("s4_later_start", s4_later_start_payload)
    removed, added = _assignment_diff_counts(
        s1_payload["assignments"], s4_later_start_payload["assignments"]
    )
    print(f"  diff vs s1_base: removed={removed} added={added}")


if __name__ == "__main__":
    main()
