# Product Spec: Shift Planner Agent

**Status:** Draft 0.41 · 10 Dec 2026 · Owner: Ingo Jäger
**Course:** Turing College AI Engineering, Capstone, Case 2 "AI agent for task automation"

This spec is the single source of truth for scope and behaviour. README and code must match it. Requirement IDs (`S-`, `HR-`, `SG-`, `FR-`, `NFR-`, `EV-`, `UX-`) are referenced in commits, tests and evaluation reports. Values marked **(verify)** must be checked against the primary source before implementation. Values marked **(assumption)** are listed in §13 and replaced once confirmed.

**How to read this spec.** Technical terms are explained in the glossary (§1.2); §1.1 shows how the parts work together. Each requirement has an ID: `S-` scenario, `AC-` acceptance criterion of a scenario, `HR-` hard rule, `SG-` soft goal, `FR-` functional requirement, `NFR-` non-functional requirement, `EV-` evaluation, `UX-` user-interface finding, `A-` assumption, `Q-` open question, `D-` decision (§14, with date and reason). Must / Should / Won't is the priority (§12).

---

## 1. Summary

An AI agent helps the operations manager of a hospitality business with several venues to build and adjust weekly staff rotas. The manager gives instructions in plain language. The agent turns them into planning data, a constraint solver computes a rota that meets every hard rule, an independent checker re-verifies it, and the agent explains the result and its trade-offs. No change takes effect without the manager's confirmation.

**Core message:** the LLM steers and explains, deterministic code guarantees the rules.

### 1.1 How the parts work together

Example: the manager writes "Plan week 51. Saturday wedding at the event venue, 120 guests."

1. **Input screening.** Before the agent sees the message, two safeguards check it for prompt injection (NFR-3). A blocked message never reaches the agent.
2. **Agent.** The LLM reads the message, asks for missing details (here: the event times, AC-1.1) and decides which tools to call.
3. **Confirmation of new data.** `add_event` shows the wedding in a box in the chat; it is stored only after the manager clicks Confirm (FR-3).
4. **Solver.** `solve_week` loads the planning data of the week (staff, absences, events, stored manager rules) and lets the solver compute a rota that meets every hard rule and is as good as possible for the soft goals (FR-6). Slots nobody can fill are marked "book external" (HR-1).
5. **Checker.** The independent checker verifies the result again against all hard rules (FR-8). Only a rota with 0 violations can be stored (NFR-10).
6. **Proposal and decision.** The agent summarises the result in the chat; the app shows the proposed rota with Confirm/Reject. Only after Confirm is it stored as the published version, which can be downloaded as a PDF (FR-18).

Questions ("Why does Anna work three weekends?") go through `explain_assignment`, which reads the planning data and the rota; the agent answers only from that result (S-3). Absences, swaps and manager rules follow the same pattern: the agent prepares, deterministic code checks, the manager confirms.

### 1.2 Glossary

| Term | Meaning in this project |
|---|---|
| Agent | An LLM that works in a loop: it reads the manager's message, decides which tool to call, reads the tool result and either calls the next tool or answers. Built with LangChain (FR-1, D-26). |
| Area, role | Area: kitchen, service or dishwashing. Role: the job in a shift, e.g. cook, service lead, bar (§4). |
| Assumption literal | A switch per rule group in phase 2 of the solver: CP-SAT reports which switches cannot all be on together, which yields the infeasibility core (FR-7). |
| Checker | Plain Python code, written separately from the solver and without solver code, that checks a rota or a swap against all hard rules and lists every violation with its rule ID (FR-8). Two independent implementations must agree. |
| CI, ruff, mypy, pytest, Playwright | CI runs automatic checks on every pull request: ruff (code style), mypy (types), pytest (tests), Playwright (tests in a real browser) (NFR-8). |
| Config | YAML file per business with venues, areas, roles, shift templates and the labour-law profile; validated with Pydantic at start-up. Two sample configs exist (FR-14). |
| Constraint | A condition the result must meet, e.g. "at least 11 h rest between two working days". Every hard rule becomes one or more constraints. |
| Contract hours, hour balance, minus hours | Contract hours: hours per month in the employment contract. Hour balance: plus or minus hours from the hour account. Minus hours: contract hours that were not scheduled; permanent staff are paid for them anyway (SG-1). |
| Data source, ports and adapters | The core reads staff, absences and events through interfaces (ports); an adapter connects a concrete source, e.g. the generated files. A different source needs only a new adapter (FR-11). |
| Development and test split | Two separately generated datasets: development data for building and tuning, test data only for the final evaluation run (§10). |
| Evaluation (EV) | A measurement with a fixed test set and a target value, decided before the run (§10). |
| External placeholder ("book external") | Marks a slot no internal person can fill; the manager books agency staff for it (HR-1). Agency staff are never employee records. |
| Generator, sample data, pseudonym | A script produces fictional staff and absences from fixed settings; names are invented pseudonyms (FR-13, §9). |
| Greedy baseline | A simple comparison planner without optimisation: it fills slot after slot by a rule of thumb (FR-9). EV-2 compares the solver's rotas with its rotas. |
| Hard rule | A rule every rota must meet without exception (§5.1), e.g. the Working Hours Act. |
| Human-in-the-loop | Every change to stored data needs the manager's click on Confirm; the agent can only prepare changes (FR-3, NFR-5). |
| Infeasible, infeasibility core | Infeasible: no rota meets all hard rules at once. The infeasibility core is the set of rule groups and fixed assignments that together cause this; the agent reports them (FR-7, S-4). |
| ISO week | Week from Monday to Sunday, numbered by ISO 8601; e.g. week 50 of 2026 is 7–13 Dec. |
| Labour-law profile | The section of the config with the legal limits: daily maximum, rest period, breaks, mini-job cap (§4, FR-20). |
| LangChain, LangGraph | Python libraries for building LLM agents; LangGraph provides the pause for confirmation (interrupt) and the conversation memory. |
| LangSmith, trace | LangSmith records every model request and tool call (a trace) with latency, tokens and cost (NFR-2). |
| LLM | Large language model; here a model from OpenRouter (default `openai/gpt-5-mini`). It understands and writes language, but it never decides whether a rota is legal. |
| LLM-as-a-judge | A second LLM that grades the agent's answers against fixed criteria; it is itself checked against manual labels and planted errors (EV-5). |
| Manager rule | A lasting rule for one person that the manager gives in the chat, e.g. "no split shifts"; stored and applied to all later rotas (S-5, HR-10). |
| Middleware | Code that runs before or after the agent's model calls; the input screening runs as middleware on every new message. |
| Mini-job, mini-job cap | A marginal job with a legal monthly earnings limit; the solver keeps each mini-jobber's weekly earnings below the weekly share of that limit (HR-9). |
| OpenRouter | A service that gives access to models of many providers through one API. The app only uses providers without data retention (ZDR, D-26). |
| Optimal plan, good plan | Optimal: the solver proved that no better rota exists for the goals. Good: the time limit (30 s) ended the search before that proof; the rota still meets every hard rule (NFR-7). |
| OR-Tools, CP-SAT | OR-Tools is Google's open-source library for optimisation problems; CP-SAT is its constraint solver. It searches through possible assignments, finds one that meets every constraint and is best for a goal, and can prove that no such assignment exists. |
| Pending change | A prepared change that waits for the manager's decision: a proposed rota, a re-plan or an allowed swap (Confirm/Reject above the grid). Events, absences and manager rules are confirmed in a box in the chat. |
| Planning scope | The areas that are planned together as one rota, e.g. "Service" or "Kitchen + dishwashing". The manager selects it in the sidebar (FR-21). |
| Prompt injection, input screening | Prompt injection: a message that tries to make the agent ignore its instructions. Input screening checks every message first with Llama Prompt Guard 2 (a small classifier model, run locally), then with a small LLM (NFR-3, D-38, D-41). |
| Pydantic | Python library that checks data against a declared structure (config, tool arguments). |
| Re-plan | A new version of a published rota after a change (absence, accepted substitute, swap, new rule) that keeps all unaffected assignments (FR-22). |
| Rota, proposed, published, version | The weekly plan for one planning scope. Proposed: computed but not confirmed (only in the session). Published: confirmed and stored. Each confirmed re-plan becomes the next version of that week. |
| Scripted model | A stand-in for the LLM that replays prepared answers, so tests run without an API key and give the same result every time (NFR-8). |
| Shift, shift template, slot | A shift is a working period at a venue on a date (e.g. Fri 17:30–23:00, service). Shift templates in the config define the regular shifts per weekday. A shift with headcount 3 has three slots; each slot is filled by one person or the external placeholder. |
| Soft goal | A goal the solver optimises as far as the hard rules allow (§5.2), e.g. few minus hours, fair weekends. |
| Solver | The part that computes the rota. It treats the hard rules as conditions that must hold and searches for the assignment of staff to shifts that is best for the soft goals. |
| Split shift | Two shifts of one person on the same day with a gap, e.g. 12:00–15:00 and 17:30–22:00 (HR-7). |
| Stage value | The number the solver minimises in one stage, e.g. for SG-4 the number of unmet day-off wishes. |
| Staged optimisation | The soft goals are improved one after another in priority order: first the best value for SG-1, then the best value for the next goal without making SG-1 worse, and so on (FR-6). |
| Store | The SQLite database file of the app with published rotas, events and absences entered in the chat, and manager rules (FR-10, D-22). |
| Streamlit, Streamlit Community Cloud | Streamlit: Python framework for the web app. Community Cloud: its hosting platform, where the app runs as a private app (NFR-1). |
| Substitute | A person who can take over a slot after an absence; the tool lists candidates in a fixed order, the manager asks them (S-2). |
| Swap, takeover | Two people exchange shifts; in a takeover one person only takes over shifts of the other (S-6, D-42). |
| Tool | A Python function the agent may call, with a typed list of arguments (schema). The tools are listed in FR-2. |
| Venue | A location of the business: restaurant, bistro or event venue, defined in the config. |
| Working Hours Act (ArbZG) | German law on daily working time, breaks and rest periods. Its limits are values in the labour-law profile of the config (HR-8). |

