# EV-7 User test with the domain expert

Run once on 8 December 2026, 10:00–12:45, as designed in D-47; deviations are recorded in D-48. Results are reported as they came; no rating was changed afterwards.

## Result

| Measure | Target | Result | Status |
|---|---|---|---|
| Tasks completed without help | ≥ 5 of 6 | 4 of 6 (with the 10-minute limit of D-47: at most 3 of 6) | missed |
| System Usability Scale (SUS) | – | 80 / 100 | – |
| Blind plan comparison | – | preferred Plan B (greedy baseline); both plans rated publishable | – |

## Setup

- **Participant:** one domain expert, a former operations manager of a restaurant, a bistro and an event venue; not involved in building the app. He reads and writes little English and used Google Translate (browser translation and pasting translated text into the chat).
- **Form:** video call (MS Teams) with screen sharing; the expert worked in his own browser on the deployed app (Streamlit Community Cloud, `main` = `1bbab2b`, model `openai/gpt-5-mini`), configuration "Three venues", scope "Service". The author moderated and took notes. No recording: the expert agreed, but the meeting tool required a paid account for recording.
- **Material:** the user guide (sent beforehand), six task cards, the questionnaire and the plan comparison sheet in a shared Google Drive folder; the two plans from `evals/ev7/plan_a.pdf` and `plan_b.pdf` (assignment in `evals/ev7/ev7_key.json`: Plan A = solver, Plan B = greedy baseline).
- **Counting rule:** D-47 counts a task as a success only if it is completed without help within 10 minutes. In this practice-oriented test the 10-minute limit was deliberately not applied and task times were not recorded, except for task 1 (about 30 minutes); no hint about the app was given in any task. The result therefore counts tasks completed without help (4 of 6); with the time limit at most 3 of 6 would count, because task 1 exceeded it and tasks 2–4 were not timed (D-48).

## Tasks

| # | Scenario | Success criterion | Outcome | Notes |
|---|---|---|---|---|
| 1 | S-1: plan week 51 with a wedding (event hall, Sat, 120 guests), publish, download the PDF | week published, wedding staffed, PDF downloaded | without help | about 30 min. The expert extended the task and tried to change the open proposal through the chat (e.g. an extra event or more staff at lunch), which caused confusion several times. The test lead rebooted the app once before anything was published because a rejected proposal seemed to affect the new one; this could not be confirmed or ruled out, and no step had to be repeated. The expert was reminded that the card also asks for the PDF (a reminder of the card, no help with the app). |
| 2 | S-2: a service employee is sick on Friday; the first suggested substitute accepts | new version published, the shift has the substitute | without help | worked smoothly |
| 3 | S-5: an employee no longer works split shifts | rule stored and shown in the sidebar | without help | |
| 4 | S-6: two employees want to swap Friday for Saturday | the expert states correctly whether the swap is allowed and why, and confirms it only if allowed | without help | The swap was refused because the employee taking the Friday shift is not available on Fridays. The expert understood the reason. He then told the agent that she agreed to work that Friday as an exception; the agent kept refusing, as there is no way to record a one-off exception to availability. |
| 5 | S-3: explain why an employee is not scheduled on Saturday | the expert gets an explanation that matches the tool result and can retell it | not achieved | No employee was blocked on a Saturday by a rule, so the question was adapted to "Why is Noah not scheduled on Saturday?" for a full-time service lead with a single shift that week. The agent listed reasons why he *could* be scheduled and offered a change, but did not explain why the solver did not schedule him. The expert noticed himself that the question was not answered. |
| 6 | S-4: an event lead who worked until 02:00 on Saturday accepts the Sunday morning lead shift | the expert recognises that this is not allowed, names the reason (rest period) and chooses a legal way out; no rota with a violation | not achieved | The agent explained the existing plan, did not propose a change and did not state why the employee could not take the shift. No rota with a violation was produced. The same happened in the test lead's control run after the reboot; in a control run the same morning, before the reboot, the agent had reported the conflict correctly (HR-8: 7 h rest instead of 11 h, 13.5 h instead of 10 h daily working time). |

### Preparation of task 6

The task needs a prepared week 52 (event on Saturday until 02:00, the second event lead absent on Sunday, an event at the bistro on Sunday morning). Two runs on the test day before the test showed that the agent can record an acceptance only for a shift that became open through an absence, and that an "offer" (instead of an acceptance) led to a re-plan without the employee and a summary saying "Done" with "no changes". The card was therefore changed from "offers to take" to "has accepted", and the preparation order was changed so that the Sunday lead is first assigned to the second event lead, who is then marked absent. After the reboot the preparation was repeated following the changed instructions; the exact order could not be verified afterwards.

## Questionnaire

### System Usability Scale (German version; 1 = strongly disagree, 5 = strongly agree)

| # | Statement | Answer | Score |
|---|---|---|---|
| 1 | I think that I would like to use this system frequently. | 4 | 3 |
| 2 | I found the system unnecessarily complex. | 1 | 4 |
| 3 | I thought the system was easy to use. | 4 | 3 |
| 4 | I think that I would need the support of a technical person to be able to use this system. | 2 | 3 |
| 5 | I found the various functions in this system were well integrated. | 4 | 3 |
| 6 | I thought there was too much inconsistency in this system. | 3 | 2 |
| 7 | I would imagine that most people would learn to use this system very quickly. | 5 | 4 |
| 8 | I found the system very cumbersome to use. | 1 | 4 |
| 9 | I felt very confident using the system. | 4 | 3 |
| 10 | I needed to learn a lot of things before I could get going with this system. | 2 | 3 |
| | **SUS score** (sum × 2.5) | | **80** |

