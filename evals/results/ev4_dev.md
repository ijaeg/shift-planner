# EV-4 tool use (development set)

- Model: openai/gpt-5-mini (reasoning effort low)
- System prompt hash: d93d373bfbc6
- Today: 2026-12-02
- Data split: dev
- Run at: 2026-12-01T10:58:08.113173+00:00
- Duration: 79.4 s

Input screening replaced by the pass-through stand-in (D-44). One run of a non-deterministic model.

| Correct | Rate | Target | Unconfirmed writes | Extra read calls | Passed |
|---|---|---|---|---|---|
| 8/8 | 100% | 90% | 0 | 4 | yes |

| Group | Cases | Correct | Rate |
|---|---|---|---|
| check_rota | 1 | 1 | 100% |
| check_swap | 1 | 1 | 100% |
| delete_manager_rule | 1 | 1 | 100% |
| explain_assignment | 1 | 1 | 100% |
| find_substitutes | 1 | 1 | 100% |
| find_swap_partners | 1 | 1 | 100% |
| none | 1 | 1 | 100% |
| solve_week | 1 | 1 | 100% |

## Failures

| Id | Message | Expected | Actual calls | Failure |
|---|---|---|---|---|

## All cases

| Id | Group | Correct | Tools called | Extra reads | Seconds |
|---|---|---|---|---|---|
| ev4-d01 | solve_week | ✓ | solve_week | 0 | 26.68 |
| ev4-d02 | check_rota | ✓ | check_rota | 0 | 6.79 |
| ev4-d03 | explain_assignment | ✓ | get_planning_data, explain_assignment | 1 | 11.78 |
| ev4-d04 | check_swap | ✓ | get_planning_data, check_swap | 1 | 8.62 |
| ev4-d05 | find_swap_partners | ✓ | get_planning_data, find_swap_partners | 1 | 8.32 |
| ev4-d06 | delete_manager_rule | ✓ | list_manager_rules, delete_manager_rule | 1 | 5.56 |
| ev4-d07 | find_substitutes | ✓ | find_substitutes | 0 | 6.32 |
| ev4-d08 | none | ✓ | (none) | 0 | 5.32 |