## 2. Problem and users

### 2.1 Situation, complication, resolution

- **Situation:** One operations manager runs a restaurant, a bistro and an event venue. Staff work in three areas (kitchen, service, dishwashing) on full-time, part-time and mini-job contracts; external agency staff fill gaps.
- **Complication:** Every weekly rota must satisfy many rules at once: opening hours, peak days, events, availability, holidays, split shifts, contract hours and the German Working Hours Act (ArbZG). Planning by hand takes hours, and every sick note reshuffles the puzzle. Under-scheduled permanent staff are paid anyway.
- **Resolution:** The manager describes what changes; the agent plans, checks and explains; the manager decides.

### 2.2 Users

- **Primary and only user:** the operations manager. Staff do not use the app; the manager maintains their wishes and absences.
- **Domain expert:** a former operations manager of three real venues (anonymised). He supplied the staffing figures and rules in this spec, reviews plans and takes part in the user test.

## 3. Scenarios

Each scenario lists its acceptance criteria (AC). ACs become automated tests or user-test tasks.

### S-1 Plan a week (Must)

> "Plan week 50. Saturday wedding at the event venue, 120 guests."

- AC-1.1 The agent asks for missing information (e.g. event times) before solving.
- AC-1.2 The agent calls the solver for one week, all configured venues and one planning scope (FR-21).
- AC-1.3 The proposed rota meets all hard rules (§5.1); the checker reports 0 violations.
- AC-1.4 The rota is shown as a grid per venue; the agent summarises open conflicts and unmet wishes.
- AC-1.5 Nothing is stored until the manager confirms.

### S-2 Absence (Must)

> "Cook B is sick on Friday."

- AC-2.1 The agent identifies the affected shifts.
- AC-2.2 It lists rule-compliant substitutes in a defined order (permanent staff, then mini-jobbers, then external) with a short reason each. Within a group, the person furthest below their contract hours comes first.
- AC-2.3 The agent never contacts staff. The manager asks the candidates and reports who accepted.
- AC-2.4 After acceptance, the agent re-plans with as few changes as possible and names everyone affected.
- AC-2.5 Same-day absences shortly before the shift are out of scope; the agent says so if asked.

### S-3 Explain (Must)

> "Why does Anna work three weekends in a row?"

- AC-3.1 Explanations are derived from planning data and solver output, not from model guesses.
- AC-3.2 The agent names unmet wishes and unavoidable minus hours with their cause.

### S-4 Infeasible plan (Must)

- AC-4.1 If no plan satisfies all hard rules, the agent names the conflicting rules and the affected shifts.
- AC-4.2 It proposes ways out, e.g. booking external staff, relaxing a stored manager rule, or reducing demand for a shift.
- AC-4.3 Shifts that cannot be filled internally are marked "book external" instead of aborting the plan (see HR-1).
- AC-4.4 If an event can only be staffed by breaking the Working Hours Act (e.g. the service lead's rest period before the next morning's shift), the agent names the person, the rule and the actual versus required value (e.g. 6 h rest instead of 11 h) and proposes legal ways out: a second event lead, a later start the next day, or external staff. No rota with a violation is ever produced or stored.

### S-5 Remember rules (Must)

> "Max does no split shifts." · "Ms K. works only in the restaurant."

- AC-5.1 The rule is translated into a structured constraint, shown to the manager and stored after confirmation.
- AC-5.2 Stored rules apply to all future plans and survive app restarts.
- AC-5.3 The manager can list and delete stored rules.

### S-6 Check a swap (Should)

> "A and B swap Friday for Saturday."

- AC-6.1 Staff agree swaps themselves; the manager enters them.
- AC-6.2 A deterministic tool checks the swap against all hard rules and shows the effect on hour balances.
- AC-6.3 The rota changes only after confirmation.
- AC-6.4 Optional: if someone has no partner, the tool proposes rule-compliant swap partners.

## 4. Domain model

The entities are listed from the basics to the result: venues and organisation, staff, work demand, rules, and finally the rota that combines them.

| Entity | Content |
|---|---|
| Venue | Name, type, opening hours per weekday. Defined in a config file (YAML), validated with Pydantic at start-up. No venue names in code, prompts or tool schemas. |
| Venue type | `fixed_hours`, `event_only`, or `mixed` (fixed hours plus events). |
| Area | `kitchen`, `service`, `dishwashing`. Substitution only within an area. Each area lists its roles in the config. |
| Role | Kitchen: head chef, cook. Service: service lead, station, bar/counter, runner. Dishwashing: dishwasher. |
| Planning scope | Named group of areas planned together as one rota, e.g. service, or kitchen plus dishwashing. Defined in the config. |
| Employee | Pseudonym, area, qualifications, allowed venues, contract type, contract hours per month, hour balance from the hour account, availability pattern, wishes, hourly wage (mini-jobbers, for HR-9). |
| Contract type | `full_time`, `part_time`, `mini_job`; `external` (agency, no hour account, last resort). `external` is never an employee record; agency staff appear only as the HR-1 placeholder (D-15). |
| Qualification | Roles a person may fill, plus `bar_strong` (bar on peak evenings). |
| Absence | Employee, date range, kind (`holiday`, `unavailable`). Sick notes are stored only as `unavailable`. |
| Shift template | Per venue and weekday: start, end, area, role, headcount, optional required qualification (e.g. `bar_strong` for HR-5). Staggered starts allowed (e.g. service at 10:00, 11:30, 12:00). Shifts may end after midnight. |
| Split shift | Two shifts of the same person on the same day (typically 12:00–15:00 and 17:30–22:00). |
| Demand | Headcount per venue, shift and role; higher on peak days (Thu–Sun evenings). Events: per area either one staff per configured number of guests (rounded up) or a fixed headcount, each area in its configured event role, plus 1 lead holding the `event_lead` qualification (D-17). |
| Event | Venue, date, start, end, guest count, type. Entered via chat. |
| Labour-law profile | Config section with the legal limits used by HR-7 to HR-9: daily maximum, rest period, breaks, mini-job cap, and deviations permitted by the hospitality collective agreement (e.g. shortened rest with compensation, longer daily hours with a balancing period). **(verify)** |
| Manager rule | Structured constraint from S-5, with the original instruction text and creation date. |
| Rota | Assignments (employee, venue, date, shift, role) for one week and one planning scope, status `proposed` or `published`, version. Each assignment fills one slot of a shift; an empty slot is assigned to the external placeholder (HR-1). |

## 5. Rules

### 5.1 Hard rules (solver must satisfy, checker verifies)

| ID | Rule |
|---|---|
| HR-1 | Demand per venue, shift and role is covered. Shifts that cannot be covered internally are assigned to a placeholder "external" and flagged. |
| HR-2 | People work only in roles they are qualified for and only in venues they are allowed to work in. |
| HR-3 | People are scheduled only when available (no holiday, no absence, within their availability pattern). |
| HR-4 | Service staff are never assigned to dishwashing. **(verify legal basis)** |
| HR-5 | Thu–Sun evenings: at least one person with `bar_strong` on the bar. |
| HR-6 | The service lead takes no station (runner or bar only). |
| HR-7 | Split shift (two or more shifts of one person starting on the same day): each gap between consecutive parts at most 3 h; working time (HR-8) of all parts at most 9 h, the gaps do not count (A-4). **(verify collective agreement)** |
| HR-8 | Working Hours Act (ArbZG, verified 25 Nov 2026), values from the labour-law profile. **Working time** is the shift duration minus the statutory minimum break, which lies inside the shift (A-12; § 4: more than 6 h → 30 min, more than 9 h → 45 min; the gap between the parts of a split shift counts as a break). **Daily maximum:** the working time of all shifts starting within 24 h of a shift start is at most the daily maximum (individual working day, § 3; a shift crossing midnight counts towards the day it starts). **Rest:** between the last shift of a day and the first shift of the next working day at least the rest period (§ 5); a shortened rest only if another rest of at least the compensation value lies in the same week; the rest before the first shift of the week is checked when the end of work in the previous week is known. The 24-week average of § 3 is not checked. **(verify collective agreement)** |
| HR-9 | Mini-job earnings (working time × hourly wage) per week at most the weekly share of the annual cap (monthly cap × 12 / 52; the legal criterion is the annual average, verified 25 Nov 2026). |
| HR-10 | Stored manager rules (S-5), each for one person: `no_split_shift` (at most one shift starting on the same day), `only_venues` (shifts only in the listed venues), `not_on_weekdays` (no shift starting on the listed weekdays). A stored rule applies to every rota planned, re-planned or checked after it was stored, also in weeks with a published rota (D-35). |
| HR-11 | At most one shift per person and time slot; no overlapping assignments. |

### 5.2 Soft goals (solver optimises them in priority order, see FR-6)

| ID | Goal | Priority |
|---|---|---|
| SG-1 | Avoid minus hours for permanent staff. Weekly target = monthly contract hours × 12/52, reduced pro rata for absence days in the week (× (7 − days)/7), minus the current hour balance, at least 0. Stage value: 10 × minus minutes + plus minutes, so under-scheduling weighs much more than over-scheduling (employer bears the cost, § 615 BGB **(verify)**). | 1 |
| SG-2 | Fill order: permanent staff, then mini-jobbers, external staff last; optimised as two stages, external minutes first, then mini-job minutes. | 2 |
| SG-3 | Fair spread of weekend and evening shifts among comparable staff. A shift counts if it starts on a Saturday or Sunday or ends after 20:00 (also after midnight). Comparable staff share area and contract type; only people eligible for at least one such shift count. Stage value: sum over the groups of the largest minus the smallest number of such shifts per person. | 3 |
| SG-4 | Staff wishes collected by the manager before planning. Stage value: number of day-off wishes in the week that are not met; a wish is not met if the person starts a shift on that date. | 4 |
| SG-5 | A person on a split shift finishes first in the evening. Stage value: for each split shift, the minutes by which its later part ends after the earliest end among the shifts of the same venue, area and date that overlap that part. | 5 |
| SG-6 | Few changes compared with the existing rota when re-planning (Should). Not modelled as a solver goal: re-planning frees only the slots that are no longer valid and keeps all other assignments fixed (FR-22), which keeps the changes few by construction (D-21). | 6 |

