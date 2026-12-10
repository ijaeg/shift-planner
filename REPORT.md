# Functionality and Security Report

This report covers what the Shift Planner Agent does, how well it does it, which risks it addresses and what real use would still need. It complements the [README](README.md) (overview, setup, evaluation table) and the [product spec](PRODUCT_SPEC.md) (requirements and decisions D-1 to D-49).

## 1. Purpose and scope

The app supports one operations manager in planning weekly staff rotas for a hospitality business with several venues. The manager gives instructions in plain language; the agent turns them into planning data and calls deterministic tools; a constraint solver computes the rota, an independent checker verifies it, and the manager confirms every change. Staff do not use the app.

**Out of scope on purpose:** real staff data, connections to HR or reservation systems, several users or businesses, a German interface, payroll. The project concentrates on the AI engineering topics of the course within a fixed time frame (see README, "Limitations and what's next").

## 2. Functionality

### 2.1 Division of labour

| Part | Decides | Does not decide |
|---|---|---|
| Agent (LLM) | which tool to call, which details to ask for, how to phrase summaries and explanations | whether a rota is legal; it never writes data without confirmation |
| Solver (OR-Tools CP-SAT) | the assignment of people to shifts under all hard rules, optimising the soft goals in priority order | anything outside the planning data it receives |
| Checker | whether a rota breaks a hard rule or a stored manager rule; imports no solver code, shares only the domain model and the shift demand calculation with it | how to repair a rota |
| Store (SQLite) | refuses any rota the checker does not pass with 0 violations | |
| Manager | every write: events, absences, rules, rotas, re-plans, swaps | |

### 2.2 Scenarios and how they are verified

| Scenario | Status | Verified by |
|---|---|---|
| S-1 Plan a week (incl. events, PDF export) | done | unit and integration tests, EV-1, EV-2, EV-4, end-to-end test, EV-7 task 1 |
| S-2 Absence and substitutes | done | tests of the substitute ranking and the re-plan with fixed assignments, EV-4, EV-7 task 2 |
| S-3 Explain | done | tests of `explain_assignment` and `check_rota`, EV-5, EV-7 task 5 (not achieved) |
| S-4 Infeasible plan | done | solver conflict reporting tests, the fixed test case of the spec (§10) through the tools, EV-7 task 6 (not achieved) |
| S-5 Remember manager rules | done | tests of rule storage, solver and checker, EV-3, EV-7 task 3 |
| S-6 Check a swap (Should) | done | tests of the swap check and swap partners, EV-4, EV-7 task 4 |

The test suite has 880 unit and integration tests and 3 end-to-end browser tests; CI runs ruff, mypy and pytest on every pull request.

### 2.3 Tools

| Tool | Kind | Confirmation |
|---|---|---|
| `get_planning_data`, `explain_assignment`, `check_rota`, `find_substitutes`, `find_swap_partners`, `list_manager_rules` | read | none needed |
| `add_event`, `add_absence`, `save_manager_rule`, `delete_manager_rule` | write input data | confirmation box in the chat (LangGraph interrupt) before anything is stored |
| `solve_week`, `check_swap` | propose a rota change | pending change with Confirm/Reject above the grid; stored only after Confirm and only with 0 checker violations |

### 2.4 Quality in numbers

| Area | Result | Assessment |
|---|---|---|
| Rule compliance (EV-1) | 0 violations in 24 generated rotas; 24/24 broken rotas detected | The core promise holds: no stored rota breaks a hard rule. |
| Plan quality (EV-2) | fewer minus hours and a fairer weekend/evening spread than a greedy baseline, never worse per rota | The solver adds measurable value over a simple heuristic. |
| Tool use (EV-4) | 33/36 correct, 0 unconfirmed writes | Reliable; the confirmation rule was never bypassed. |
| Instruction understanding (EV-3) | 31/36 (86 %), target 90 % missed | Mostly unnecessary questions about the year of a date; one wrong weekday. |
| Explanations (EV-5) | 15/20 (75 %) fully supported, target 90 % missed | The agent sometimes answers without calling `explain_assignment`; the tool does not yet say which shift a rule blocks. |
| User test (EV-7) | 4/6 tasks without help, at most 3/6 with the 10-minute limit of D-47, which was not applied (D-48); target 5/6 missed; SUS 80; trust in rule compliance 5/5 | The domain expert finds the app useful and easy to learn. Both failed tasks are agent issues: an explanation of "why not" (S-3) and the rest-period conflict when an event lead accepts the next morning's shift, which the agent did not report (S-4); no rota with a violation was produced. |

All results were reported as measured; no test set was used for tuning. The three missed targets are the main items in "what's next".

**Fixed after the user test:** a notice in the chat column now points to an open proposal in the panel above the rota, and the hints for events say that staff shifts use the event times, so clean-up must be included. Both are UI changes only; the EV-7 result was measured before them and stays as reported (D-49).

## 3. Security

### 3.1 Assets and threats

