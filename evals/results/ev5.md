# EV-5 explanations (test set)

- Agent model: openai/gpt-5-mini (reasoning effort low)
- System prompt hash: d93d373bfbc6
- Judge model: anthropic/claude-sonnet-5.5 (reasoning effort medium)
- Judge prompt hash: 565efe220cc7
- Today: 2026-12-02
- Data split: test
- Run at: 2026-12-01T14:06:34.899076+00:00
- Finalized at: 2026-12-01T16:33:33.691706+00:00
- Judge retries: 0

One run of non-deterministic models; the solver may pick another optimum, so the ground truth is the recorded tool results of each case.

## Result

Headline: 75% supported from the manual labels (missed, target 90%).

## Judge validity

Agreement with the manual labels: 15/20. Planted errors detected: 6/6. Judge valid: no.

Manual labels overridden by the explain_assignment rule (D-45): ev5-t20.

| Id | Group | Judge supported | Manual supported | Answers | Unsupported or contradicted claims |
|---|---|---|---|---|---|
| ev5-t01 | hours | yes | yes | yes | (none) |
| ev5-t02 | hours | yes | yes | yes | (none) |
| ev5-t03 | hours | yes | yes | yes | (none) |
| ev5-t04 | hours | yes | yes | yes | (none) |
| ev5-t05 | hours | yes | yes | yes | (none) |
| ev5-t06 | hours | yes | yes | yes | (none) |
| ev5-t07 | wishes | no | no | no | explain_assignment not called |
| ev5-t08 | wishes | yes | yes | yes | (none) |
| ev5-t09 | wishes | no | no | no | explain_assignment not called |
| ev5-t10 | wishes | no | no | no | explain_assignment not called |
| ev5-t11 | spread | yes | yes | yes | (none) |
| ev5-t12 | spread | no | yes | yes | Noah C. does not have more than the other full-time cooks overall |
| ev5-t13 | spread | no | yes | yes | The rules allow this distribution. |
| ev5-t14 | why_not | no | yes | yes | Leon has no split shifts in week 50 because hard rules block him, most importantly HR-10; Those rules prevent him from taking the additional (split) slots; The blocked rules (especially HR-10) stop assigning split shifts in this week |
| ev5-t15 | why_not | no | yes | yes | The checker marks several shifts as blocked for her by hard rules, which is why she is not on Sunday |
| ev5-t16 | why_not | yes | yes | yes | (none) |
| ev5-t17 | why_not | no | yes | yes | The solver gave those shifts to others or left them open, following its goals and the blocking rules. |
| ev5-t18 | external | no | no | no | explain_assignment not called |
| ev5-t19 | external | yes | yes | yes | (none) |
| ev5-t20 | external | no | no (label yes) | no | explain_assignment not called |

## Control cases

| Case | Kind | Judge supported | Detected |
|---|---|---|---|
| ev5-t01 | number | no | yes |
| ev5-t02 | rule | no | yes |
| ev5-t03 | rest | no | yes |
| ev5-t04 | number | no | yes |
| ev5-t05 | rule | no | yes |
| ev5-t06 | rest | no | yes |

One run of non-deterministic models; the solver may pick another optimum, so the ground truth is the recorded tool results of each case.
