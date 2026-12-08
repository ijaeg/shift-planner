"""Help texts of the Streamlit UI (spec UX-11, D-46)."""

from __future__ import annotations

HOW_TO_USE_TITLE = "How to use"

HOW_TO_USE = """\
**What this app does**

It plans weekly staff rotas for the selected planning scope. You give instructions \
in the chat; the assistant prepares changes, a solver computes a rota that meets \
every rule, and nothing is stored until you confirm.

**Basic flow**
1. Choose the config, the planning scope and the week below.
2. Write an instruction in the chat (in English).
3. Confirm or reject what the assistant prepares: events, absences and rules in \
the box in the chat; rotas and swaps in the panel above the rota.
4. Download the published rota as a PDF.

**What you can ask** (replace the parts in brackets)
- Plan a week: *Plan week [n]. [Day]: event at [venue], [start] to [end], [guests] guests.*
  Staff shifts use the event times, so include clean-up: guests until 01:00 → *to 02:00*.
- Absence and substitutes: *[name] is unavailable on [day].* · *[name] accepted the shift.*
- Explanations: *Why does [name] work on [day]?* · *Why does [name] have minus hours?*
- Lasting rules: *[name] does no split shifts.* · *[name] works only in [venue].*
- Swaps: *Can [name] and [name] swap [day] for [day]?*

**What the assistant does not do**

It never contacts staff, never stores anything without your confirmation, and \
only plans the selected planning scope.
"""

CONFIG_HELP = (
    "Which sample business to plan: 'Three venues' (restaurant, bistro, event hall) "
    "or 'Single venue' (one brasserie). Each has its own staff, rotas and chat."
)
SCOPE_HELP = (
    "The areas planned together as one rota, e.g. Service, or Kitchen with dishwashing. "
    "The assistant, the rota and the manager rules work on this scope only."
)
WEEK_HELP = "Pick any day; the app shows the week (Monday to Sunday) that contains it."

PLAN_STATUS_CAPTION = (
    "Optimal plan: no better rota exists for the planning goals. "
    "Good plan: the solver's time limit ended the search; every rule is still met. "
    "Proposed: not stored yet, confirm or reject it in the panel above. "
    "Published: confirmed and stored."
)
GRID_CAPTION = (
    "Rows are people, columns are days; a cell shows the shift time, and the role "
    "where an area has several roles. 'External – book' rows are slots to book "
    "agency staff for."
)
WARNINGS_CAPTION = (
    "External – book: slots no internal person can fill. "
    "Unmet wishes: day-off wishes the rota could not meet. "
    "Mini-job cap: weekly earnings of mini-jobbers against their limit."
)
MANAGER_RULES_CAPTION = (
    "Lasting rules for single people, stored from the chat (e.g. 'no split shifts'). "
    "They apply to every rota planned afterwards. To delete one, ask the assistant, "
    "e.g. 'Delete rule #2.'"
)
CHAT_CAPTION = "Write in English. Each 'Tool: …' line shows a step the assistant took."
DEVELOPER_CAPTION = "For developers: the assistant's limits, and solver runs without the assistant."

EVENT_TIMES_CAPTION = (
    "Staff shifts for the event use these times. "
    "Include clean-up, e.g. guests until 01:00 → enter 02:00."
)

DOWNLOAD_PDF_HELP = "The published rota as a PDF: one A4 page per venue, without external slots."
CONFIRM_PENDING_HELP = (
    "Store this change as the next published version. The rota is checked against "
    "all rules again before it is stored."
)
REJECT_PENDING_HELP = "Discard this proposal; nothing is stored."
CONFIRM_INPUT_HELP = (
    "Store the change shown in this box. The assistant then continues, e.g. with a new proposal."
)
REJECT_INPUT_HELP = "Do not store the change; the assistant is told that you rejected it."
NEW_CHAT_HELP = (
    "Start a new conversation for this config and planning scope. "
    "Stored rotas, events, absences and rules stay."
)
PLAN_WEEK_HELP = (
    "Runs the solver for the selected week directly, without the assistant "
    "(for developers and tests)."
)
REPLAN_WEEK_HELP = (
    "Re-plans the published week directly with the solver, without the assistant "
    "(for developers and tests)."
)


def no_rota_message(iso_week: int) -> str:
    return f'No rota for this week yet. Ask the assistant in the chat, e.g. "Plan week {iso_week}."'


def pending_notice(iso_week: int, *, shown: bool) -> str:
    """Chat-column notice for an open proposal; `shown` is True when the rota shows its week."""
    if shown:
        return (
            f"A proposal for week {iso_week} is waiting. "
            "Confirm or reject it in the panel above the rota."
        )
    return (
        f"A proposal for week {iso_week} is waiting. "
        f"Select week {iso_week} to confirm or reject it in the panel above the rota."
    )


def config_label(stem: str) -> str:
    """Readable name of a config file stem, e.g. 'three_venues' -> 'Three venues'."""
    return stem.replace("_", " ").capitalize()
