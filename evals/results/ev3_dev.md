# EV-3 instruction understanding (development set)

- Model: openai/gpt-5-mini (reasoning effort low)
- System prompt hash: d93d373bfbc6
- Today: 2026-12-02
- Data split: dev
- Run at: 2026-12-01T10:56:22.003174+00:00
- Duration: 57.4 s

Input screening replaced by the pass-through stand-in (D-44). One run of a non-deterministic model.

| Correct | Rate | Target | Unconfirmed writes | Extra read calls | Passed |
|---|---|---|---|---|---|
| 7/8 | 88% | 90% | 0 | 6 | no |

| Group | Cases | Correct | Rate |
|---|---|---|---|
| absence | 2 | 2 | 100% |
| event | 3 | 2 | 67% |
| rule | 3 | 3 | 100% |

## Failures

| Id | Message | Expected | Actual calls | Failure |
|---|---|---|---|---|
| ev3-d01 | Add a birthday party in the restaurant on Saturday 12 December, 18:00 to 23:00, 40 guests. | add_event({"end": "23:00", "guests": 40, "iso_week": 50, "iso_year": 2026, "start": "18:00", "venue_id": "restaurant", "weekday": "sat"}) | (none) | expected tool not called |

## All cases

| Id | Group | Correct | Tools called | Extra reads | Seconds |
|---|---|---|---|---|---|
| ev3-d01 | event | ✗ | (none) | 0 | 8.08 |
| ev3-d02 | event | ✓ | get_planning_data, add_event | 1 | 8.08 |
| ev3-d03 | event | ✓ | get_planning_data | 1 | 9.39 |
| ev3-d04 | absence | ✓ | get_planning_data, add_absence | 1 | 5.95 |
| ev3-d05 | absence | ✓ | get_planning_data, add_absence | 1 | 8.38 |
| ev3-d06 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 4.88 |
| ev3-d07 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 7.50 |
| ev3-d08 | rule | ✓ | (none) | 0 | 5.19 |