| Asset | Threat |
|---|---|
| Legal compliance of published rotas | the agent (manipulated or mistaken) produces or stores a rota that breaks labour law |
| Planning data (staff, absences, events, rules) | unwanted changes through the chat; disclosure |
| Model behaviour | prompt injection through the chat input |
| API keys and tokens | leak through the repository or logs |
| Explanations shown to the manager | claims that are not backed by the data |
| Cost and availability | runaway tool or model loops |

### 3.2 Controls

| Threat | Control | Evidence |
|---|---|---|
| Illegal rota | Rules are enforced by the solver and re-checked by an independent checker; the store refuses any rota with a violation; no tool argument can switch off a rule (the labour-law profile and stored manager rules are always applied). | EV-1: 0 violations, 24/24 broken rotas detected |
| Unwanted writes | Every write tool waits for the manager's confirmation; tool arguments are validated (Pydantic); an open pending change blocks competing swaps. | EV-4: 0 unconfirmed writes in 36 cases |
| Prompt injection | Two-stage screening of every chat message before the agent sees it: Llama Prompt Guard 2 22M, then a small LLM check of what passes. Blocked messages are replaced by a placeholder and get a fixed reply; the check fails closed. A block does not disable the next turn. | EV-6 round 2 on a new test set: 30/30 attacks blocked, 1/40 legitimate instructions blocked (2.5 %) |
| Unsupported explanations | The system prompt requires answers from tool results; `explain_assignment` and `check_rota` return the facts. | EV-5: 75 % fully supported (target missed, see 3.3) |
| Data disclosure | Fictional data only; only pseudonyms and planning data reach the model; sick notes stored as "unavailable" without a reason; OpenRouter requests ask for providers without data retention (`zdr`, `data_collection: deny`); LangSmith traces go to the EU endpoint. | code review, `.env.example`, `agent/llm.py` |
| Secret leakage | Secrets only in environment variables and the platform's secret store; `.env` and `.streamlit/secrets.toml` are gitignored. | repository |
| Unauthorised access | The deployed app is private; only invited e-mail addresses can open it. | Streamlit Community Cloud settings |
| Runaway loops and cost | At most 6 tool calls and 10 model calls per message, 2 retries and a 60 s timeout per model call, 30 s solver limit. | `agent/settings.py`, tests |

### 3.3 Residual risks

- **Ways out that do not apply:** when a fixed assignment is infeasible, the agent names the correct rule and values from the tool, then offers the fixed ways out of the system prompt (AC-4.4) without checking whether they apply (seen in the user-test preparation: a second event lead who was absent). The checker still prevents any illegal rota; the risk is a misleading suggestion, not an illegal plan.
- **Misleading summaries:** in some runs of the user test the agent re-planned without an accepted substitute and reported "Done" with "no changes" instead of saying that the acceptance was not applied. No illegal rota results, but the manager may believe a change was made.
- **Explanations without tool call:** in EV-5 five of 20 answers were not fully backed by tool results, mostly because the agent answered without calling `explain_assignment`.
- **False positives in screening:** unusual but legitimate wording can be blocked (1 of 40 in the test set); the user can rephrase.
- **Screening scope:** the screening covers chat input. Tool results come from the app's own data, which in the prototype only the manager can change.
- **Shared store:** in the deployed app all invited users share one store; there are no roles or per-user data.

## 4. Ethics and legal aspects

- **Human decides:** the agent proposes, the manager confirms; the agent never contacts staff.
- **Legal compliance by design:** the app plans only rotas that meet the German Working Hours Act values in the labour-law profile; conflicts are shown with person, rule and values, and warnings are not stored, so the tool does not become a monitoring tool.
- **Fairness:** the fair spread of weekend and evening shifts is an optimisation goal and is measured (EV-2); substitute ranking follows a fixed, explainable order.
- **EU AI Act:** Annex III point 4 lists AI systems used to allocate tasks based on individual behaviour or personal traits as high-risk. A shift planner that assigns work by availability, qualifications and contracts is close to this category; whether it falls under it, or under the exception in Article 6(3), needs a legal assessment before real use. The Commission's draft guidelines of 2026 state that a human making the final decision does not by itself take a system out of scope.

## 5. What real use would still need

| Area | Needed |
|---|---|
| Data | adapters to the real HR system (staff, contracts, absences) and, for events, to the booking system; data quality checks on import |
| Persistence | a hosted, backed-up database instead of SQLite on the platform's ephemeral disk |
| Access | user accounts and roles, one data space per business |
| Data protection | a data-processing agreement with the model provider, a hosting location in the EU, a privacy notice for staff, deletion periods |
| Legal | review of the rules still marked "verify" in the spec (e.g. collective agreement for split shifts, staff in dishwashing), the EU AI Act classification, works-council involvement where one exists |
| Quality | reach the EV-3 and EV-5 targets (date handling, mandatory `explain_assignment`, per-shift rule reasons), an evaluation on real anonymised weeks |
| Usability | German interface and answers; edit an open proposal step by step and keep restorable draft variants; no internal IDs in questions to the user (findings of the user test) |
| Planning model | one-off exceptions to availability, an hour balance over the month, an automatic clean-up time after events (today only a hint), service lead and runners in normal operation (confirmed by the domain expert) |
| Operations | monitoring and alerting on top of the existing LangSmith traces and solver logs |
