# WP-02: CP-SAT solver spike — results

Run with `uv run python spikes/solver_spike/spike.py` (OR-Tools 9.15.6755, Python 3.13,
single machine, no tuning rounds — values below are exactly what the spike printed).

## Results table (R1–R4)

| Run | Phase 1 (8 workers, no assumptions) | Phase 2 (1 worker, assumptions) |
|---|---|---|
| **R1** base week, no event, rest=11h | status **FEASIBLE**, 30.648s (hit the 30s limit — did not prove optimality), 753 vars / 1653 constraints | n/a (phase 1 not infeasible) |
| **R2** base week + Saturday event, rest=11h | status **FEASIBLE**, 30.011s (also hit the limit), 779 vars / 1692 constraints | n/a |
| **R3** R2 with shortened rest=10h | status **OPTIMAL**, 19.140s, 779 vars / 1495 constraints | n/a |
| **R4** R2 + service lead fixed on early Sunday shift, external disabled for event lead | status **INFEASIBLE**, 0.000s, 781 vars / 1696 constraints | status **INFEASIBLE**, 0.001s, 781 vars / 1691 constraints, conflicting groups: **all of** `HR5, HR7, HR8, HR9, HR11` (see finding 2 below — the true cause is HR‑8 alone) |

Objective breakdown (raw, unweighted minutes — see "Objective weights" below for why these are
reported unweighted):

| Run | minus (min) | external (min) | mini-job (min) | plus (min) | fairness spread (min) |
|---|---|---|---|---|---|
| R1 | 11,010 | 0 | 300 | 30 | 2,700 |
| R2 | 9,270 | 0 | 300 | 1,170 | 2,340 |
| R3 | 9,270 | 0 | 300 | 1,170 | 1,980 |
| R4 | — (infeasible) | | | | |

## Answers to the spike's questions

### Q1 — Can CP-SAT produce a feasible weekly rota within 30s (A-5)? How good is the objective?

**Partially.** CP-SAT always finds a *feasible* rota well inside the 30s budget (R1/R2 report a
feasible solution, just not a proof of optimality by the deadline). But it did **not always
prove optimality within 30s**: R1 and R2 both timed out at `FEASIBLE`, while R3 — a *larger*
model (same instances as R2 plus a relaxed rest period) — proved `OPTIMAL` in 19.1s. This is
counter-intuitive (the "harder-looking" scenario solved faster) and is a real, reproducible
measurement, not noise from a single run. A plausible explanation is search-tree symmetry: R1/R2
likely have many assignment permutations with identical cost (interchangeable cooks/service
staff), which can make *proving* optimality much harder than *finding* a good solution, while
R3's extra slack from the relaxed rest period may have broken some of that symmetry. **Practical
answer for NFR-7/A-5: 30s reliably yields a usable, near-optimal plan, but is not long enough to
*guarantee* a provably optimal one for every scenario shape** — the real solver should treat the
time limit as a "best effort within budget" and should not assume `OPTIMAL` status.

The objective values themselves are small and plausible: mini-job and external use stay minimal
(external = 0 in every feasible run — the roster has enough people that agency staff were never
needed), and permanent-staff minus-hours are large (9,270–11,010 minutes/week across ~22 people).
This is **not a solver defect** — it is a genuine property of the hard-coded sample roster:
targeted (full-time + part-time) weekly hour targets sum to 45,420 minutes, but total weekly
demand is only 34,740 (no event) to 37,620 (with event) minutes. The fictional roster is
structurally overstaffed relative to demand, so permanent staff are necessarily under-scheduled —
which is exactly the "under-scheduled permanent staff are paid anyway" pain point from
PRODUCT_SPEC.md §2.1. This should be called out if the sample roster is reused elsewhere: either
demand needs to grow or headcount needs to shrink for the minus-hours numbers to look
representative of a healthy rota.

### Q2 — Can infeasibility be explained per rule group (FR-7)?

**Not reliably, with group-level assumption literals alone — this is the spike's most important
finding.** R4 is a deliberately trivial, instantly-detected conflict (the service lead is forced
onto two shifts with only a 6-hour gap between them, 360 minutes short of the 660-minute rest
requirement). Expectation: `sufficient_assumptions_for_infeasibility()` should name `HR8` alone.
Instead it names all five groups.

This is not a bug in the model — it is explicit, documented CP-SAT behaviour, reproduced verbatim
from the solver's own log when run with `log_search_progress=True`:

> `Warning: solving with assumptions was requested in a non-fully supported setting. We will
> assume these assumptions true while solving, but if the model is infeasible, you will not get
> a useful 'sufficient_assumptions_for_infeasibility' field in the response, it will include all
> assumptions.`

