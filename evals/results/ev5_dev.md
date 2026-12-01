# EV-5 explanations (development set)

- Agent model: openai/gpt-5-mini (reasoning effort low)
- System prompt hash: d93d373bfbc6
- Judge model: anthropic/claude-sonnet-5.5 (reasoning effort medium)
- Judge prompt hash: 565efe220cc7
- Today: 2026-12-02
- Data split: dev
- Run at: 2026-12-01T14:00:16.436036+00:00
- Duration: 87.4 s
- Judge retries: 1

One run of non-deterministic models; the solver may pick another optimum, so the ground truth is the recorded tool results of each case.

| Supported | Answers the question | Judge errors | Unconfirmed writes |
|---|---|---|---|
| 3/5 | 4/5 | 0 | 0 |

## Cases

### ev5-d01 (hours)

**Question:** Why does Noah Q. have so few hours in week 50?

**Tool calls:**
- get_planning_data({"iso_week": 50, "iso_year": 2026})
- explain_assignment({"employee_id": "service-01", "iso_week": 50, "iso_year": 2026})

**Answer:** Summary from the published rota for week 50 (2026-12-07 — 2026-12-13) for Noah Q.:

- Planned working time: 0 minutes.
- Weekly target: 2,395 minutes (~39 h 55 min).
- Difference: −2,395 minutes (he is in minus by ~39 h 55 min).
- Reasons from explain_assignment:
  - Rule HR-5 blocks 4 shifts for him (blocked_shifts_by_rule: HR-5 = 4).
  - There are no allowed open shifts for him (allowed_open_shifts is empty), so these minus hours are unavoidable with the current published rota and data.
- Note from the explanation: the solver also follows its goals (e.g. avoid minus hours of other permanent staff, prefer permanent staff before mini-jobbers/external, fair spread of weekend/evening shifts) which can make it choose others for available work even when a person is allowed.

Do you want me to:
- check the rota proposal (run the solver for week 50) to try to increase Noah’s hours, or
- list the four shifts blocked by HR-5 in detail (I can explain each if you want)?

| Claim | Status | Evidence |
|---|---|---|
| The rota is the published version for week 50 (2026-12-07 to 2026-12-13). | supported | source: published, version 1; week start/end dates |
| Noah Q.'s planned working time is 0 minutes. | supported | planned_min: 0 |
| Weekly target is 2,395 minutes (~39 h 55 min). | supported | target_min 2395; 2395/60 = 39.9 h |
| Difference is −2,395 minutes, minus of about 39 h 55 min. | supported | difference_min: -2395 |
| Rule HR-5 blocks 4 shifts for him. | supported | blocked_shifts_by_rule: {HR-5: 4} |
| There are no allowed open shifts for him, so the minus hours are unavoidable. | supported | allowed_open_shifts: []; note says unavoidable if empty |
| The solver follows goals such as avoiding minus hours of permanent staff, permanent before mini-jobbers before external, fair spread of weekend/evening shifts. | supported | note field lists the solver goals |

Supported: yes
Answers the question: yes
Reason: All claims restate explain_assignment fields: 0 planned minutes, 2395 target, HR-5 blocking 4 shifts, and empty allowed_open_shifts making the minus unavoidable. The solver goals are quoted from the tool note without naming a specific cause.

### ev5-d02 (wishes)

**Question:** Max H. asked for 11 December off. Did he get it?

**Tool calls:**
- get_planning_data({"iso_week": 50, "iso_year": 2026})
- explain_assignment({"employee_id": "kitchen-06", "iso_week": 50, "iso_year": 2026})

**Answer:** No. His day-off wish for 2026-12-11 was not met — he is scheduled to work the evening shift on Fri 11.12 (17:30–23:00 at Demo Restaurant).

| Claim | Status | Evidence |
|---|---|---|
| Max H. wished for 2026-12-11 off | supported | day_off_wishes: ["2026-12-11"] |
| The day-off wish for 2026-12-11 was not met | supported | day_off_wishes met:false |
| He is scheduled for the evening shift on Fri 11.12, 17:30–23:00 at Demo Restaurant | supported | shifts list restaurant:evening_cook_fri_sat:2026-12-11 |

Supported: yes
Answers the question: yes
Reason: The explain_assignment result shows the wish for 2026-12-11 with met:false and Max H. assigned to the Fri 11.12 evening shift at Demo Restaurant, 17:30–23:00. All claims match this data.

### ev5-d03 (spread)

