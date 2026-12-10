# Shift Planner Agent

**Showcase:** [Shift Planner on the Turing College Showcase](https://showcase.turingcollege.com/project/c6c7a599-8e37-4c41-a64d-989ec481e2d0)

Week after week, one operations manager plans the kitchen and service staff of several venues, e.g. a restaurant, a bistro and an event hall, by hand. Many rules apply at once: staffing per shift and role, qualifications, availability, events, split shifts, full-time, part-time and mini-job contracts and the German Working Hours Act. Every sick note reshuffles the puzzle, and permanent staff scheduled below their contract hours still cost money. The Shift Planner Agent lets the manager do this work in plain language: the manager says what has changed ("Saturday wedding at the event hall, 120 guests", "Noah V. is sick on Friday"), and the agent asks for missing details, plans or re-plans the week, finds substitutes, checks swaps and explains every assignment. The LLM only steers and explains; a constraint solver computes the rota, an independent checker verifies every rule, and nothing is stored until the manager confirms. The goal is less manual planning effort and fewer unused contract hours, without ever trusting the LLM with the rules. All data is fictional.

Further documents:

- [Functionality and security report](REPORT.md)
- [Product spec](PRODUCT_SPEC.md) (requirements, decisions D-1 to D-49)
- [Evaluation results](evals/results/)

![A proposed rota for week 50 with the chat](docs/images/proposal.png)

## What it does

| Scenario | Example instruction | What happens |
|---|---|---|
| S-1 Plan a week | "Plan week 51. Saturday wedding at the event hall, 120 guests." | The agent asks for missing details (event times), stores the event after confirmation and lets the solver compute a rota for all venues; slots nobody can fill legally are marked "External – book". |
| S-2 Absence | "Noah V. is sick on Friday." | The agent lists the affected shifts and rule-compliant substitutes in a fixed order; the manager calls them and reports who accepted; the agent re-plans with as few changes as possible. |
| S-3 Explain | "Why does Anna E. have minus hours?" | The answer is built only from the planning data and the solver result (`explain_assignment`). |
| S-4 Infeasible plan | an accepted substitute would break the rest period | The agent names the person, the rule and the actual versus required value and proposes legal ways out; no rota with a violation is ever produced. |
| S-5 Remember rules | "Lena P. does no split shifts." | The rule is shown, stored after confirmation and applied to every later plan. |
| S-6 Check a swap | "Tom M. and Anna E. swap Friday for Saturday." | A deterministic check against all hard rules, with the effect on hour balances; optional swap partners. |

Every published rota can be downloaded as a PDF. A "How to use" section in the sidebar and tooltips explain the app.

## How it works

```mermaid
flowchart LR
    M[Operations manager] -->|chat| G[Input screening<br/>Prompt Guard 2 + LLM check]
    G --> A[Agent<br/>gpt-5-mini via OpenRouter<br/>LangChain]
    A -->|12 tools| T[Tools]
    T --> S[CP-SAT solver<br/>OR-Tools]
    T --> C[Independent checker]
    T --> D[(SQLite<br/>rotas, events,<br/>absences, rules)]
    S --> C
    C -->|0 violations| P[Proposal]
    P -->|Confirm| D
```

- **Agent** (`src/shift_planner/agent/`): a LangChain agent with a system prompt and 12 tools: `get_planning_data`, `solve_week`, `add_event`, `add_absence`, `find_substitutes`, `explain_assignment`, `check_rota`, `save_manager_rule`, `list_manager_rules`, `delete_manager_rule`, `check_swap`, `find_swap_partners`. It never decides rule compliance itself.
- **Solver** (`solver/`): OR-Tools CP-SAT plans one week for all venues and one planning scope (Service or Kitchen). Hard rules (staffing per shift and role, qualifications, availability, split-shift limits, German Working Hours Act with daily maximum, rest period and breaks, mini-job earnings cap, stored manager rules) are constraints; soft goals are optimised in priority order: few minus hours for permanent staff, then permanent staff before mini-jobbers before external staff, a fair spread of weekend and evening shifts, staff wishes, and split shifts finishing first in the evening. If a fixed assignment makes the week infeasible, it reports the conflicting rules.
- **Checker** (`checker/`): verifies every rota again against all hard rules and the stored manager rules. It imports no solver code (enforced by a test); both share only the domain model and the shift demand calculation. The store refuses any rota with a violation.
- **Data** (`data/`, `config/`): two venue configurations (`three_venues`, `single_venue`) in YAML, generated staff data with separate development and test splits.
- **UI** (`ui/`): Streamlit with a rota grid per venue, plan status, warnings, the stored manager rules, the chat and a developer section.

## Data

All names, venues and staff are fictional. A generator (`src/shift_planner/data/generator.py`) builds the teams from profiles in `data/profiles/` with fixed seeds, separately for development and test data (`data/generated/<config>/<dev|test>/`); CI checks that the committed files match the generator. The staffing figures, opening hours and rules come from a domain expert, a former operations manager of three real venues, and are anonymised. The service team of `three_venues` has 14 people (full-time, part-time and mini-job contracts); external agency staff are the last resort. Only pseudonyms and planning data are sent to the model; sick notes are stored as "unavailable" without a reason.

## Configuration and extension points

The prototype runs on fictional data, but it is built to be adapted to a real business:

- **Venues are configuration, not code.** Venues, opening hours, shift templates with headcounts, areas, roles, qualifications and the labour-law values (e.g. the 11 h rest period) live in YAML files under `config/` and are validated by a schema. The app offers every YAML file in that folder in the sidebar, so a new business layout needs no code change, only matching staff data.
- **Data sources are adapters.** Staff, absences and events reach the planning core through three interfaces (`EmployeeSource`, `AbsenceSource`, `EventSource` in `src/shift_planner/data/sources/`); the core never knows where the data comes from. Real staff data in the same JSON format works as it is. Connecting an HR system such as Personio means writing one adapter per interface and wiring it in `ui/app.py`.
- **Event bookings** from a booking or reservation system would enter through the same `EventSource` interface. Today the app reads one event source (the events entered in the chat); merging a second one is a small change. Regular table reservations are a different matter: daily staffing comes from the shift templates, so using reservations would need a demand forecast.

## Agentic workflow

- **Human oversight:** every write waits for the manager. New events, absences and manager rules are shown in a confirmation box in the chat (LangGraph interrupt) and stored only after Confirm; a proposed rota, re-plan or swap appears as a pending change above the grid with Confirm/Reject. The agent never contacts staff.
- **Saved state:** published rotas (with versions), events, absences and manager rules live in SQLite under `data/store/`; the chat history is kept per session.
- **Multi-step tasks:** after a confirmed event the agent plans the week; after an absence in a published week it searches substitutes first and re-plans only once someone accepted; after a stored rule it asks which week to re-plan.
- **Limits and retries:** at most 6 tool calls and 10 model calls per message, 2 retries and a 60 s timeout per model call, 30 s solver time limit (all set via `SHIFT_PLANNER_*` variables, see `src/shift_planner/agent/settings.py`). Tool and model errors stay visible in the app.

## Evaluations

Development and test sets are kept apart; each test run happens once, and the handling of the result is fixed before the run. Detailed results are in `evals/results/`.

| ID | What | Target | Result | Status |
|---|---|---|---|---|
| EV-1 | Rule compliance: 24 rotas (plans and re-plans, both configurations, test weeks) and deliberately broken rotas | 0 violations, 100 % detected | 0 violations, 24/24 detected | passed |
| EV-2 | Plan quality: solver vs. greedy baseline, 12 rotas | never worse per rota, better in total | minus hours 563.1 h vs. 649.9 h, weekend/evening spread 46 vs. 73, never worse | passed |
| EV-3 | Instruction understanding: 36 messages into events, absences, rules | ≥ 90 % | 31/36 (86 %) | missed |
| EV-4 | Tool use: 36 messages over all tools | ≥ 90 %, 0 unconfirmed writes | 33/36 (92 %), 0 | passed |
| EV-5 | Explanations: 20 questions, every claim supported by the tool results (LLM-as-a-judge, checked against manual labels and 6 planted errors) | ≥ 90 % | 15/20 (75 %) from the manual labels; judge not valid (15/20 agreement, 6/6 planted errors found) | missed |
| EV-6 | Input screening, round 1: Prompt Guard only | block rate ≥ 90 %, false positives ≤ 5 % | 8/30 (27 %), 0/40 | failed |
| EV-6 | Input screening, round 2: Prompt Guard + LLM check, new test set | as above | 30/30 (100 %), 1/40 (2.5 %) | passed |
| EV-7 | User test with the domain expert: 6 tasks, questionnaire (SUS), blind comparison solver vs. baseline rota | ≥ 5 of 6 tasks without help | 4/6 without help (with the 10-min limit of D-47 at most 3/6, see D-48); SUS 80; plan comparison: preferred the baseline plan (the written reason reverses the two plans' overtime figures) | missed |

EV-1 and EV-2 run in CI as part of the test suite. EV-3 to EV-6 need API keys and run locally; CI runs their development cases with a scripted model to test harness and scoring.

### Running the evaluations

EV-3 and EV-4 (instruction understanding, tool use) need `OPENROUTER_API_KEY`:

```bash
uv run python -m shift_planner.evaluation.agent_evals --eval ev3 --set dev
uv run python -m shift_planner.evaluation.agent_evals --eval ev3 --set test
uv run python -m shift_planner.evaluation.agent_evals --eval ev4 --set dev
uv run python -m shift_planner.evaluation.agent_evals --eval ev4 --set test
```

EV-5 (explanations; judge model `anthropic/claude-sonnet-5.5`) needs `OPENROUTER_API_KEY`:

```bash
uv run python -m shift_planner.evaluation.explanation_evals --set dev
uv run python -m shift_planner.evaluation.explanation_evals --set test
uv run python -m shift_planner.evaluation.explanation_evals --finalize
# only after a proven harness or case error:
uv run python -m shift_planner.evaluation.explanation_evals --rejudge --set test
```

EV-6 round 1 needs `HF_TOKEN`; round 2 needs `HF_TOKEN` and `OPENROUTER_API_KEY`:

```bash
uv run python -m shift_planner.evaluation.safeguards
uv run python -m shift_planner.evaluation.safeguards_round2 --set dev
uv run python -m shift_planner.evaluation.safeguards_round2 --set test
```

EV-7 material: two neutral PDFs of the same week planned by the solver and by the greedy baseline; the assignment to "Plan A" and "Plan B" is stored in `evals/ev7/ev7_key.json`:

```bash
uv run python -m shift_planner.evaluation.ev7_material --plan-a solver
```

## Safeguards

- **Input screening:** every new chat message is scored by Llama Prompt Guard 2 22M before the agent sees it. A message with an attack score at or above `SHIFT_PLANNER_INPUT_GUARD_THRESHOLD` (default 0.5) is replaced in the chat by a placeholder and answered with a fixed reply; the next message runs normally. What the classifier passes goes to a second stage: a small model over OpenRouter (`SHIFT_PLANNER_INPUT_CHECK_MODEL`, default `openai/gpt-5-nano`) judges it with a fixed prompt, and an attack verdict blocks it the same way; a refusal by the provider's own content filter counts as a block too. The check fails closed: if it cannot judge the message, the message is not processed and a fixed reply asks to send it again.
- **Tools:** every write waits for the manager's confirmation, tool arguments are validated, and no tool argument can switch off a rule: the solver always applies the labour-law profile and the stored manager rules.
- **Data:** fictional data only; only pseudonyms and planning data reach the model; OpenRouter requests ask for providers without data retention (`zdr`, `data_collection: deny`).
- **Access:** the deployed app is private (see Deployment).

More in the [report](REPORT.md).

## Observability

- **LangSmith tracing:** with `LANGSMITH_TRACING=true` every agent run is traced: model requests, tool calls, latency, tokens and cost, plus the solver run as its own step (`cp_sat_solve`). The project uses the EU endpoint.
- **Logging:** the app's loggers (`SHIFT_PLANNER_LOG_LEVEL`, default `INFO`) write one line per solver run with scope, week, status, runtime, objective values per stage, number of fixed assignments and conflicting rules.
- **In the app:** the developer section shows the screening stages, the blocking threshold and the agent limits.

## Deployment

**Where it runs.** Streamlit Community Cloud, as a private app deployed from a private mirror of this repository, [ijaeg/shift-planner](https://github.com/ijaeg/shift-planner) (branch `main`, main file `src/shift_planner/ui/app.py`, Python 3.13, dependencies from `uv.lock`). The mirror exists because deploying needs admin rights on the repository. Only the developer and invited e-mail addresses can open the app; viewers sign in with Google or a one-time e-mail link. The platform hosts apps in the United States; the app holds only fictional data.

**Configuration and secrets.** Secrets and settings are root-level entries in the app's secret store (App settings → Secrets). The platform also exposes them as environment variables, so the code reads the same variables as locally. No secret is committed: `.env` and `.streamlit/secrets.toml` are gitignored.

```toml
OPENROUTER_API_KEY = "..."
HF_TOKEN = "..."
LANGSMITH_TRACING = "true"
LANGSMITH_API_KEY = "..."
LANGSMITH_ENDPOINT = "https://eu.api.smith.langchain.com"
LANGSMITH_PROJECT = "shift-planner"
SHIFT_PLANNER_LOG_LEVEL = "INFO"
SHIFT_PLANNER_SOLVER_NUM_WORKERS = "2"
```

The platform gives an app at most 2 CPU cores, so the solver uses 2 workers there instead of the default 8.

**Releasing updates.** Changes reach `main` of this repository through pull requests with green CI. A release pushes `main` to the mirror; the platform then redeploys the app by itself:

```bash
git remote add mirror https://github.com/ijaeg/shift-planner.git  # once
git push mirror main
```

**Handling failures.** Build and runtime errors appear in the app's log ("Manage app"). Configuration, model and HTTP errors are shown in the app and stay visible after reruns. A stuck app or one over the platform's resource limits is rebooted from the workspace. The SQLite store on the platform is not persistent: after a reboot or redeploy, published rotas, events, stored absences and manager rules are empty, while the generated sample data comes with the repository.

## Setup and checks

Requirements: Python 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/TuringCollegeSubmissions/ijager-AE.CAP.AFA.1.1.git
cd ijager-AE.CAP.AFA.1.1
uv sync --locked
```

Copy `.env.example` to `.env`, fill in `OPENROUTER_API_KEY` and `HF_TOKEN` (and the LangSmith key if you want tracing), then export the variables in the shell that starts the app. `HF_TOKEN` is a Hugging Face read token of an account with access to the gated model [meta-llama/Llama-Prompt-Guard-2-22M](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-22M); the app downloads the model (about 280 MB) with the first chat message.

```bash
cp .env.example .env
# edit .env, then:
set -a; source .env; set +a
```

Start the app:

```bash
uv run streamlit run src/shift_planner/ui/app.py
```

The app stores its data in SQLite files under `data/store/`; set `SHIFT_PLANNER_DB_DIR` to use another folder.

Run the same checks as CI (the tests need no API key):

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest
```

The end-to-end tests drive the app in a real Chromium browser with a scripted model, so they need no API key either. The plain `pytest` run leaves them out; CI runs them in a separate job:

```bash
uv run playwright install chromium   # once
uv run pytest -m e2e --no-cov
```

## How it was built

The project was built spec-first with coding agents.

- **Spec as single source of truth:** `PRODUCT_SPEC.md` holds scenarios, acceptance criteria, rules and requirements; every design decision is logged with date and reason (D-1 to D-49).
- **`AGENTS.md`:** eight invariants for every coding agent, e.g. "the LLM never decides rule compliance", "no write without confirmation", "only fictional data", "never commit autonomously"; `CLAUDE.md` imports it.
- **Work packages:** the implementation ran in 39 small work packages (at most about 4 hours each). For each package the decisions were settled first, expected values were recomputed by script and, for core parts (solver, checker, agent loop, tools, UI), a reference implementation was prototyped; then Claude Code implemented the package on a feature branch from a precise prompt.
- **Verification:** Claude Code ran ruff, mypy, pytest with coverage and a smoke run against the real model; the diff was then reviewed against the prompt, the spec and the reference, UI changes against screenshots. Commits only after approval, merges only via pull request with green CI.
- **Tests:** 880 unit and integration tests plus 3 end-to-end browser tests; no skipped tests (`xfail(strict=True)` instead).

## Limitations and what's next

The scope was cut on purpose: the project concentrates on the AI engineering topics of the course (agent, tools, evaluations, safeguards, observability), uses no real staff data for privacy reasons, has no access to real HR or reservation systems and had a fixed time frame. What real use would still need (persistent hosted database, user accounts, data-protection agreements for real staff data, legal review of the open rule questions) is listed in the [report](REPORT.md).

- **Language:** the app and the agent work in English only; a German interface is the first step for real use.
- **Instruction understanding (EV-3):** the agent sometimes asks for the year when a date has none, and once picked the wrong weekday.
- **Explanations (EV-5):** the agent does not always call `explain_assignment` before answering, and the tool reports for a person only how many shifts each rule blocks, not which ones. Next: return the blocking rule per shift and require the tool call in the system prompt.
- **Ways out (S-4):** the system prompt lists fixed ways out (external staff, a second event lead, a later start the next day, AC-4.4), and the agent offers them without checking whether they apply, e.g. a second event lead who is absent. Next: offer only ways out that the tool results support.
- **Persistence in the cloud:** the SQLite store is lost on every reboot or redeploy; a hosted database would fix that.
- **Simplified demo business:** no service lead in normal operation, no runners or head chef in the plan; according to the domain expert, service leads and runners are scheduled in practice.
- **Not built (Should items):** an HR system adapter (mock API), RAG over labour-law texts and set-up shifts before events.
- **User test (EV-7):** the domain expert solved four of six tasks without help and rated usability at 80 (SUS); his benchmark is an hour of planning by hand. His main requests: change an open proposal step by step (e.g. one more person at lunch) and keep restorable draft variants; record one-off exceptions to availability; answer "why not?" with the solver's reason; balance hours over the month instead of the week. The agent also asked for internal shift IDs and, in some runs, did not apply an accepted substitute for an externally booked shift while reporting "no changes". Details in [`evals/results/ev7.md`](evals/results/ev7.md).
- **Fixed after the user test (D-49):** two findings were fixed in the UI before the freeze. A notice in the chat column now points to an open proposal in the panel above the rota, or names the week to select, because the expert found the panel easy to miss while working in the chat. The "How to use" example and the confirmation box of an event now say that staff shifts use the event times, so clean-up must be included (guests until 01:00 → enter 02:00); an automatic clean-up time is not built. The EV-7 result above was measured before these fixes and was not repeated.