Presolve resolved the conflict (`Unsat after presolving constraint #353: bool_or { literals: -656
}`) before the search ever got to explore which individual assumption could be relaxed, so the
"sufficient" set degrades to the full input list — exactly the behaviour OR-Tools's own
troubleshooting guide warns about ("this set is minimised but not guaranteed minimal"). This was
verified, not assumed: forcing every literal except HR8 to `true` via a hard constraint (bypassing
assumptions entirely) still reproduces `INFEASIBLE` for the real reason (HR8's rest-gap
constraint), confirming HR8 is indeed the true and only cause — the assumption mechanism just
can't name it precisely here.

**Implication for FR-7 in the real solver:** one assumption literal per rule *group* is not
enough to produce a trustworthy per-rule explanation for AC-4.1/AC-4.4, at least not for conflicts
simple enough for presolve to resolve immediately (which is likely to be the common case for the
exact kind of "obviously broken" fixed-assignment conflict S-4 cares about). Two concrete fixes to
evaluate before the real solver ships this behaviour to the manager:
1. **Per-constraint-instance assumption literals** instead of one shared literal per rule group,
   so presolve has a finer unit to isolate — then map the returned literals back to rule groups
   for display.
2. **MUS-style minimisation**, per the OR-Tools troubleshooting guide: minimise the (weighted) sum
   of assumption literals as a *second* solve, rather than relying on the one-shot "sufficient"
   set, to get an actually-minimal explanation.
Both are solver-time-budget trade-offs (more literals or a second optimisation pass) that need
measuring against NFR-7's 30s budget before committing either way.

### Q3 — How should split shifts, midnight-crossing shifts and rest periods be modelled?

**Shift templates expanded into dated shift instances on one absolute weekly timeline (minutes
since Monday 00:00, 0–10,080)** — not a fine-grained time-slot grid. This worked cleanly:
- Midnight-crossing shifts (the Saturday 18:00→02:00 event) need no special-casing: `end_min`
  simply exceeds the day boundary.
- Split shifts and rest periods are **pairwise "forbid this combination" constraints** between
  two instances of the same employee (same start-day pair → HR-7 split-shift limits; different
  start-day pair → HR-8 rest-gap), rather than `AddNoOverlap`/interval variables as sketched at
  Halt 1. This was a deliberate refinement made during implementation: assumption-literal grouping
  needs every constraint instance to carry an `only_enforce_if` enforcement literal, and
  `AddNoOverlap` doesn't decompose that way cleanly, so HR-7, HR-8 and HR-11 (double-booking) all
  ended up using the same uniform pairwise pattern. This scales as O(shifts²) per employee, which
  was entirely manageable at this model size (≤ ~1,700 constraints total) but is worth watching if
  the real solver's per-employee shift count grows much larger.
- Daily-max attribution (change 3, agreed at Halt 1): a shift counts toward the day it **starts**.
  Implemented directly via each instance's own `day` field. **This needs legal verification** —
  PRODUCT_SPEC.md doesn't specify which day a midnight-crossing shift's hours count against for
  the ArbZG daily cap, and start-day attribution was a modelling choice, not a verified rule.

## Objective weights: calibration and reasoning (change 2)

Change 2 asked for all cost terms in minutes (including `ext cost = weight × shift minutes`) and
weights calibrated so **minus > external > mini-job > plus > fairness** genuinely holds, with the
final weights and reasoning stated here.

**What was tried and rejected:** a textbook big-M lexicographic chain (each weight exceeding the
weighted sum of every lower-priority term's maximum) was computed bottom-up against the model's
*true solved maxima* (found by maximising each raw term alone: minus≤45,420, external≤37,620,
mini-job≤3,300, plus≤37,320, fairness-spread≤50,400 minutes). That chain is mathematically valid
for the first four tiers but the fifth (minus) requires a weight whose own term already exceeds
int64 — confirmed by direct computation, not just an asymptotic argument.

**A tighter problem surfaced during that check, which was fixed in the model, not just the
weights:** `minus[e]` and `plus[e]` were originally both bounded `[0, 10_080]` independently, so
nothing stopped them inflating *together* for the same employee (e.g. minus=2,000 and plus=500
simultaneously), which is physically meaningless (an employee cannot be simultaneously
under-target and over-target) and made the worst-case bound used for overflow-safety far larger
than necessary. Fixed by bounding each variable against its true meaningful range:
`minus[e] ∈ [0, weekly_target_min]`, `plus[e] ∈ [0, 10_080 - weekly_target_min]`.

**A second, stricter ceiling was then found empirically, not derivable from int64_max alone:**
CP-SAT's own `CpModel.validate()` rejects an objective whose *structural* worst case (every
variable at its own declared domain bound, ignoring every other constraint in the model — e.g.
mini-job minutes ignoring the HR-9 cap that normally limits them, since that cap is a separate
gated constraint, not a variable-domain restriction) exceeds roughly **int64_max / 2**, not
int64_max. This was confirmed by binary search (holding other weights at 1): the maximum safe
single weight for the minus term alone was found to be ≈1.0×10¹⁴, giving a term of ≈4.6×10¹⁸ ≈
int64_max/2. Using the *structural* (constraint-ignorant) bounds instead of the solved maxima —
fairness≤50,400, plus≤176,340, mini-job≤52,950, external≤37,620, minus≤45,420 — a rigorous chain
fits for only **three** of the five tiers.

