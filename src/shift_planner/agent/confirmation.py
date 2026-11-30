"""Confirmation request of a write tool that pauses the run until the manager
confirms or rejects the change in the chat (FR-3, NFR-5, D-28, D-36).

The tool calls `interrupt(InputConfirmation(...).model_dump(mode="json"))`; the
app resumes with True/False per interrupt id.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class InputChangeKind(StrEnum):
    add_event = "add_event"
    add_absence = "add_absence"
    save_manager_rule = "save_manager_rule"
    delete_manager_rule = "delete_manager_rule"


class InputConfirmation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: InputChangeKind
    text: str


__all__ = [
    "InputChangeKind",
    "InputConfirmation",
]