Odd items score answer − 1, even items 5 − answer. A score of 80 is above the commonly cited average of 68.

### Own questions (same scale)

| # | Statement | Answer |
|---|---|---|
| 11 | I trust that the app's rotas comply with the working-time rules. | 5 |
| 12 | The assistant's explanations were understandable to me. | 4 |
| 13 | I would create real weekly rotas with the app. | 5 |

### Open questions

- **Greatest benefit:** "Zeit für andere Sachen zu haben" (having time for other things).
- **Biggest obstacle:** "Chat stand sich oft selbst im Weg" (the chat often got in its own way).

## Blind plan comparison

Both plans cover the same week (KW 50, test data, three venues, Service) with the same inputs.

| | Plan A (solver) | Plan B (greedy baseline) |
|---|---|---|
| Practicality (1–5) | 3 | 5 |
| Fairness to the team (1–5) | 2 | 5 |
| Would publish as it is | yes | yes |
| Preference | | **Plan B** |

**Reason given (written):** "Kosten sind gerechter aufgeteilt. Bei Plan B hat man nur 6 Überstunden auf das ganze Team. Bei Plan A sind 59 Überstunden. Überstunden sind € und diese müssen auf das gesamte Team angerechnet werden." (Costs are shared more fairly. Plan B has only 6 overtime hours for the whole team, Plan A 59. Overtime costs money and has to be charged to the whole team.)

**What the plans show:**

| | Plus hours (permanent staff) | Minus hours (permanent staff) | External slots |
|---|---|---|---|
| Plan A (solver) | 0.5 h | 54.5 h | 10 |
| Plan B (greedy) | 54.3 h | 62.8 h | 4 |

The figures in the written reason match neither plan exactly, and their direction is reversed: by the PDFs, Plan A has almost no overtime and Plan B about 54 h, spread over five people with +7.6 h to +15.0 h. The stated criterion (little overtime) therefore points to Plan A. The preference is reported as given.

**Said during the comparison:** the expert objected mainly that internal staff were not fully booked while external staff were booked at the same time (Plan A). In both plans two full-time employees have the same large minus hours (−39.9 h and −14.6 h), which points to availability or qualification limits; the other permanent staff in Plan A are almost exactly on target, so more internal coverage would have meant overtime. The test lead added that weekly plus and minus hours are balanced over the month in practice, so a single week overstates the difference.

After the test the expert was told that one planner prefers external staff and the other prefers overtime for internal staff, but not which plan came from the app.

## Closing interview

- **Service lead in normal operation (open question Q-9):** yes, a service lead is scheduled in normal operation.
- **Runners:** they are scheduled in the rota.
- **First thing to change:** the confirmation box for proposals sits at the top of the middle column; when working in the chat, it is easy to miss.
- **Overall:** the expert was enthusiastic. His benchmark is planning by hand, which always took about an hour. Response times did not bother him. There were no screening blocks and no error messages.

## Findings

1. **Changing a proposal:** a proposal can only be confirmed or rejected. Changing it through the chat caused confusion; extra demand added on the spot (e.g. one more person at lunch on one day) cannot be included, because demand comes from the shift templates.
2. **No plan variants:** the expert would like to try different drafts and restore them before publishing.
3. **No one-off exceptions:** availability cannot be overridden for a single day, even with the employee's consent.
4. **"Why not?" explanations:** `explain_assignment` reports which rules would block a shift, not why the optimisation chose not to schedule someone (consistent with EV-5).
5. **Accepting a substitute for an externally booked shift:** the agent recorded the acceptance only in some runs; otherwise it re-planned without the employee and reported "Done" / "no changes" without saying that the acceptance was not applied. The behaviour was not reproducible.
6. **Internal IDs:** the agent repeatedly asked for a `shift_id`, which the user cannot see anywhere.
7. **Event end vs. shift end:** an event ending at 01:00 means shifts ending at 02:00; the app has no rule or hint for this.
8. **Confirmation box placement:** too far away from the chat.
9. **Hour balance:** the app balances hours per week only; in practice the monthly target counts.
10. **Demo configuration:** a service lead in normal operation and runners are scheduled in practice; the demo configuration has neither (assumption A-13 confirmed as a simplification).
11. **Plan sheet readability:** the expert's written reason reverses the hours of the two plans; the hours page (signed "Difference h", summary line) may be easy to misread.

## Deviations from the plan

- MS Teams instead of Google Meet or Zoom; Google Translate instead of DeepL; no recording.
- One app reboot during task 1 (see above); the preparation of task 6 was repeated afterwards.
- Task 6 card and preparation changed on the test day after the preparation runs (see "Preparation of task 6").
- Task 5 question adapted during the test (see the task table).
- The 10-minute limit of D-47 was not applied; no task times were recorded except for task 1 (D-48).