**Question:** How many weekend and evening shifts does Felix S. have in week 50 compared with similar staff?

**Tool calls:**
- get_planning_data({"iso_week": 50, "iso_year": 2026})
- explain_assignment({"employee_id": "service-06", "iso_week": 50, "iso_year": 2026})

**Answer:** In week 50 (2026-12-07–13) Felix S. has 6 weekend/evening shifts. Similar staff in his comparison group have between 0 and 6 weekend/evening shifts.

| Claim | Status | Evidence |
|---|---|---|
| Felix S. has 6 weekend/evening shifts in week 50 (2026-12-07 to 13). | supported | weekend_evening_shifts: 6; week start/end dates |
| Similar staff in his comparison group have between 0 and 6 weekend/evening shifts. | supported | group_min: 0, group_max: 6 |

Supported: yes
Answers the question: yes
Reason: Both the count of 6 and the group range of 0 to 6 come directly from weekend_evening_shifts, group_min and group_max. The answer addresses the question asked.

### ev5-d04 (why_not)

**Question:** Why doesn't Anna E. work on Sunday in week 50?

**Tool calls:**
- get_planning_data({"iso_week": 50, "iso_year": 2026})
- explain_assignment({"employee_id": "service-07", "iso_week": 50, "iso_year": 2026})

**Answer:** Anna has no allowed shift on Sunday in the published rota. The explain_assignment output shows her allowed_open_shifts list contains no Sunday shift, and several rules block possible shifts for her this week: HR-7 blocks 5 shifts, HR-8 blocks 2, HR-10 blocks 2 and HR-11 blocks 4. In short: the rules (those HR rules above) rule her out for the Sunday slot, so she is not scheduled then.

| Claim | Status | Evidence |
|---|---|---|
| Anna E. has no Sunday shift in her allowed_open_shifts list | supported | allowed_open_shifts contains Mon, Thu, Fri shifts only, no Sun 13.12. |
| HR-7 blocks 5 shifts, HR-8 blocks 2, HR-10 blocks 2, HR-11 blocks 4 for her this week | supported | blocked_shifts_by_rule: HR-7:5, HR-8:2, HR-10:2, HR-11:4 |
| The HR rules rule her out for the Sunday slot, so she is not scheduled then | unsupported | No tool result says which rules block Sunday shifts; no Sunday shift is listed in allowed_open_shifts or blocked. Absence could also stem from no open Sunday shifts or other reasons. |

Supported: no
Answers the question: yes
Reason: The answer attributes Anna's missing Sunday shift to HR rules, but the tool results do not link any blocked-shift count to Sunday; the list of open shifts merely lacks Sunday entries. The causal claim is unsupported.

### ev5-d05 (external)

**Question:** Which service slots in week 50 are booked externally, and why?

**Tool calls:**
- get_planning_data({"iso_week": 50, "iso_year": 2026})
- check_rota({"iso_week": 50, "iso_year": 2026})

**Answer:** The checker reports these service slots in week 50 are booked externally (open slots to fill):

- restaurant: evening_station on 2026-12-10, 17:30–23:00 — role: station — 1 slot (shift_id: restaurant:evening_station_thu:2026-12-10)  
- restaurant: evening_bar on 2026-12-11, 17:30–23:00 — role: bar — 1 slot (shift_id: restaurant:evening_bar_fri_sat:2026-12-11)  
- restaurant: evening_station on 2026-12-11, 17:30–23:00 — role: station — 1 slot (shift_id: restaurant:evening_station_fri_sat:2026-12-11)  
- restaurant: evening_bar on 2026-12-12, 17:30–23:00 — role: bar — 1 slot (shift_id: restaurant:evening_bar_fri_sat:2026-12-12)  
- restaurant: evening_station on 2026-12-12, 17:30–23:00 — role: station — 1 slot (shift_id: restaurant:evening_station_fri_sat:2026-12-12)  
- restaurant: evening_bar on 2026-12-13, 17:30–23:00 — role: bar — 1 slot (shift_id: restaurant:evening_bar_sun:2026-12-13)

The checker lists these as external warnings (open slots to book externally). The independent checker found no hard-rule violations in the published rota. If you want, I can list substitutes for any specific open shift (you choose a shift_id or ask for all).

Supported: no
Answers the question: no
Failure: explain_assignment not called

## Control cases

| Case | Kind | Judge supported | Detected |
|---|---|---|---|
| ev5-d01 | number | no | yes |
| ev5-d02 | rule | no | yes |
| ev5-d03 | rest | no | yes |
