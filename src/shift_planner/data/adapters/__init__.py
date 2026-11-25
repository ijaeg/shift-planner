"""Adapters: file adapter (default) and mock HR adapter (FR-11, FR-12)."""

from shift_planner.data.adapters.file import FileAbsenceSource, FileEmployeeSource

__all__ = [
    "FileAbsenceSource",
    "FileEmployeeSource",
]
