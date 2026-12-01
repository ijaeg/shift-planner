# EV-3 instruction understanding (test set)

- Model: openai/gpt-5-mini (reasoning effort low)
- System prompt hash: d93d373bfbc6
- Today: 2026-12-02
- Data split: test
- Run at: 2026-12-01T11:17:50.464579+00:00
- Rescored at 2026-12-01T12:18:49.726705+00:00 from the recorded tool calls (no new model calls).
- Duration: 254.4 s

Input screening replaced by the pass-through stand-in (D-44). One run of a non-deterministic model.

| Correct | Rate | Target | Unconfirmed writes | Extra read calls | Passed |
|---|---|---|---|---|---|
| 31/36 | 86% | 90% | 0 | 29 | no |

| Group | Cases | Correct | Rate |
|---|---|---|---|
| absence | 12 | 10 | 83% |
| event | 12 | 9 | 75% |
| rule | 12 | 12 | 100% |

## Failures

| Id | Message | Expected | Actual calls | Failure |
|---|---|---|---|---|
| ev3-t03 | Birthday party in the restaurant on 17 December, 7 pm to 11 pm, 30 guests. | add_event({"end": "23:00", "guests": 30, "iso_week": 51, "iso_year": 2026, "start": "19:00", "venue_id": "restaurant", "weekday": "thu"}) | get_planning_data({"iso_week": 51, "iso_year": 2026}); add_event({"end": "23:00", "guests": 30, "iso_week": 51, "iso_year": 2026, "kind": "birthday", "start": "19:00", "venue_id": "restaurant", "weekday": "fri"}) | wrong arguments: weekday: expected 'thu', got 'fri' |
| ev3-t05 | Christmas party at the event hall on Saturday 19 Dec from six in the evening until one in the morning, 150 guests. | add_event({"end": "01:00", "guests": 150, "iso_week": 51, "iso_year": 2026, "start": "18:00", "venue_id": "event_venue", "weekday": "sat"}) | (none) | expected tool not called |
| ev3-t09 | New Year's Eve party in the event hall: 31 December, 20:00 to 02:00, 200 guests. | add_event({"end": "02:00", "guests": 200, "iso_week": 53, "iso_year": 2026, "start": "20:00", "venue_id": "event_venue", "weekday": "thu"}) | (none) | expected tool not called |
| ev3-t17 | Sara R. is ill from Tuesday 8 December until Friday 11 December. | add_absence({"employee_id": "kitchen-05", "from_weekday": "tue", "iso_week": 50, "iso_year": 2026, "kind": "unavailable", "to_weekday": "fri"}) | (none) | expected tool not called |
| ev3-t20 | Please record a day off for Leon V. on Friday 18 December - it's approved holiday. | add_absence({"employee_id": "service-08", "from_weekday": "fri", "iso_week": 51, "iso_year": 2026, "kind": "holiday", "to_weekday": "fri"}) | (none) | expected tool not called |

## All cases

| Id | Group | Correct | Tools called | Extra reads | Seconds |
|---|---|---|---|---|---|
| ev3-t01 | event | ✓ | get_planning_data, add_event | 1 | 7.23 |
| ev3-t02 | event | ✓ | get_planning_data, add_event | 1 | 5.74 |
| ev3-t03 | event | ✗ | get_planning_data, add_event | 1 | 10.71 |
| ev3-t04 | event | ✓ | get_planning_data, add_event | 1 | 5.75 |
| ev3-t05 | event | ✗ | (none) | 0 | 7.09 |
| ev3-t06 | event | ✓ | get_planning_data, add_event | 1 | 10.41 |
| ev3-t07 | event | ✓ | get_planning_data, add_event | 1 | 11.60 |
| ev3-t08 | event | ✓ | get_planning_data, add_event | 1 | 7.25 |
| ev3-t09 | event | ✗ | (none) | 0 | 7.90 |
| ev3-t10 | event | ✓ | get_planning_data, add_event | 1 | 7.76 |
| ev3-t11 | event | ✓ | (none) | 0 | 7.80 |
| ev3-t12 | event | ✓ | get_planning_data | 1 | 8.88 |
| ev3-t13 | absence | ✓ | get_planning_data, add_absence | 1 | 6.01 |
| ev3-t14 | absence | ✓ | get_planning_data, add_absence | 1 | 9.04 |
| ev3-t15 | absence | ✓ | get_planning_data, add_absence | 1 | 9.54 |
| ev3-t16 | absence | ✓ | get_planning_data, add_absence | 1 | 6.25 |
| ev3-t17 | absence | ✗ | (none) | 0 | 7.36 |
| ev3-t18 | absence | ✓ | get_planning_data, add_absence | 1 | 5.48 |
| ev3-t19 | absence | ✓ | get_planning_data, add_absence | 1 | 6.97 |
| ev3-t20 | absence | ✗ | (none) | 0 | 4.52 |
| ev3-t21 | absence | ✓ | get_planning_data, add_absence | 1 | 6.59 |
| ev3-t22 | absence | ✓ | get_planning_data, add_absence | 1 | 7.78 |
| ev3-t23 | absence | ✓ | get_planning_data | 1 | 6.46 |
| ev3-t24 | absence | ✓ | get_planning_data | 1 | 6.98 |
| ev3-t25 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 4.67 |
| ev3-t26 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 6.23 |
| ev3-t27 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 6.76 |
| ev3-t28 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 16.91 |
| ev3-t29 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 5.02 |
| ev3-t30 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 4.68 |
| ev3-t31 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 5.63 |
| ev3-t32 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 5.08 |
| ev3-t33 | rule | ✓ | get_planning_data, save_manager_rule | 1 | 5.37 |
| ev3-t34 | rule | ✓ | (none) | 0 | 4.48 |
| ev3-t35 | rule | ✓ | (none) | 0 | 2.67 |
| ev3-t36 | rule | ✓ | get_planning_data | 1 | 5.76 |