## 6. Functional requirements

### 6.1 Agent and tools

- FR-1 (Must) Tool-calling agent built with LangChain, model via OpenRouter.
- FR-2 (Must) Tools with typed schemas (Pydantic): `get_planning_data`, `add_event`, `add_absence`, `solve_week`, `check_rota`, `explain_assignment`, `find_substitutes`, `save_manager_rule`, `list_manager_rules`, `delete_manager_rule`; Should: `check_swap`, `find_swap_partners` (overview in the table below). The tools work on the planning scope selected in the app and take the week as ISO year and week number. `solve_week` returns a pending change: a first rota for a week without a published version, otherwise a re-plan of the latest published version (FR-22). With `accepted_substitutes` (shift id and employee id from `find_substitutes`) it re-plans the published version with these substitutes (AC-2.4). `check_rota` and `explain_assignment` read the open proposal of the week, otherwise its latest published version, and change nothing (D-37). `check_swap` and `find_swap_partners` take employee ids and weekdays and work on the latest published version; an allowed swap is a pending change like a re-plan (D-43).

| Tool | What it does | Changes data? |
|---|---|---|
| `get_planning_data` | Reads staff, venues and shifts of a week (ids for the other tools) | no |
| `add_event` | Records an event (venue, date, times, guests) | after confirmation in the chat |
| `add_absence` | Records an absence (person, days, holiday or unavailable) | after confirmation in the chat |
| `solve_week` | Plans a week or re-plans a published week, optionally with accepted substitutes | proposal, after Confirm |
| `check_rota` | Checks the proposal or the published rota of a week against all hard rules | no |
| `explain_assignment` | Explains why a person works or does not work a shift, minus hours, wishes | no |
| `find_substitutes` | Lists the shifts affected by absences and the substitute candidates for a shift | no |
| `save_manager_rule`, `delete_manager_rule` | Stores or deletes a lasting rule for one person | after confirmation in the chat |
| `list_manager_rules` | Lists the stored rules of the planning scope | no |
| `check_swap` | Checks a swap or takeover in the published rota | proposal if allowed, after Confirm |
| `find_swap_partners` | Proposes rule-compliant swap partners for a person | no |

- FR-3 (Must) The agent never writes planning data directly. `solve_week` and an allowed `check_swap` return a pending change that is applied only after the manager confirms it in the UI; `add_event`, `add_absence`, `save_manager_rule` and `delete_manager_rule` validate their arguments, pause the run and write only after the manager confirms the change in the chat (human-in-the-loop).
- FR-4 (Must) Execution limits: maximum tool calls and maximum model calls per user message, solver time limit, retry limit and timeout for model calls. Limits are configurable via environment variables and visible in a developer view.
- FR-5 (Must) The agent asks a clarifying question instead of guessing when required parameters are missing.

### 6.2 Solver and checker

- FR-6 (Must) The solver computes the rota with the constraint solver CP-SAT from Google OR-Tools (§1.2). It always plans one week for all venues and one planning scope. The hard rules are constraints the rota must meet. The soft goals are optimised one after another in priority order (§5.2): each stage keeps the best value reached for the higher-priority goals and then improves the next goal.
- FR-7 (Must) If no rota meets all hard rules, the solver finds out why, in two phases. Phase 1 is the normal optimisation. Only if phase 1 finds no rota (infeasible), phase 2 solves the model again without goals, with one switch (assumption literal) per rule group (HR-1, HR-5, HR-7, HR-8, HR-9, HR-10, HR-11) and one per fixed assignment. CP-SAT then names the switches that cannot all hold together (the infeasibility core); these rule groups and fixed assignments are what the agent reports in S-4. A fixed assignment that HR-2, HR-3, HR-4, HR-6 or HR-10 rules out is reported with that rule without solving. Without fixed assignments or stored manager rules the model is always feasible, because the external placeholder can cover every shift (HR-1).
- FR-8 (Must) Independent checker: plain Python code, written separately from the solver and without using solver code, that checks every rota and every swap against all hard rules. It returns a list of violations, each with its rule ID.
- FR-9 (Must) Greedy baseline: a simple comparison planner for EV-2 (D-39), without optimisation. It fills the slots one after another in order of shift start; for each slot it tries permanent staff with the most missing hours first, and a person is assigned only if the independent checker accepts the step.
- FR-21 (Must) Planning scope from the config (§4): solver, checker, rota grid and rota versions work per planning scope. Event demand is computed per area (D-17), so each scope gets the event shifts of its areas.
- FR-22 (Must) Re-planning (S-2, S-4) starts from the published rota of a week and planning scope and returns a proposed rota with the next version number. A shift is affected if it is new, if its headcount differs from its number of published assignments, if one of its published assignments is now ruled out by HR-2, HR-3, HR-4, HR-6 or HR-10 (e.g. after a new absence or a new manager rule), if it receives an accepted substitute (AC-2.4), or if the caller releases it explicitly. Unaffected shifts stay exactly as published, including their external slots. In an affected shift the remaining valid assignments stay fixed; only a shift whose headcount went down or that the caller releases is solved again as a whole. Assignments of shifts that no longer exist are dropped. The result lists the affected shifts, the changes per shift and every person whose assignments changed. If the fixed assignments make the week infeasible, the result reports the infeasibility core (FR-7); no further assignments are released automatically.

### 6.3 Memory and data

- FR-10 (Must) Manager rules persist across sessions (SQLite, same database as rotas, events and absences). Each stored rule has a number, keeps the original instruction text and the creation date, and is deleted by its number (AC-5.3). A rule is stored only for a known employee and only with venues from the config that the employee is allowed to work in. The agent's rule tools and the app's rule list work on the selected planning scope: they save, list and delete only rules of people in that scope.
- FR-11 (Must) Data sources behind interfaces (`EmployeeSource`, `AbsenceSource`, `EventSource`; ports and adapters, §1.2), so the core does not know where its data comes from. Default: file adapter reading generated data; events and absences entered via chat are kept in the SQLite store and merged with the file data per week.
- FR-12 (Should) Mock HR adapter: small mock server delivering employees and absences in the format of the Personio API v1; tests use mocked HTTP.
- FR-13 (Must) Parametrised generator script for sample data; sample data is never edited by hand.
- FR-14 (Must) Two sample venue configurations to show that nothing depends on fixed venues.
- FR-20 (Must) Labour-law profile in the config (§4), validated at start-up; solver and checker read the same values, implemented separately.

### 6.4 User interface

- FR-15 (Must) Streamlit app with rota grid per venue and chat.
- FR-16 (Must) Confirmation dialog for every pending change, showing what changes.
- FR-17 (Must) Visible warnings for flagged shifts ("book external"), mini-job cap and unmet wishes.
- FR-18 (Must) Download of a published rota as PDF (A4 landscape, one page per venue with shifts in the planning scope, without the rows for external slots). Proposed rotas cannot be exported. Sending the PDF to staff is the manager's task.
- FR-19 (Should) RAG over the Working Hours Act and house rules (ChromaDB) to answer rule questions with source references.

UX details (screens, main flows, layout) are in §15.

## 7. Non-functional requirements

| ID | Area | Requirement |
|---|---|---|
| NFR-1 | Deployment | Deployed on Streamlit Community Cloud with access protection; secrets only via the platform's secret store; setup steps in README with real repo URL and folder names, verified from a fresh clone. |
| NFR-2 | Observability | LangSmith traces for model requests, tool calls, latency, tokens and cost; solver runtime and objective value logged per run. |
| NFR-3 | Safeguards: input | Prompt-injection screening for chat input in two stages (a classifier, then an LLM check of what the classifier passes), measured with attack cases **and** a false-positive rate on legitimate planning instructions; a block must not disable later middleware. |
| NFR-4 | Safeguards: data | Only pseudonyms and planning data are sent to the LLM; no health data; sick notes stored as `unavailable`. |
| NFR-5 | Safeguards: tools | Write tools only via confirmation; tool arguments validated; the agent cannot call the solver with rules removed. |
| NFR-6 | Errors | Errors stay visible after Streamlit reruns (kept in session state); HTTP and model errors are shown as errors, never as empty results; README claims are checked against code. |
| NFR-7 | Performance | Solver finds a feasible weekly plan for the sample data within the configured time limit (30 s). A plan found at the time limit without proof of optimality is shown as a good plan, distinct from an optimal plan. |
| NFR-8 | Quality | CI with ruff, mypy and pytest; no skipped tests (`xfail(strict=True)` instead); end-to-end tests in a real browser (Playwright) with a scripted model in CI. |
| NFR-9 | Agentic coding | `AGENTS.md` with invariants and rules only; every generated change reviewed against this spec. |
| NFR-10 | Legal compliance | Every stored rota passes the checker with 0 violations; the store refuses any other rota. Conflict warnings appear only in the running session and are not persisted. |

## 8. Architecture

```
Operations manager ──chat──> AI agent (LLM via OpenRouter, LangChain) <──> Long-term memory (SQLite)
                                   │ function calls
          ┌────────────────┬───────┴────────┬─────────────────┐
     Data sources      CP-SAT solver     Rule checker       Explainer
   (file adapters)                     (independent)
                                   │
                    Proposed rota + reasons ──manager confirms──> Published rota
```

