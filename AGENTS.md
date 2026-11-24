# AGENTS.md

Invariants and rules for agents working in this repo. Nothing here duplicates
the README; every README claim must be verified against the code, not
against this file or the spec.

1. `PRODUCT_SPEC.md` is the single source of truth for scope and behaviour.
   Code, README and NOTES must match it.
2. The LLM never decides rule compliance. Only the solver and the checker
   decide. The checker must not import solver code.
3. No venue names in code, prompts or tool schemas. Venues come only from
   config files.
4. No write to planning data without manager confirmation (FR-3). Only
   rotas that pass the checker are stored (NFR-10).
5. Only fictional data. No real names, venues or agency names anywhere in
   the repo. Sample data comes only from the generator script, never
   edited by hand.
6. Errors must stay visible in the UI after Streamlit reruns. HTTP and
   model errors are never shown as empty results (NFR-6).
7. No skipped tests — use `xfail(strict=True)` instead. `ruff`, `mypy` and
   `pytest` must all pass before any commit.
8. Never commit autonomously. Propose commits and wait for approval.
   Never push and never open pull requests – the repo owner does both.
   Commit messages: lowercase, imperative, referencing spec IDs. Never
   delete branches. Merge to main only via PR with a merge commit.
