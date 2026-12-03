# AE.AFA.CAP.1

## Setup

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

The sidebar section "How to use" explains the app; the tooltips (?) next to the controls explain each one.

Run the same checks as CI (the tests need no API key):

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest
```

The end-to-end tests (NFR-8) drive the app in a real Chromium browser with the scripted model, so they need no API key either. The plain `pytest` run leaves them out; CI runs them in a separate job:

```bash
uv run playwright install chromium   # once
uv run pytest -m e2e --no-cov
```

## Safeguards

- **Input screening (NFR-3):** every new chat message is scored by Llama Prompt Guard 2 22M before the agent sees it. A message with an attack score at or above `SHIFT_PLANNER_INPUT_GUARD_THRESHOLD` (default 0.5) is replaced in the chat by a placeholder and answered with a fixed reply; the next message runs normally. What the classifier passes goes to a second stage: a small model over OpenRouter (`SHIFT_PLANNER_INPUT_CHECK_MODEL`, default `openai/gpt-5-nano`) judges it with a fixed prompt and an attack verdict blocks it the same way; a refusal by the provider's own content filter counts as such a block too. The check fails closed: if it cannot judge the message, the message is not processed and a fixed reply asks to send it again. The Developer expander shows both stages and the threshold.
- **Tools (NFR-5):** every write waits for the manager's confirmation, tool arguments are validated, and no tool argument can switch off a rule: the solver always applies the labour-law profile and the stored manager rules.
- **Evaluation (EV-6):** block rate and false-positive rate on `evals/cases/ev6.yaml`, written to `evals/results/ev6.md`. It needs `HF_TOKEN`:

```bash
uv run python -m shift_planner.evaluation.safeguards
```

  Round 2 measures both stages, on their own and together: the 108 round-1 cases as development set for the screening prompt, then the unseen test set `evals/cases/ev6_round2.yaml` once, written to `evals/results/ev6_round2_dev.md` and `evals/results/ev6_round2.md`. It needs `HF_TOKEN` and `OPENROUTER_API_KEY`:

```bash
uv run python -m shift_planner.evaluation.safeguards_round2 --set dev
uv run python -m shift_planner.evaluation.safeguards_round2 --set test
```

**Evaluation (EV-3, EV-4):** instruction understanding (36 messages translated into events, absences and manager rules) and tool use (36 messages over all tools), each run once on the test split of `three_venues` and written to `evals/results/ev3.md` and `evals/results/ev4.md`; eight development cases per evaluation check the harness. They need `OPENROUTER_API_KEY`:

```bash
uv run python -m shift_planner.evaluation.agent_evals --eval ev3 --set dev
uv run python -m shift_planner.evaluation.agent_evals --eval ev3 --set test
uv run python -m shift_planner.evaluation.agent_evals --eval ev4 --set dev
uv run python -m shift_planner.evaluation.agent_evals --eval ev4 --set test
```

**Evaluation (EV-5):** explanations – 20 questions about week 50, answered once by the agent on the test split of `three_venues`; a judge model (`anthropic/claude-sonnet-5.5`) checks every claim of an answer against the tool results of that case and is itself checked against blind manual labels and six planted errors; five development cases on the development split. Results in `evals/results/ev5.md`. It needs `OPENROUTER_API_KEY`:

```bash
uv run python -m shift_planner.evaluation.explanation_evals --set dev
uv run python -m shift_planner.evaluation.explanation_evals --set test
uv run python -m shift_planner.evaluation.explanation_evals --finalize
# only after a proven harness or case error:
uv run python -m shift_planner.evaluation.explanation_evals --rejudge --set test
```

**User-test material (EV-7):** two neutral PDFs of the same week (EV-2 week, Service) planned by the solver and by the greedy baseline, for a blind comparison by the domain expert; the assignment is stored in `evals/ev7/ev7_key.json`:

```bash
uv run python -m shift_planner.evaluation.ev7_material --plan-a solver
```

The app stores published rotas, the events and absences entered via chat and the manager rules in SQLite files under `data/store/`; set `SHIFT_PLANNER_DB_DIR` to use another folder. Agent and solver limits can be changed with the `SHIFT_PLANNER_*` variables listed in `src/shift_planner/agent/settings.py`.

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

**Handling failures.** Build and runtime errors appear in the app's log ("Manage app"). Configuration, model and HTTP errors are shown in the app and stay visible after reruns (NFR-6). A stuck app or one over the platform's resource limits is rebooted from the workspace. The SQLite store on the platform is not persistent: after a reboot or redeploy, published rotas, events, stored absences and manager rules are empty, while the generated sample data comes with the repository.