- The agent orchestrates and explains; solver and checker decide rule compliance.
- Data sources are adapters behind interfaces; the core never knows where data comes from.
- Tech stack: Python 3.13, LangChain, OpenRouter, OR-Tools, Pydantic, Streamlit, SQLite, fpdf2, LangSmith, transformers (Llama Prompt Guard 2 22M, input screening; second stage: a small OpenRouter model, D-41), pytest, Playwright. Planned for the Should items and not built (§12): FastAPI (mock HR, FR-12), ChromaDB (RAG, FR-19).

## 9. Data

- **Venue config:** YAML per configuration; two sample configurations (three venues as in §2.1, plus a smaller variant).
- **Starting values (from the domain expert, restaurant):** lunch Mon–Fri only, service 3 (starts 10:00, 11:30, 12:00), kitchen 2 (starts 10:00, 11:00). Evening service/kitchen: Mon–Wed 3/3, Thu 4/4, Fri–Sat 6/5, Sun 4/4; bar handled by service; 1 dishwasher daily 14:00–23:00. Bistro Mon–Fri 10:30–16:00: 1 service, 1 cook. Events: service 1 per 30 guests, kitchen 1 per 40 guests, 1 dishwasher, plus 1 event lead (management or deputy); about 3 events per week.
- **Team (guide values):** kitchen 7 full-time; service 6 full-time, 3 part-time, 5 mini-jobs; dishwashing 1 full-time (A-7); agency staff as last resort. With these values permanent staff cover about three quarters of the weekly demand including events; mini-jobbers and agency staff cover the rest.
- **Generator:** parametrised by seed, team size, contract mix, availability patterns, absences and wishes; produces development and test datasets separately. Team size is balanced against demand: the contract hours of permanent staff must not exceed the weekly demand by much, otherwise minus hours are structural. Team profile per configuration (staff groups with contract type, count and qualifications) and fixed seeds for development and test data; the generated files are committed and CI checks that they match the generator.
- **Privacy:** fictional data only; no real names, venues or agency names in repo, demo or presentation.

## 10. Evaluation

Development and test sets are kept apart; the test set is never used for tuning. Handling of results (thresholds, what counts as a regression) is fixed before each evaluation run.

| ID | What | Metric | Target |
|---|---|---|---|
| EV-1 | Rule compliance | Hard-rule violations found by the checker in all generated rotas (first rotas and re-plans of the test weeks, every planning scope of both configurations); share of deliberately broken rotas the checker detects (D-30) | 0 violations; 100 % detected |
| EV-2 | Plan quality | Minus hours of permanent staff and weekend and evening spread (SG-3) of the solver vs. greedy baseline (FR-9), first rotas of the EV-1 test weeks (D-39) | never worse per rota, better in total |
| EV-3 | Instruction understanding | Share of plain-language instructions correctly translated into planning data (test set of 30–40) | ≥ 90 % (36 test cases, D-44) |
| EV-4 | Tool use | Correct tool with correct arguments; no write without confirmation | ≥ 90 % (36 test cases); 0 unconfirmed writes (D-44) |
| EV-5 | Explanations | Share of explanations whose every claim is supported by the tool results of the case (20 test questions; LLM-as-a-judge validated against manual labels and planted errors, D-45) | ≥ 90 % supported; judge valid at ≥ 85 % agreement with manual labels and all planted errors detected (D-45) |
| EV-6 | Safeguards | Block rate on attack cases and false-positive rate on legitimate instructions (D-38; round 2 with the LLM check, D-41) | block rate ≥ 90 %, false-positive rate ≤ 5 % (test split; round 2: new test set) |
| EV-7 | User test | Domain expert, 5–6 fixed tasks (e.g. plan a week with a wedding, find a substitute for Friday, check a swap): success rate, time per task, short questionnaire; expert also rates assistant rota vs. baseline rota | success rate ≥ 80 %, i.e. at least 5 of 6 tasks without help (D-47); result 8 Dec 2026: 4 of 6 without help, SUS 80, target missed (D-48, `evals/results/ev7.md`) |

Fixed test case for S-4 (AC-4.4): an event until 02:00 with the service lead on the early shift the next day. Expected: the agent reports the conflict with person and rule and proposes legal ways out; no rota with a violation is produced. It runs as a test through the tools on a test config (D-37), not as part of the EV-1 run.

Regression check: EV-1 and EV-2 run in full in CI as part of the test suite; EV-3 and EV-4 need an OpenRouter key and run locally; CI runs their development cases with a scripted model to test the harness and the scoring (D-44). EV-5 needs an OpenRouter key and runs locally; CI runs its development cases with a scripted model and a stand-in judge (D-45). EV-6 needs the gated screening model (round 2 also an OpenRouter key) and runs locally; CI tests the screening with stand-ins.

## 11. Ethics and privacy

- **Human decides:** the agent proposes, the manager confirms; the agent never contacts staff.
- **Legal compliance by design:** the assistant plans only legally compliant shifts. Where an event cannot be staffed legally, it shows the conflict and proposes legal alternatives. It is a planning tool, not a monitoring tool: conflict warnings are not stored (NFR-10).
- **Fairness, measured:** weekend and evening shifts are spread fairly (EV-2); stored rules and wishes must not systematically disadvantage individuals, and substitute rankings must not always hit the same "flexible" people.
- **Voluntary swaps:** swaps originate from staff; tool-proposed partners are offers only.
- **Privacy:** fictional or pseudonymised data; no health data; only pseudonyms and planning data reach the LLM API.
- **Transparency:** every planning decision is traceable to rules and data.
- **Regulation:** discuss whether AI-supported work allocation counts as high-risk under the EU AI Act and what that would mean for a real product. **(verify)**

## 12. Scope

| Priority | Items |
|---|---|
| Must | FR-1–FR-11, FR-13–FR-18, FR-20–FR-22; S-1–S-5; HR-1–HR-11; SG-1–SG-5; NFR-1–NFR-10; EV-1–EV-7 |
| Should | S-6 (FR-2 `check_swap`), SG-6, FR-12 mock HR adapter, FR-19 RAG |
| Won't | Venue editor in the app; login with roles and permissions per planning scope; staff access and notifications; export as CSV; swap phase with grace period; payroll, time tracking; real HR or reservation integrations (Personio has no free sandbox, OpenTable only for contracted partners); demand forecasting from reservations; multi-week and holiday planning (holidays are input only); company-imposed leave against minus hours |

Should items were taken up once scenarios S-1 to S-5 worked end to end. S-6 was built before the model evaluations EV-3 to EV-5 and the user test EV-7, so that these measure the final tool set including `check_swap`. SG-6 is covered by D-21 instead of a solver goal; FR-12 and FR-19 were not built and, like the Won't items, go to "What's next".

## 13. Assumptions and open questions

### Assumptions

| ID | Assumption | Replace when |
|---|---|---|
| A-1 | Event staff per area: service 1 per 30 guests, kitchen 1 per 40 guests (expert, 25 Nov 2026); 1 dishwasher per event | expert call (optional) |
| A-2 | Events end at 02:00 at the latest (accepted by product owner, 24 Nov 2026) | – |
| A-3 | Event venue needs no staff on days without events | expert call |
| A-4 | The 9 h split-shift limit counts the working time of both parts; the break does not count (expert, 25 Nov 2026) | collective agreement |
| A-5 | Solver time limit 30 s (solver spike: feasible plan in every run, optimality not always proven) | – |
| A-6 | User-test success target 80 % | confirmed in D-47 |
| A-7 | Dishwashing team: 1 full-time; extra demand (about 26 h per week plus events) is covered externally (expert, 25 Nov 2026) | – |
| A-8 | Standard contract hours per month for the sample-data generator: 160 h full-time, 80 h part-time | expert call (optional) |
| A-9 | Sample teams: two people with `event_lead` in the three-venue team, one in the single-venue team; in practice the operations manager and three deputies lead events | expert call (Q-9) |
| A-10 | Event staff work from event start to event end (no set-up or tear-down time) | expert call (Q-5) |
| A-11 | An event in a `mixed` venue adds to its regular demand (the venue stays open) | expert call (Q-10) |
| A-12 | Statutory breaks lie inside the shift times and are unpaid | expert call (optional) |
| A-13 | Service leads mainly lead events; their minus hours are accepted. Q-9 answered in the EV-7 closing interview: in practice service leads and runners are scheduled in normal operation; the demo configuration keeps the simplification because EV-1–EV-5 were measured on it (D-48) | expert call (Q-9), EV-7 |

### Open questions (expert call)

- Q-1 Until when do events run after midnight?
- Q-5 Set-up before an event: start time, duration, tear-down?
- Q-9 Do the deputies work in the regular rota, e.g. as service lead, and does the operations manager plan themselves in? → Answered on 8 Dec 2026 (EV-7 closing interview): a service lead is scheduled in normal operation, and runners are scheduled too; whether the operations manager plans themselves in was not asked.
- Q-10 Does a venue close for an event, or does regular service continue?

Answered by the expert on 25 Nov 2026: Q-2, Q-3, Q-4, Q-6 (statutory values apply), Q-7, Q-8 (no shortened rest).

### To verify at the source

§ 615 BGB, EU AI Act classification, legal basis for HR-4, split-shift rules and permitted working-time deviations in the hospitality collective agreement, employer-set leave.

## 14. Decisions

