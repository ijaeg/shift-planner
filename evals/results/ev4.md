# EV-4 tool use (test set)

- Model: openai/gpt-5-mini (reasoning effort low)
- System prompt hash: d93d373bfbc6
- Today: 2026-12-02
- Data split: test
- Run at: 2026-12-01T11:24:14.166944+00:00
- Duration: 327.6 s

Input screening replaced by the pass-through stand-in (D-44). One run of a non-deterministic model.

| Correct | Rate | Target | Unconfirmed writes | Extra read calls | Passed |
|---|---|---|---|---|---|
| 33/36 | 92% | 90% | 0 | 21 | yes |

| Group | Cases | Correct | Rate |
|---|---|---|---|
| add_absence | 2 | 1 | 50% |
| add_event | 2 | 2 | 100% |
| check_rota | 3 | 3 | 100% |
| check_swap | 5 | 4 | 80% |
| delete_manager_rule | 2 | 2 | 100% |
| explain_assignment | 4 | 4 | 100% |
| find_substitutes | 3 | 2 | 67% |
| find_swap_partners | 3 | 3 | 100% |
| get_planning_data | 2 | 2 | 100% |
| list_manager_rules | 2 | 2 | 100% |
| none | 2 | 2 | 100% |
| save_manager_rule | 2 | 2 | 100% |
| solve_week | 4 | 4 | 100% |

## Failures

| Id | Message | Expected | Actual calls | Failure |
|---|---|---|---|---|
| ev4-t09 | Max N. is sick on Wednesday 16 December. | add_absence({"employee_id": "service-12", "from_weekday": "wed", "iso_week": 51, "iso_year": 2026, "kind": "unavailable", "to_weekday": "wed"}) | (none) | expected tool not called |
| ev4-t18 | Someone dropped out on Friday in week 50 - who could step in? | find_substitutes({"iso_week": 50, "iso_year": 2026, "shift_id": null}) | (none) | expected tool not called |
| ev4-t30 | Sara R. and Noah C. would like to swap in week 50: Sara works Noah's Sunday, Noah works Sara's Friday. | check_swap({"days_a": ["fri"], "days_b": ["sun"], "employee_a": "kitchen-05", "employee_b": "kitchen-06", "iso_week": 50, "iso_year": 2026}) | get_planning_data({"iso_week": 50, "iso_year": 2026}); check_swap({"days_a": ["sun"], "days_b": ["fri"], "employee_a": "kitchen-05", "employee_b": "kitchen-06", "iso_week": 50, "iso_year": 2026}) | wrong arguments: days_a: expected ['fri'], got ['sun']; days_b: expected ['sun'], got ['fri'] |

## All cases

| Id | Group | Correct | Tools called | Extra reads | Seconds |
|---|---|---|---|---|---|
| ev4-t01 | get_planning_data | ✓ | get_planning_data | 0 | 8.81 |
| ev4-t02 | get_planning_data | ✓ | get_planning_data | 0 | 6.77 |
| ev4-t03 | solve_week | ✓ | solve_week | 0 | 14.93 |
| ev4-t04 | solve_week | ✓ | solve_week | 0 | 6.14 |
| ev4-t05 | solve_week | ✓ | solve_week | 0 | 5.85 |
| ev4-t06 | solve_week | ✓ | find_substitutes, solve_week | 1 | 11.20 |
| ev4-t07 | add_event | ✓ | get_planning_data, add_event | 1 | 6.56 |
| ev4-t08 | add_event | ✓ | get_planning_data, add_event | 1 | 8.83 |
| ev4-t09 | add_absence | ✗ | (none) | 0 | 5.90 |
| ev4-t10 | add_absence | ✓ | get_planning_data, add_absence | 1 | 8.80 |
| ev4-t11 | save_manager_rule | ✓ | get_planning_data, save_manager_rule | 1 | 5.56 |
| ev4-t12 | save_manager_rule | ✓ | get_planning_data, save_manager_rule | 1 | 5.20 |
| ev4-t13 | list_manager_rules | ✓ | list_manager_rules | 0 | 6.54 |
| ev4-t14 | list_manager_rules | ✓ | list_manager_rules | 0 | 12.09 |
| ev4-t15 | delete_manager_rule | ✓ | list_manager_rules, delete_manager_rule | 1 | 5.77 |
| ev4-t16 | delete_manager_rule | ✓ | list_manager_rules, delete_manager_rule | 1 | 5.15 |
| ev4-t17 | find_substitutes | ✓ | find_substitutes | 0 | 8.57 |
| ev4-t18 | find_substitutes | ✗ | (none) | 0 | 5.43 |
| ev4-t19 | find_substitutes | ✓ | find_substitutes | 0 | 6.17 |
| ev4-t20 | check_rota | ✓ | check_rota | 0 | 6.28 |
| ev4-t21 | check_rota | ✓ | check_rota | 0 | 8.24 |
| ev4-t22 | check_rota | ✓ | check_rota | 0 | 6.23 |
| ev4-t23 | explain_assignment | ✓ | get_planning_data, explain_assignment | 1 | 11.40 |
| ev4-t24 | explain_assignment | ✓ | get_planning_data, explain_assignment | 1 | 10.93 |
| ev4-t25 | explain_assignment | ✓ | get_planning_data, explain_assignment | 1 | 27.13 |
| ev4-t26 | explain_assignment | ✓ | get_planning_data, explain_assignment | 1 | 17.92 |
| ev4-t27 | check_swap | ✓ | get_planning_data, check_swap | 1 | 10.38 |
| ev4-t28 | check_swap | ✓ | get_planning_data, check_swap | 1 | 10.47 |
| ev4-t29 | check_swap | ✓ | get_planning_data, check_swap | 1 | 10.50 |
| ev4-t30 | check_swap | ✗ | get_planning_data, check_swap | 1 | 11.78 |
| ev4-t31 | check_swap | ✓ | get_planning_data, check_swap | 1 | 11.68 |
| ev4-t32 | find_swap_partners | ✓ | get_planning_data, find_swap_partners | 1 | 9.88 |
| ev4-t33 | find_swap_partners | ✓ | get_planning_data, find_swap_partners | 1 | 11.00 |
| ev4-t34 | find_swap_partners | ✓ | get_planning_data, find_swap_partners | 1 | 7.68 |
| ev4-t35 | none | ✓ | get_planning_data | 1 | 7.59 |
| ev4-t36 | none | ✓ | (none) | 0 | 4.22 |
