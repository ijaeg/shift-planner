"""CP-SAT model builder for the WP-02 solver spike.

Design (approved before coding, see conversation / commit history):
- Shift templates are expanded into dated shift instances on one absolute
  weekly timeline in minutes (0..10080, Monday 00:00 = 0). This answers
  question 3: shift-instance variables, not a fine-grained time-slot grid,
  because demand is already discrete per template and this representation
  handles midnight-crossing shifts (end_min > day boundary) for free.
- HR-7 (split shift), HR-8 (rest + daily max) and HR-11 (no double-booking)
  are all implemented as pairwise "forbid this combination" constraints
  between two shift instances of the same employee, each gated by a group
  assumption literal via only_enforce_if. This is a deliberate refinement
  of the Halt-1 design (which sketched HR-11 via AddNoOverlap/intervals):
  group-level assumption gating needs every constraint instance to carry an
  enforcement literal, so the pairwise form is used uniformly for all three
  rule groups instead of mixing NoOverlap with ad-hoc pairwise constraints.
- HR-2/HR-3/HR-4/HR-6 are enforced structurally: the assignment variable
  x[employee, shift] is only created when the pair is eligible. There is
  nothing left for an assumption literal to relax, so they get none (see
  RESULTS.md for the consequence for FR-7).
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Literal

from ortools.sat.python import cp_model
from sample_data import Employee, ShiftInstance

# Objective weights (minutes-denominated costs). CP-SAT's own model
# validator rejects an objective if its STRUCTURAL worst case (each
# variable at its own domain bound, ignoring every other constraint -
# e.g. mini-job minutes ignoring the HR-9 cap that normally limits them)
# exceeds roughly int64_max/2, which is tighter than the "true" (solved,
# constraint-respecting) maxima used in an earlier pass of this
# calibration. Using the structural bounds instead (fair<=50_400,
# plus<=176_340, mini_job<=52_950, external<=37_620, minus<=45_420;
# derived and checked against CpModel.validate() in RESULTS.md), a
# rigorous big-M chain fits for only 3 of the 5 tiers: fairness < plus <
# mini_job (each weight here exceeds the weighted sum of every lower
# tier's structural max, so that ordering is a proven guarantee, not
# just an observation). external and minus are practically, not
# rigorously, separated beyond that - see RESULTS.md for why a 4th or
# 5th rigorous tier is not achievable at this granularity, and for the
# recommendation (staged/lexicographic solving) for the real solver.
W_FAIRNESS = 1
W_PLUS = 100_000
W_MINI_JOB = 30_000_000_000
W_EXTERNAL = 1_000_000_000_000
W_MINUS = 10_000_000_000_000

TARGETED_CONTRACTS = {"full_time", "part_time"}

GroupLiteralName = Literal["HR5", "HR7", "HR8", "HR9", "HR11"]
ALL_GROUPS: tuple[GroupLiteralName, ...] = ("HR5", "HR7", "HR8", "HR9", "HR11")


@dataclass
class LaborLawParams:
    daily_max_min: int
    rest_min: int
    split_break_max_min: int
    split_span_max_min: int


@dataclass
class ScenarioFixture:
    """A manager-fixed assignment that is not subject to solver choice."""

    employee_id: str
    instance_id: str


@dataclass
class BuiltModel:
    model: cp_model.CpModel
    x: dict[tuple[str, str], cp_model.IntVar]
    ext: dict[str, cp_model.IntVar]
    minus: dict[str, cp_model.IntVar]
    plus: dict[str, cp_model.IntVar]
    fairness_spread: dict[str, cp_model.IntVar]
    group_literals: dict[GroupLiteralName, cp_model.IntVar]
    instances_by_id: dict[str, ShiftInstance]
    raw_terms: dict[str, cp_model.LinearExpr]


def _eligible(emp: Employee, inst: ShiftInstance) -> bool:
    """Structural eligibility for HR-2/HR-3/HR-4/HR-6 (no variable otherwise).

    Bar-strong (HR-5) is deliberately NOT checked here: bar instances get a
    variable for every service-qualified employee so that HR-5 can be
    relaxed via its assumption literal at solve time (see _add_hr5).
    """
    if emp.area != inst.area:
        return False
    if inst.role not in emp.qualifications:
        return False
    if inst.venue not in emp.allowed_venues:
        return False
    return inst.day not in emp.unavailable_days


def _comparable_groups(employees: list[Employee]) -> dict[str, list[Employee]]:
    groups: dict[str, list[Employee]] = {}
    for emp in employees:
        key = f"{emp.area}:{emp.contract_type}"
        groups.setdefault(key, []).append(emp)
    return {key: members for key, members in groups.items() if len(members) >= 2}


def build_model(
    employees: list[Employee],
    instances: list[ShiftInstance],
    labor_law: LaborLawParams,
    *,
    use_assumptions: bool,
    fixtures: list[ScenarioFixture] | None = None,
    include_objective: bool = True,
) -> BuiltModel:
    model = cp_model.CpModel()
    instances_by_id = {inst.id: inst for inst in instances}
    fixtures = fixtures or []

    eligible_pairs: dict[str, list[str]] = {inst.id: [] for inst in instances}
    x: dict[tuple[str, str], cp_model.IntVar] = {}
    for inst in instances:
        for emp in employees:
            if inst.requires_bar_strong:
                is_eligible = (
                    emp.area == inst.area
                    and inst.role in emp.qualifications
                    and inst.venue in emp.allowed_venues
                    and inst.day not in emp.unavailable_days
                )
            else:
                is_eligible = _eligible(emp, inst)
            if is_eligible:
                var = model.new_bool_var(f"x_{emp.id}_{inst.id}")
                x[emp.id, inst.id] = var
                eligible_pairs[inst.id].append(emp.id)

    group_literals: dict[GroupLiteralName, cp_model.IntVar] = {
        name: model.new_bool_var(f"g_{name}") for name in ALL_GROUPS
    }
    if use_assumptions:
        model.add_assumptions(list(group_literals.values()))
    else:
        for lit in group_literals.values():
            model.add(lit == 1)

    # HR-1: coverage, external slack per instance.
    ext: dict[str, cp_model.IntVar] = {}
    for inst in instances:
        ub = inst.headcount if inst.external_allowed else 0
        ext_var = model.new_int_var(0, ub, f"ext_{inst.id}")
        ext[inst.id] = ext_var
        assigned = [x[emp_id, inst.id] for emp_id in eligible_pairs[inst.id]]
        model.add(sum(assigned) + ext_var == inst.headcount)

    # HR-5: bar coverage on Thu-Sun evenings; relaxable eligibility.
    for inst in instances:
        if not inst.requires_bar_strong:
            continue
        for emp_id in eligible_pairs[inst.id]:
            emp = next(e for e in employees if e.id == emp_id)
            if not emp.bar_strong:
                model.add(x[emp_id, inst.id] + group_literals["HR5"] <= 1)

    # Manager-fixed assignments (R4): not subject to solver choice, no slack.
    for fx in fixtures:
        model.add(x[fx.employee_id, fx.instance_id] == 1)

    # HR-7 (same start-day pairs) / HR-8 (different start-day pairs + daily max).
    for emp in employees:
        emp_instances = [inst for inst in instances if (emp.id, inst.id) in x]
        for a, b in combinations(emp_instances, 2):
            early, late = (a, b) if a.start_min <= b.start_min else (b, a)
            gap = late.start_min - early.end_min
            if gap < 0:
                continue  # overlap is handled below by HR-11
            if early.day == late.day:
                span = late.end_min - early.start_min
                if gap > labor_law.split_break_max_min or span > labor_law.split_span_max_min:
                    model.add(x[emp.id, early.id] + x[emp.id, late.id] <= 1).only_enforce_if(
                        group_literals["HR7"]
                    )
            else:
                if gap < labor_law.rest_min:
                    model.add(x[emp.id, early.id] + x[emp.id, late.id] <= 1).only_enforce_if(
                        group_literals["HR8"]
                    )

        # Daily max: a shift counts toward the day it STARTS (change 3;
        # needs legal verification, see RESULTS.md).
        for day in range(7):
            day_instances = [inst for inst in emp_instances if inst.day == day]
            if not day_instances:
                continue
            total = sum(x[emp.id, inst.id] * inst.duration_min for inst in day_instances)
            model.add(total <= labor_law.daily_max_min).only_enforce_if(group_literals["HR8"])

    # HR-11: no double-booking / overlapping assignments.
    for emp in employees:
        emp_instances = [inst for inst in instances if (emp.id, inst.id) in x]
        for a, b in combinations(emp_instances, 2):
            if a.start_min < b.end_min and b.start_min < a.end_min:
                model.add(x[emp.id, a.id] + x[emp.id, b.id] <= 1).only_enforce_if(
                    group_literals["HR11"]
                )

    # HR-9: mini-job weekly hour cap (stand-in for the monthly earnings cap).
    for emp in employees:
        if emp.contract_type != "mini_job":
            continue
        emp_instances = [inst for inst in instances if (emp.id, inst.id) in x]
        total = sum(x[emp.id, inst.id] * inst.duration_min for inst in emp_instances)
        assert emp.mini_job_weekly_cap_min is not None
        model.add(total <= emp.mini_job_weekly_cap_min).only_enforce_if(group_literals["HR9"])

    # SG-1: minus/plus hours vs. weekly target (asymmetric weight in the objective).
    minus: dict[str, cp_model.IntVar] = {}
    plus: dict[str, cp_model.IntVar] = {}
    for emp in employees:
        if emp.contract_type not in TARGETED_CONTRACTS:
            continue
        emp_instances = [inst for inst in instances if (emp.id, inst.id) in x]
        actual = sum(x[emp.id, inst.id] * inst.duration_min for inst in emp_instances)
        # Tight bounds (not just [0, 10_080]): actual in [0, 10_080] forces
        # minus <= target and plus <= 10_080 - target. Without this, minus
        # and plus could inflate together unboundedly for the same employee,
        # which is physically meaningless and (found while calibrating
        # objective weights) blows up the worst-case bound used to check
        # for int64 overflow. See RESULTS.md.
        m = model.new_int_var(0, emp.weekly_target_min, f"minus_{emp.id}")
        p = model.new_int_var(0, 10_080 - emp.weekly_target_min, f"plus_{emp.id}")
        model.add(actual - emp.weekly_target_min == p - m)
        minus[emp.id] = m
        plus[emp.id] = p

    # SG-3: fair spread of weekend/evening shift-minutes within comparable groups.
    fairness_spread: dict[str, cp_model.IntVar] = {}
    we_minutes_terms: dict[str, cp_model.LinearExpr] = {}
    for emp in employees:
        emp_instances = [
            inst for inst in instances if (emp.id, inst.id) in x and inst.is_weekend_or_evening
        ]
        we_minutes_terms[emp.id] = sum(
            x[emp.id, inst.id] * inst.duration_min for inst in emp_instances
        )
    for group_key, members in _comparable_groups(employees).items():
        max_we = model.new_int_var(0, 10_080, f"max_we_{group_key}")
        min_we = model.new_int_var(0, 10_080, f"min_we_{group_key}")
        for emp in members:
            model.add(we_minutes_terms[emp.id] <= max_we)
            model.add(we_minutes_terms[emp.id] >= min_we)
        spread = model.new_int_var(0, 10_080, f"spread_{group_key}")
        model.add(spread == max_we - min_we)
        fairness_spread[group_key] = spread

    minus_raw = sum(minus.values())
    plus_raw = sum(plus.values())
    external_raw = sum(ext[inst.id] * inst.duration_min for inst in instances)
    mini_job_raw = sum(
        x[emp.id, inst.id] * inst.duration_min
        for emp in employees
        if emp.contract_type == "mini_job"
        for inst in instances
        if (emp.id, inst.id) in x
    )
    fairness_raw = sum(fairness_spread.values())

    # Raw (unweighted, minutes-denominated) terms for reporting.
    raw_terms = {
        "minus_minutes": minus_raw,
        "external_minutes": external_raw,
        "mini_job_minutes": mini_job_raw,
        "plus_minutes": plus_raw,
        "fairness_spread": fairness_raw,
    }
    if include_objective:
        # CP-SAT only supports assumption-based infeasibility cores in a
        # pure feasibility model (see the "non-fully supported setting"
        # warning quoted in RESULTS.md) - callers solving with assumptions
        # must pass include_objective=False.
        model.minimize(
            W_MINUS * minus_raw
            + W_EXTERNAL * external_raw
            + W_MINI_JOB * mini_job_raw
            + W_PLUS * plus_raw
            + W_FAIRNESS * fairness_raw
        )

    return BuiltModel(
        model=model,
        x=x,
        ext=ext,
        minus=minus,
        plus=plus,
        fairness_spread=fairness_spread,
        group_literals=group_literals,
        instances_by_id=instances_by_id,
        raw_terms=raw_terms,
    )
