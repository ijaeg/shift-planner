"""Checker violation records (FR-8)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class Violation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str
    message: str
    shift_id: str | None = None
    employee_id: str | None = None