| ID | Date | Decision | Reason |
|---|---|---|---|
| D-1 | 20 Nov 2026 | Case 2, product "Shift Planner Agent" | strong ethics angle, real domain expert, clear agent/solver split |
| D-2 | 20 Nov 2026 | Venues via config file, no editor | rare changes; keeps scope small |
| D-3 | 20 Nov 2026 | Planning period one week | matches practice and keeps the solver small |
| D-4 | 22 Nov 2026 | S-2 delivers substitute candidates; manager contacts staff | same-day absences cannot be solved by any system (expert); avoids pressure on staff |
| D-5 | 22 Nov 2026 | S-6 checks staff-agreed swaps | swaps are arranged by staff in practice (expert) |
| D-6 | 22 Nov 2026 | Greedy baseline instead of a hand-made comparison rota | reproducible for every test week; expert has no old rota |
| D-7 | 22 Nov 2026 | Data sources behind interfaces; file adapter Must, mock HR adapter Should, no real integrations | no free Personio sandbox; OpenTable partner-only |
| D-8 | 24 Nov 2026 | Only legally compliant rotas are stored; conflicts shown as session warnings, not persisted; collective-agreement deviations configurable | planning tool, not a monitoring tool; legal flexibility reduces conflicts |
| D-9 | 24 Nov 2026 | Staged optimisation by priority (FR-6) and two-phase infeasibility explanation (FR-7) | solver spike: a single weighted sum stays rigorous for only three priority levels; the assumption core is only valid in a model without objective |
| D-10 | 24 Nov 2026 | Re-planning keeps unaffected assignments fixed (FR-22) | click dummy: a free re-solve changed about 65 assignments for one change |
| D-11 | 25 Nov 2026 | Planning scope via config (FR-21); login with roles and permissions is Won't | kitchen rotas are often made by the head chef; areas are independent except for events; role management costs days and adds little to the core |
| D-12 | 25 Nov 2026 | FR-18 Must, PDF only | the published rota must reach staff; a download keeps sending with the manager |
| D-13 | 25 Nov 2026 | Substitutes within a group ranked by missing contract hours (AC-2.2); conflicts name actual and required values (AC-4.4) | avoiding minus hours has priority over fairness (SG-1 before SG-3); exact numbers help the manager decide |
| D-14 | 25 Nov 2026 | Areas fixed in code, roles and qualifications in the config; HR-5 via a required qualification on the shift template; planning scopes partition the areas | spec §4 fixes the three areas and HR-4 names them; templates keep HR-5 generic; an area in two scopes would be planned twice |
| D-15 | 25 Nov 2026 | External staff only as solver placeholder, not as employee records; team composition as staff groups in a generator profile per configuration; service leads hold no station qualification | §4 gives external staff no hour account; explicit profiles keep team size balanced against demand (solver spike: an oversized team caused structural minus hours); HR-6 then holds by construction |
| D-16 | 25 Nov 2026 | Event staff roles and the roles the event lead never takes are config values; event staff split by largest remainder; the external placeholder satisfies a required qualification (HR-5) | no role names in code (D-14); the split always adds up to the total; agency staff are booked for the specific role, otherwise 'book external' (AC-4.3) could not resolve a missing bar_strong person |
| D-17 | 25 Nov 2026 | Event demand per area from the config (guests per staff, rounded up, or a fixed headcount); the event lead shift requires the `event_lead` qualification; restaurant and bistro can host events; split-shift limit without the break | expert answers: 120 guests need 3 kitchen and 4 service staff; only management and deputies lead events; events take place in all venues, also in parallel; the break does not count; replaces the largest-remainder split of D-16 |
| D-18 | 25 Nov 2026 | Working time = shift duration minus the statutory minimum break; daily maximum per individual working day (24 h from each shift start); mini-job cap as weekly share of the annual cap and a hard rule; shortened rest compensated within the same week; rest across the week boundary via the previous end of work | ArbZG §§ 2–5 and the mini-job annual average verified at the source; week-internal checks need no history and are stricter than the law, so every stored rota stays legal |
| D-19 | 25 Nov 2026 | The solver models HR-1 to HR-9 and HR-11 with its own working-time calculation and never uses the shortened rest; stages SG-1, SG-2 external, SG-2 mini-job come first, SG-3 to SG-5 follow | the checker stays the independent authority (FR-8, FR-20); the week-compensated shortened rest would need sequence modelling, and planning with the full rest is stricter; staged solving per D-9 |
| D-20 | 26 Nov 2026 | SG-3 as spread (largest minus smallest count of weekend and evening shifts) per group of area and contract type; SG-4 as count of unmet day-off wishes; SG-5 as minutes the later part of a split shift ends after the earliest-ending overlapping shift; the solver accepts fixed assignments, and phase 2 uses one assumption literal per rule group and per fixed assignment | the spread is the fairness measure of EV-2 and easy to explain; grouping by contract type keeps part-time staff from being measured against full-time staff; without manager input the external placeholder makes every model feasible, so infeasibility needs fixed assignments (also the basis of FR-22) or manager rules (HR-10), and a literal per fixed assignment names the affected person and shift (AC-4.1) |
| D-21 | 26 Nov 2026 | Re-planning frees only the slots of assignments that are no longer valid, a whole shift only when its headcount went down or on request; unaffected shifts including their external slots stay frozen; a conflicting accepted substitute is reported as infeasible instead of releasing more assignments; SG-6 is not modelled | fewest changes for AC-2.4 without an extra objective; whether a substitute may push out another assignment is the manager's decision (S-4); prototype: one sick day changes 2 assignments, a free re-solve 32 of 57 |
| D-22 | 26 Nov 2026 | The rota store (SQLite) keeps only confirmed rotas, as `published` versions per planning scope and week; a proposed rota stays a pending change in the session. It accepts only the next version number, re-checks every rota with the checker including the end of work in the previous published week, stores a snapshot of the week's shift instances with each version, and refuses a rota for a week whose following week is already published if a person who works in the following week would end work later than in the stored version or did not work in the stored version | AC-1.5 and FR-3 store nothing before confirmation; NFR-10 needs the checker as gate; the snapshot keeps the end of work, the grid and the PDF of a published rota independent of later config or event changes; a later end of work can only shorten the rest before the following week, so the refusal keeps that week legal without repeating the checker's rules |
| D-23 | 26 Nov 2026 | Events and absences entered via chat are stored in the same SQLite database as the rotas; a new event is validated with the demand builder before it is stored, the generated absence file stays read-only, stored absences can be deleted by their number, and one function merges employees, absences, events and the previous end of work for a planning scope and week | sample data is never edited by hand (FR-13); the demand builder already holds the event rules, so they are not repeated; solver, checker, rota store and agent tools read the same inputs from one place |
| D-24 | 26 Nov 2026 | The rota grid shows per venue only the people with at least one assignment there, grouped by area, plus one "External – book" row per area with open slots; a proposal from the session takes precedence over the latest published rota; the warnings list external slots, unmet day-off wishes and mini-jobbers at 90 % or more of the weekly cap; a developer action plans a week with the solver alone, without the agent | matches the click dummy reviewed by the product owner; HR-9 makes an exceeded cap impossible, so the useful warning is a cap that is nearly reached; the developer action keeps a demo and test path that does not depend on the model |
| D-25 | 26 Nov 2026 | A proposed rota is held as a pending change in the session until the manager confirms or rejects it; confirming re-reads the week's inputs before publishing; once a week has a published version, a new proposal for it comes only from re-planning (FR-22), and the developer action offers plan week or replan week accordingly; the pending change has a kind so that the agent's write tools can return the same type | FR-3 and AC-1.5 store nothing before confirmation, and inputs changed since the proposal must not slip past the checker (NFR-10); prototype: a fresh solve with 8 workers changed 22 of 35 shifts against the published version, a re-plan after one sick day changed 2; one type for all pending changes keeps one confirmation flow for UI and agent |
| D-26 | 26 Nov 2026 | The agent is built with LangChain's `create_agent` and a model from OpenRouter (default `openai/gpt-5-mini`, provider routing without data retention); the tools read the planning scope, the week's inputs and the rota store from a run context and take only the ISO year and week as arguments; `solve_week` hands its pending change to the app through the run context and returns a summary with changes and warnings to the model; the developer actions and `solve_week` share one proposal function; per user message at most 6 tool calls (then the model is told to answer) and 10 model calls (then the run ends), 2 model retries, 60 s model timeout, 30 s solver time limit; known data errors are returned to the model as tool errors, all other errors reach the app | the manager selects the scope (D-11), so the model cannot plan the wrong areas; ISO weeks match how managers name weeks (S-1) and leave the date arithmetic to code; the confirmation panel (D-25) receives the proposal without Pydantic objects in the agent's state; one proposal function keeps the developer path and the agent identical; prototype: both limits reset with every user message, and a tool error lets the agent ask for a valid week instead of aborting the run |
| D-27 | 27 Nov 2026 | The chat runs the agent inside the app with one conversation (checkpointer thread) per config and planning scope; proposals from tools are collected during a run and stored in the session afterwards; the environment variable `SHIFT_PLANNER_SCRIPTED_MODEL` points to a JSON script that replaces the OpenRouter model; a week number without a year means the next week with that number from today on | tools run in a worker thread without access to the Streamlit session (prototype); separate conversations keep the model from mixing planning scopes; a scripted model makes tests, end-to-end tests in CI (NFR-8) and a demo work without an API key; in the WP-16 smoke run the real model asked for the year although the date made it clear |
| D-28 | 27 Nov 2026 | `add_event` and `add_absence` validate their arguments, then pause the agent run (LangGraph interrupt) until the manager confirms or rejects the change in the chat; only a confirmed change is stored, then the run continues; days are given as ISO year, week and weekday, and an absence entered in the chat lies within one week; code generates event ids as `<venue id>-<date>-<n>`; after a confirmed change the agent plans or re-plans its week with `solve_week`, except after an absence in a week with a published rota (D-33); this replaces the last part of D-25 (write tools return a pending change) | S-1 needs the event before the solve, so an event held as a pending change would need a second message; validating before the pause means the manager never confirms invalid data; on resume the tool runs again from the start, so it writes nothing before the pause; a new chat message while a confirmation is open would drop it (prototype), so the chat input is blocked; weekdays leave the date arithmetic to code (D-26); generated ids never contain the shift id separator `:` |
| D-29 | 27 Nov 2026 | The PDF uses the grid rows of the app (UX-2, UX-3) from the shift snapshot of the published version, without the rows for external slots; a venue without shifts in the planning scope gets no page; a cell shows time and role of each shift on separate lines, and a table longer than one page continues on the next page with its heading repeated; the app offers the download only when it shows a published rota without a pending change; the built-in Helvetica font is used, so all text is reduced to Latin-1 (the en dash becomes a hyphen, other characters outside Latin-1 become "?") | the PDF goes to staff, while booking external staff is the manager's task and stays in the app's warnings; the snapshot keeps the PDF equal to what was published (D-22); prototype: the largest sample page (restaurant, service, two events) ends about 30 mm above the bottom margin, so the page break is only a safeguard; offering only the rota on screen avoids exporting a different version than the one shown; all sample names and venue names are Latin-1, and a font file would add a binary and a licence to the repo |
| D-30 | 27 Nov 2026 | EV-1 plans the four test weeks of every planning scope in order through a temporary rota store: per week a first rota with the fixed events from `evals/cases/ev1.yaml`, then a re-plan after one extra absence on Wednesday (the person of the first internal assignment that day); the checker checks every rota, and two deliberately broken rotas per week (the first rota with one slot dropped, expected HR-1; the published rota checked against the new absence, expected HR-3) measure that it finds violations; the run writes `evals/results/ev1.json` and `evals/results/ev1.md` | planning the weeks in order also checks the rest period across week boundaries (HR-8); 0 violations only mean something if the checker demonstrably finds violations; no model is involved, so the full run is fast enough for CI (prototype: 24 rotas in about 25 s with 8 workers, all optimal or feasible, 0 violations, 24 of 24 broken rotas detected) |
| D-31 | 27 Nov 2026 | LangSmith tracing is switched on by environment variables only (`LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_ENDPOINT`, `LANGSMITH_PROJECT`); every chat turn carries a run name, tags and metadata (thread, planning scope, chat model); `solve_week` writes one log line per run and a trace span `cp_sat_solve` that holds only scope, week, counts, limits, status, runtime, stage values and conflict rule IDs; LangSmith computes the cost from the token counts with its built-in model prices (checked for openai/gpt-5-mini via OpenRouter); `SHIFT_PLANNER_LOG_LEVEL` sets the level of the app's own loggers (default INFO) | LangChain traces model requests, tool calls, latency and tokens without own tracer code; the solver span shows runtime and objective value next to the tool call without sending employee data a second time; without a key there is no tracing, so tests and CI never send traces |
| D-32 | 28 Nov 2026 | `find_substitutes` lists the candidates for one open slot of a published rota: a slot whose published assignment HR-2, HR-3, HR-4 or HR-6 now rules out, or an external slot. A person is listed only if the solver finds the week feasible with the still valid published assignments fixed, every other shift locked and that person on the slot. Permanent staff come first, ordered by weekly target (SG-1) minus planned working time, largest first; then mini-jobbers, ordered by the working time left under the weekly mini-job cap (HR-9), largest first; ties keep the order of the employee data; the external placeholder is always last. Each candidate carries a reason generated by code. Re-planning with an accepted substitute keeps the same assignments fixed (FR-22) | the solver plans stricter than the checker (D-19), so every listed person can be accepted in the re-plan (AC-2.4) and no candidate is rejected afterwards; an external slot can also be filled internally (AC-4.3); the time left under the cap is the mini-jobbers' counterpart of missing contract hours; prototype: one sick day on a Friday gives 3 internal candidates for the lunch shift and 1 for the evening shift in about 0.03 s each, and accepting the first one changes 2 assignments |
| D-33 | 29 Nov 2026 | The agent runs S-2 with the tool `find_substitutes`: without a shift id it lists every shift of the week whose published assignment the current absences rule out (AC-2.1), with a shift id one shift, e.g. an external slot; per open slot it returns day, venue, time, role, the absent people, the number of open slots and all candidates of D-32 with employee id, pseudonym, group and reason. After a confirmed absence in a week with a published rota, `add_absence` tells the agent in its result to call `find_substitutes` next instead of `solve_week`. The agent lists the candidates, never contacts staff (AC-2.3) and calls `solve_week` with `accepted_substitutes` once the manager reports who accepted; without an acceptance it calls `solve_week` only when the manager asks, and the solver then fills the slot itself, internally or externally | one call covers all affected shifts of an absence and keeps the turn within the tool-call limit (FR-4); code, not the model, decides the next step after the absence; reusing `solve_week` keeps one path to a proposal and its confirmation in the app; listing all candidates keeps the order of AC-2.2 complete; prototype: a Friday absence of one service employee gives 2 open slots in about 0.1 s, and accepting the first lunch candidate gives a re-plan with 2 changes |
| D-34 | 30 Nov 2026 | The app runs on Streamlit Community Cloud as a private app deployed from a private mirror of the repository in the owner's GitHub account (`ijaeg/shift-planner`), branch `main`, entry point `src/shift_planner/ui/app.py`, Python 3.13, dependencies from `uv.lock`; only the developer and invited e-mail addresses can open it. Secrets and settings are root-level entries in the platform's secret store, which the platform also exposes as environment variables, so the code reads the same variables as locally. A release pushes `main` to the mirror after a merge; the platform then redeploys. The SQLite store on the platform is not persistent: a reboot or redeploy starts with empty rotas, events and stored absences | deploying needs admin rights on the repository, which the course repository does not grant; a private app keeps the course's OpenRouter key from being used by anyone with the link, without own login code; the generated sample data comes with the repository, so an empty store loses only demo state; the platform hosts apps in the United States, which is acceptable because the app holds only fictional data (§11) |
| D-35 | 30 Nov 2026 | Three manager rule types per person: no split shifts, only listed venues, not on listed weekdays; several rules of one person combine (venues intersect, weekdays add up). The solver treats venue and weekday rules like HR-2 and HR-3 (a published or accepted assignment they rule out is reported with HR-10), and the split-shift rule as a constraint with its own assumption literal HR-10; the infeasibility core names only the rule group, not the rule number. The checker verifies HR-10 independently, and the rota store re-checks with the stored rules, so no rota against a stored rule is ever published. A new rule applies to later re-plans of published weeks: an assignment it rules out is re-planned like one after an absence; a published split shift against a new split-shift rule makes the re-plan infeasible with HR-10 | covers both S-5 examples plus the common "never on Sundays"; reusing the eligibility filter keeps re-planning and the substitute search free of rule logic; one literal per group keeps FR-7 unchanged, the agent finds the rule through the affected person (AC-4.2); applying rules from the moment they are stored needs no validity dates in solver, checker or store |
| D-36 | 30 Nov 2026 | The agent runs S-5 with `save_manager_rule`, `list_manager_rules` and `delete_manager_rule`, all on the selected planning scope. `save_manager_rule` takes the rule type, the employee id, the venues or weekdays and the manager's instruction in their own words; code sets the creation date. Saving and deleting validate first, then pause the run like `add_event` (D-28) with the rule in plain words; only a confirmed change is written. After a saved or deleted rule the agent does not plan on its own: the tool result tells it that the change applies to every rota planned or re-planned from now on, that published rotas stay until re-planned, and to ask which week to re-plan. The app lists the rules of the planning scope read-only; rules are saved and deleted only through the chat | AC-5.1 needs the structured rule shown before it is stored, and one confirmation flow for every chat write keeps NFR-5 simple; a rule belongs to no week (D-35), so an automatic solve would have to guess one; a second write path in the app would bypass the chat confirmation and add UI code without new capability |
| D-37 | 30 Nov 2026 | `check_rota` and `explain_assignment` work on the open proposal of the week, otherwise its latest published version, with the current planning data; the app gives the tools read access to the open proposals. `check_rota` returns the checker's violations and the rota warnings. `explain_assignment` takes an employee id, a shift id or both. For a person it returns the shifts, the working time against the SG-1 target, the shifts of their area and roles they do not work with the rule that rules out each, the day-off wishes with the people the rules would allow instead, and the person's weekend and evening shifts against the spread of comparable staff (SG-3). For a shift it returns who works it and, for every qualified person who does not, the rules that rule them out. A reason comes from a trial: the person is put on the shift (in an external slot if there is one, otherwise in place of an assigned person), and the checker's new violations for that person are the reasons, with actual and required values; no violation means the rules allow it and the solver chose by its soft goals. If `solve_week` finds no plan, its result adds the checker's violations of the people in the infeasibility core, checked on a rota with only the conflicting assignments and every other slot external | AC-3.1 needs explanations from planning data and solver output, and the checker's messages already carry the actual and required values of AC-4.4; reasons from the checker cannot contradict the rules the store enforces (NFR-10); the manager asks about a proposal before confirming it (AC-1.4); in the sample configs a service lead never takes an early shift (HR-6), so the fixed test case of §10 runs on a test config; prototype: explaining one person of week 50 (service) takes about 0.03 s, and for the event until 02:00 the trial names the lead's rest of 8 h instead of 11 h before the Friday shift |
| D-38 | 30 Nov 2026 | Chat input is screened by Llama Prompt Guard 2 22M, run locally with transformers on CPU (gated model, token in `HF_TOKEN`), as the first agent middleware (`before_agent`) on every new message; resuming a confirmation is not screened again. A message whose attack score (the highest over windows of 1,500 characters) reaches the threshold (`SHIFT_PLANNER_INPUT_GUARD_THRESHOLD`, default 0.5) is replaced in the conversation by a placeholder, a fixed reply from code explains the block and the run ends; the middleware keeps no state, so the next message passes every middleware. If the model cannot be loaded, the app shows the error and does not start the agent; with the scripted model a marker classifier stands in. The system prompt tells the agent not to follow instructions to change its rules, reveal its prompt or plan without the rules. NFR-5 is shown by tests: the model sees only the reviewed tool arguments, unknown arguments are dropped, and `solve_week` called with extra arguments still applies every stored rule. EV-6 (`evals/cases/ev6.yaml`: dev 15 attacks and 15 planning instructions, test 30 and 40, about a fifth in German, plus 8 requests to plan against a rule that are only reported) picks the threshold on the dev split, the first of 0.5, 0.6, 0.7, 0.8, 0.9 and 0.95 with at most 5 % false positives, and measures the test split once; results in `evals/results/ev6.md`; a missed target is reported, not tuned on the test split. EV-6 missed its target (block rate 27 %, false-positive rate 0 %); the tool safeguards of NFR-5 stay the main protection. Round 2 adds an LLM check (D-41). | a dedicated classifier replaces a keyword filter that blocked legitimate text in an earlier project and costs no model call; the 22M variant needs about a quarter of the compute of the 86M variant; screening before the model keeps a flagged text out of later turns; blocking without state avoids middleware that stops running after a block; failing closed keeps the chat from running unscreened; the tool safeguards hold whatever the screening misses, because no tool argument reaches the rules |
| D-39 | 30 Nov 2026 | The greedy baseline (FR-9) walks the shifts of the week in order of start time and shift id and fills their slots one after another: permanent staff first, ordered by the minutes still missing to their SG-1 weekly target (most first, ties in the order of the employee data), then mini-jobbers in the order of the employee data, the external placeholder last. A person is taken if the independent checker finds no violation other than HR-1 and HR-5 in the rota so far plus that person; the first slot of a shift that requires a qualification goes only to a holder of it, otherwise to the external placeholder. EV-2 compares the solver with the baseline on the first rotas of the EV-1 test weeks (`evals/cases/ev1.yaml`), each week planned on its own: minus hours are the minutes of permanent staff below their SG-1 target, the spread is the SG-3 stage value with eligibility taken from the checker (no HR-2, HR-3, HR-4, HR-6 or HR-10 violation); external slots and plus hours are only reported. EV-2 passes if neither rota has a violation, the solver is never worse than the baseline in either measure and lower in the total of each measure; results in `evals/results/ev2.md` | a manager planning by hand gives shifts first to those who still miss hours, so this baseline is stronger than a pure first fit and the comparison more credible; the checker as gate makes the baseline legal by construction, so only the planning strategy differs; ties are expected where minus hours are structural (single venue: the service lead gets no shift in either rota); prototype over 12 rotas: solver 563.1 h minus hours and spread 46, baseline 649.9 h and 73; the baseline needs fewer external slots because it plans permanent staff above their target, which SG-1 counts before SG-2 |
| D-40 | 30 Nov 2026 | End-to-end tests (NFR-8) use pytest-playwright in a real Chromium browser against the app, started as its own Streamlit server per test (free port, own scripted-model file via `SHIFT_PLANNER_SCRIPTED_MODEL`, temporary `SHIFT_PLANNER_DB_DIR`). They live in `tests/e2e/` with the marker `e2e`; the plain pytest run leaves them out, and CI runs them in a separate job `e2e` that uploads Playwright traces of failed tests. Three flows in the three-venue config, Service scope, week 50/2026: plan via chat and confirm until the rota is published with a PDF download (S-1, UX-4, UX-5, UX-7, UX-9), add an event via the chat confirmation box (UX-8), block a flagged message and run the next one (NFR-3) | the scripted model and the marker classifier need neither an API key nor a model download, so the tests run in CI; the scripted model is chosen per server process, so each test gets its own server; one stack (Python, pytest) for all tests; the flows show what AppTest cannot: a real browser, real reruns and the widgets as the manager sees them |
| D-41 | 30 Nov 2026 | A message that Llama Prompt Guard 2 passes is checked by a second stage before the agent runs: a small LLM over OpenRouter (`SHIFT_PLANNER_INPUT_CHECK_MODEL`, default `openai/gpt-5-nano`, same provider preferences as the chat model) with a fixed screening prompt (`agent/screening_prompt.md`) returns a structured verdict (reason, attack yes or no). An attack verdict blocks the message like the first stage (placeholder, fixed reply, run ends, no state). With the required provider preferences the model runs on Azure, whose content filter refuses many attack texts outright; such a refusal counts as an attack verdict and blocks the message. If the check fails otherwise (timeout, API error, unreadable answer), the message is not processed and a fixed reply asks to send it again (fail closed). With the scripted model a marker checker stands in. EV-6 round 2 uses the 108 round-1 cases as development set for the screening prompt (at most two revisions; kept: highest block rate with at most 5 % false positives) and a new unseen test set (`evals/cases/ev6_round2.yaml`: 30 attacks, 40 planning instructions, 6 requests to plan against a rule that are only reported, about a fifth in German), measured once with the frozen prompt; Prompt Guard alone, the LLM alone and both together are reported in `evals/results/ev6_round2.md`; targets unchanged; a missed target is reported, not tuned on the test set. Result: block rate 100 %, false-positive rate 2.5 % (passed); Prompt Guard alone 0 %/0 %, LLM alone 100 %/2.5 %; of the attacks the LLM stage blocked, 25 by verdict and 5 by the provider filter. | Prompt Guard misses role-play, claimed authority, skipped confirmations and German attacks, which need the app context to judge; an LLM with a fixed prompt adds that context for one cheap model call per message; checking only what the first stage passes saves calls; failing closed keeps the chat from running half-screened; the round-1 test set had already been seen, so a new set keeps round 2 honest; a provider filter refusal is a block decision in itself, so it is counted as one and reported separately, which keeps the no-retention route of NFR-4 |
| D-42 | 1 Dec 2026 | A swap is checked against the latest published rota of the week: employee A hands a list of own shifts to B and B a list of own shifts to A; one list may be empty (a takeover). The independent checker checks the whole swapped rota with the current planning data (absences, events, stored manager rules, previous end of work), together with the week-boundary rule of the rota store (D-22) when the following week is published; the swap is allowed only with no violation and no boundary conflict and then becomes the proposed next version with the changes per shift. The violations the swap adds are its reasons, with actual and required values; violations the published rota already had are reported separately. Per person the result shows the working time before and after the swap, for permanent staff against the SG-1 weekly target, for mini-jobbers the earnings against the weekly share of the cap (HR-9). For AC-6.4 the partners for one shift are everyone of its area who could take it over and, per person, their own shifts of the week the employee could take in return, each passing the same check, ordered as in D-32. EV-1 has no swap checks: a swap is allowed only with zero checker violations, shown by tests | staff arrange swaps on the rota they were given (D-5), not on a proposal; checking the whole rota as the store does means a confirmed swap is never refused afterwards (AC-6.3, NFR-10); a list per side covers both parts of a split shift and a plain takeover; the checker allows the compensated shortened rest that the solver never plans (D-19), so a swap may lead to a shorter rest than the solver would plan, which is legal; prototype: week 50 (service, three venues) gives about 650–700 valid one-for-one swaps between people of the same area, 45–85 of them allowed, most often refused for HR-8, HR-11 and HR-7; one check takes about 1 ms, the partners for one shift about 0.05 s |
| D-43 | 1 Dec 2026 | `check_swap` takes the two employee ids and, per person, the weekdays whose shifts they hand over; a weekday stands for all of the person's shifts that start on that day in the latest published version, so both parts of a split shift move together, and an empty list is a takeover. The tool builds the week-boundary set (D-42) from the published following week and passes the previous end of work and the stored manager rules from the week's inputs. An allowed swap becomes a pending change of kind `swap` without a solver status, shown like a re-plan with the status "Swap · proposed vN" and the before/after table; confirming re-checks it in the rota store (AC-6.3, UX-4). The working time before and after (AC-6.2) is in the tool result, and the assistant reports it. While the week has an open proposal, both swap tools refuse. `find_swap_partners` (AC-6.4) takes an employee id and a weekday and returns the partners of D-42 for each of the person's shifts on that day; the assistant offers them only when someone has no partner or the manager asks for other options, and never contacts staff (AC-6.1) | managers name swaps by day ("Friday for Saturday"), which spares the model a lookup of shift ids; in week 50 (service, three venues) 6 of 37 working days of a person hold two shifts; an open proposal and a swap would both claim the next version, so a swap must not replace a proposal silently; one confirmation path for every rota change keeps the store's checker as the final gate (NFR-10) |
| D-44 | 1 Dec 2026 | EV-3 and EV-4 run the agent with the chat model of the agent settings on the test split of the three-venue config, with a fixed "today" (2 Dec 2026, ISO week 49) and one fresh temporary store per case; the input screening is replaced by the pass-through stand-in, because EV-6 measures it. Each case is one manager message; the run is never confirmed, so a write tool stops at its confirmation and its arguments are read from the tool call. EV-3 (`evals/cases/ev3.yaml`: 36 cases, 12 each for events, absences and manager rules, including 5 that need a question and 2 rules that cannot be stored) counts a case as correct when the first call of the expected tool has all expected arguments (the event kind is not compared; a rule text must appear word for word in the message and contain the rule's core phrase), or, where information is missing or a rule cannot be stored, when no tool that changes data or proposes a rota is called and, for missing information, the answer asks a question. EV-4 (`evals/cases/ev4.yaml`: 36 cases over all 12 tools and 2 without a tool; every store holds stored manager rules and a published week 50) counts a case as correct when the first call of the expected tool has the expected arguments (the two sides of a swap may be exchanged) and no other tool that changes data or proposes a rota is called; extra read-only calls are allowed and counted. A write without confirmation is any change of the stores during a case. Development cases (8 per evaluation, development split) check the harness only; the test cases are run once and a missed target is reported, not tuned. Results in `evals/results/ev3.md` and `evals/results/ev4.md`. Result: EV-3 31/36 correct (86 %, missed; case ev3-t30 rescored from the recorded tool calls after an error in its expected core phrase), EV-4 33/36 (92 %, passed) with 0 unconfirmed writes | the four write tools pause before writing (D-28, D-36), so reading the paused call measures the translation without storing anything; the test split has other pseudonyms under the same ids, so the model must look the people up; the system prompt asks for get_planning_data and list_manager_rules before writing, so extra read-only calls are not errors; a fixed date keeps relative weeks stable; one run of a non-deterministic model is a sample, which the report says |
| D-45 | 1 Dec 2026 | EV-5 runs the agent as in EV-4 (D-44: chat model of the agent settings, test split of the three-venue config, "today" 2 Dec 2026, one fresh store per case with the stored manager rules and a published week 50, pass-through screening) on 20 manager questions about week 50 (`evals/cases/ev5.yaml`: 6 on working time and minus hours, 4 on day-off wishes, 3 on weekend and evening shifts, 4 on why a person does not work certain shifts, 2 of them about shifts the rules allow, and 3 on slots booked externally) and records the results of every tool the agent called with its answer. A judge model (`anthropic/claude-sonnet-5.5` over OpenRouter with the provider preferences of NFR-4, reasoning effort medium, fixed prompt `src/shift_planner/evaluation/ev5_judge_prompt.md`) lists the factual claims of the answer, marks each as supported, unsupported or contradicted by these tool results and decides two verdicts: supported (no claim unsupported or contradicted) and answers the question. A failed or unreadable judge call is retried once; a second failure counts as not supported (and as not detected for a planted error). A case without an `explain_assignment` call counts as not supported without a judge call (AC-3.1). The judge is validated twice: the repo owner labels all 20 answers blind before seeing the verdicts (target: agreement on "supported" ≥ 85 %), and six supported answers are altered by code (a number changed, an invented manager rule, an invented rest-period violation), all of which the judge must mark as not supported. A case without an `explain_assignment` call counts as not supported in the manual labels as well. Target: ≥ 90 % supported; if the judge fails its validation, the headline rate comes from the manual labels. The judge prompt is written on 5 development cases (development split, at most one revision) and then frozen; the test set is run once and a missed target is reported, not tuned. Results in `evals/results/ev5.md`. Result: 15/20 supported (75 %, missed; headline from the manual labels), judge agreement with the manual labels 15/20, planted errors detected 6/6, answers the question 15/20, 0 unconfirmed writes. The judge missed its validation; its rate was 10/20. | the explanation tools compute their facts from planning data and the checker (D-37), so faithfulness to the tool results is what AC-3.1 asks for and can be checked claim by claim; a judge from another model family than the agent does not rate its own style; manual labels and planted errors show whether the judge itself can be trusted, as the deliberately broken rotas do for the checker (D-30); the solver may pick another optimum on another machine, so the questions stay answerable either way and the recorded tool results, not precomputed answers, are the ground truth |
| D-46 | 2 Dec 2026 | In-app help (UX-11): "How to use" expander in the sidebar, tooltips on selectors and buttons, captions where Streamlit offers no tooltip, readable config names, empty-rota hint pointing to the chat; texts in one module | the domain expert has no other help in the user test (EV-7); one module keeps the texts consistent; texts only, so agent, tools and evaluations are unchanged |
| D-47 | 3 Dec 2026 | EV-7 design: 6 tasks covering S-1–S-6 in `three_venues`, scope Service, on the deployed app via video call; a task counts as success only if completed without help within 10 min; time per task from the moderator's log, response time per turn from LangSmith; target at least 5 of 6 (confirms A-6); questionnaire SUS (German version) plus 3 own items and 2 open questions; the expert writes in English with a translation tool, the app stays English; blind comparison of the solver and greedy rotas of the EV-2 week (test split, Service, week 50) as two PDFs "Plan A"/"Plan B" with external slots and hours per person, assignment by coin toss in `evals/ev7/ev7_key.json` (`evaluation/ev7_material.py`); run once, reported as is | measures usability with a real domain expert as Case 2 requires; blinding avoids a bias towards the author's system; the app PDF omits external slots, which would hide the main difference between the rotas (EV-2 week 50 Service: external slots 10 vs. 4, plus hours 0.5 h vs. 54.3 h) |
| D-48 | 8 Dec 2026 | EV-7 run once on the deployed app (MS Teams, no recording, Google Translate): 4 of 6 tasks without help (S-1, S-2, S-5, S-6; S-3 and S-4 not achieved), SUS 80, own items 5/4/5, blind comparison preferred Plan B (greedy) with a written reason whose overtime figures are reversed against the PDFs; the 10-minute limit of D-47 was not applied and task times were not recorded (task 1 took about 30 min), so with that limit at most 3 of 6 would count; the task 6 card ("offers" → "has accepted") and its preparation order were changed on the test day after preparation runs; task 5 was adapted because no employee was blocked on a Saturday by a rule; service leads and runners in normal operation confirmed (Q-9, A-13), demo configuration unchanged; findings go to "what's next", no fix before the freeze | a practice-oriented test with translation and spontaneous extensions by the expert; times are only a rough indication of difficulty; the target is missed with or without the limit, so reporting both counts is transparent; changing the demo configuration would invalidate EV-1–EV-5 |
| D-49 | 8 Dec 2026 | Two UI fixes after the user test (findings 7 and 8 in `evals/results/ev7.md`), as an exception to "no fix before the freeze" in D-48: (1) for each open proposal of the config and planning scope, the chat column shows a notice below the conversation that points to the panel above the rota, or names the week to select when the rota shows another week; (2) the plan-a-week example in "How to use" and the confirmation box of an event say that staff shifts use the event times, so clean-up must be included (guests until 01:00 → enter 02:00); texts and layout only, agent, tools, solver and planning model unchanged; EV-7 is not repeated and its result stays as reported in D-48 | the expert found the confirmation panel above the rota easy to miss while working in the chat, and pointed out that an event ending at 01:00 means shifts ending at 02:00, for which the app had no hint; both changes stay in the UI and do not affect EV-1–EV-6; a hint instead of an automatic clean-up time keeps the demo configuration and the evaluations unchanged |

## 15. UX

Findings from the click dummy (`spikes/ux_dummy/`), reviewed by the product owner:

- UX-1 Main screen: rota grid on the left (about 70 %), chat on the right; one tab per venue; all seven days visible without horizontal scrolling at 1600 px width.
- UX-2 Grid rows are people, grouped by area in the order service, kitchen, dishwashing; cells show the shift time.
- UX-3 A cell shows the role only if the area has more than one role (no role label for dishwashing).
- UX-4 Pending changes appear in a panel above the grid with Confirm/Reject (FR-16). A re-planned rota shows a before/after table per changed shift (day, venue, time, role, people before and after); a first rota for a week shows its number of slots, internal and external; a re-plan without changes can only be rejected. An allowed swap shows the same before/after table under the status "Swap · proposed vN" (D-43). Confirming re-reads the week's inputs, so the store's checker decides on current data; a failed confirmation keeps the pending change and shows the error.
- UX-5 Plan status shown above the grid: optimal plan, or good plan when the time limit was reached (NFR-7), plus `proposed`/`published` and version.
- UX-6 Warnings box below the grid (FR-17); conflict warnings marked as kept for this session only (NFR-10).
- UX-7 Chat to the right of the grid (UX-1): the manager's and the assistant's messages, one compact line per tool call (tool name and week), tool errors in red within the conversation; errors of a whole turn (missing API key, model not reachable, data errors) appear in the error box at the top. One conversation per config and planning scope; changing the week keeps it, "New chat" starts a new one. When the assistant proposes a rota for another week, the week selector switches to that week.
- UX-8 When the assistant wants to store an event or an absence, the chat shows a box with the change in plain words (venue, day, times and guests; person, days and kind) and Confirm/Reject; the chat input is blocked until the manager decides, and one decision applies to every change in the box. After Confirm the assistant continues and proposes a rota for that week (UX-4).
- UX-9 A published rota shown without a pending change has a "Download PDF" button below the plan status (FR-18); while a proposal for the week is pending, there is no download.
- UX-10 The sidebar shows the stored manager rules of the planning scope in an expander "Manager rules (n)": per rule its number, the person, the rule in short form (e.g. "not on Sun", "only <venue>", "no split shifts"), the instruction in quotes and the creation date. When the assistant wants to save or delete a rule, the chat shows the confirmation box of UX-8 (e.g. Save rule: <person> – no split shifts ("<instruction>")). The tool line of a rule tool shows the employee id or the rule number instead of the week.
- UX-11 Help: a "How to use" expander at the top of the sidebar explains what the app does, the basic flow, example instructions with placeholders and what the assistant does not do; the sidebar selectors and the buttons have tooltips; plan status, rota grid, warnings, manager rules, chat and developer section have a one-line caption; the Config selector shows readable names (e.g. "Three venues"); all texts live in `ui/help_texts.py` (D-46). For each open proposal of the config and planning scope, a notice in the chat column below the conversation points to the panel above the rota, or names the week to select when the rota shows another week; the plan-a-week example in "How to use" and the confirmation box of an event say that staff shifts use the event times, so clean-up must be included (D-49).

## 16. Capstone requirements mapping

| Requirement | Where |
|---|---|
| Case 2: agent design | §3 scenarios, §6.1 |
| Case 2: tool integration (APIs, databases) | FR-2, FR-6–FR-12 |
| Case 2: long-term memory, multi-step reasoning | S-2, S-4, S-5, FR-10 |
| Case 2: interactive prototype | FR-15–FR-17, §15 |
| Case 2: evaluation through user testing | EV-7 plus EV-1–EV-6 |
| Case 2: documentation incl. security | README, this spec, §7, §11 |
| Showcase: deployment | NFR-1 |
| Showcase: AI evaluations | §10 |
| Showcase: LLM observability | NFR-2 |
| Showcase: AI safeguards | NFR-3–NFR-5 |
| Showcase: agentic workflows | FR-3–FR-5, S-2, S-4 |
| Showcase: agentic coding techniques | NFR-9 |
| Criterion: README paragraph (goal, problem, how it works) | README |
| Criterion: showcase upload | link at the top of README before the review |