**Final weights used** (verified via `CpModel.validate()` returning no error on every scenario,
and via re-running all four scenarios):

| Term | Weight | Status |
|---|---|---|
| fairness_spread | 1 | — |
| plus_minutes | 100,000 | **rigorous**: exceeds fairness's structural max (50,400) |
| mini_job_minutes | 30,000,000,000 | **rigorous**: exceeds (plus + fairness)'s structural max (17,634,050,400) with ~1.7× margin |
| external_minutes | 1,000,000,000,000 | practical only (33× mini-job's weight; not proven to dominate mini-job's structural max) |
| minus_minutes | 10,000,000,000,000 | practical only (10× external's weight; the top tier, which the analysis above shows *cannot* be made rigorous at this granularity without overflowing int64) |

**Reasoning, stated plainly:** fairness < plus < mini-job is a *proven* lexicographic guarantee
for this model — the solver will never trade a minute of mini-job time for any achievable amount
of plus-hours or fairness-spread improvement, regardless of input. external and minus are only
*practically* separated (observed to hold in all four runs; external was 0 in every feasible run,
so its priority relative to mini-job was never actually exercised and remains empirically
unverified by this particular sample). **Recommendation for the real solver:** use true staged
(lexicographic) optimisation for FR-6 — solve and fix the optimal value of the highest-priority
term, then solve the next tier subject to that fixed value, and so on — which has no tier limit
and no overflow ceiling, rather than a single weighted-sum objective. A single weighted sum is
fine for 2–3 priority levels; SG-1 through SG-3 as a true 5-way total order is already past where
that approach holds up rigorously.

## Modelling recommendation for the real solver (FR-6, FR-7)

1. **Keep shift-instance variables + pairwise rule constraints** (Q3) — they worked cleanly and
   handle midnight-crossing and split shifts without special-casing.
2. **Replace the single weighted-sum objective with staged (lexicographic) solving** for FR-6,
   per the weight-calibration finding above.
3. **Use per-constraint-instance assumption literals, not one per rule group, and/or add a
   MUS-minimisation second pass**, per the FR-7 finding above — group-level literals alone did not
   reliably name the true cause even in the simplest possible infeasible case.
4. **Give HR-2/HR-3/HR-4/HR-6 their own relaxation path** if FR-7 explanations ever need to cover
   them (see open risks below) — the spike enforces them structurally (no variable created at
   all), which means they can never be named as an infeasibility cause.
5. **Treat the 30s limit as "good plan, not provably optimal"** (Q1) rather than assuming
   `OPTIMAL` status; surface `FEASIBLE`-not-`OPTIMAL` to the manager as "this is a good plan, a
   better one might exist" rather than silently treating it the same as `OPTIMAL`.

## Open risks

- **FR-7 group-level assumptions degrade to "all groups" on presolve-resolved conflicts** (Q2
  finding) — needs a design decision (finer literals vs. MUS pass vs. accept the limitation and
  have the agent fall back to a generic "legal conflict" message) before AC-4.1/AC-4.4 can be
  built on top of it.
- **HR-2/HR-3/HR-4/HR-6 are not assumption-relaxable** — fine for the spike's scope, but FR-7's
  "names the conflicting rule groups" promise currently can't cover these four rules at all.
- **Daily-max midnight attribution (start-day) needs legal verification** — not confirmed against
  ArbZG or the hospitality collective agreement; flagged in PRODUCT_SPEC.md as HR-8 "(verify)"
  already, this adds one more specific sub-question to resolve.
- **Objective weight calibration for minus vs. external is practical, not proven** — see above;
  carries real risk if a future scenario's magnitudes diverge sharply from this sample's.
- **R1/R2 did not prove optimality within 30s** — A-5's 30s assumption should be re-examined with
  a wider set of scenarios before being treated as sufficient for every case, not just this
  sample's four runs.
- **The fictional sample roster is structurally overstaffed relative to demand** (Q1 finding) —
  minus-hours numbers from this roster are not representative of a "healthy" rota and shouldn't be
  used as an EV-2 baseline without adjustment.
- **Rounding/approximation choices made to keep the spike in scope, not yet verified:**
  A-1 (event kitchen/service split fixed 2/3), Q-7 (only the service lead qualifies as event
  lead), HR-9's weekly-hours stand-in for the real monthly mini-job earnings cap, and no hour
  balance carry-over between weeks (SG-1 uses only the current week's target).

## Dependency change

`ortools` added as a runtime dependency via `uv add ortools` (now needed by the real FR-6 solver,
not just this spike); `uv.lock` updated accordingly.
