"""Domain model: venues, shift templates, areas, employees and absences (spec §4)."""

from shift_planner.domain.models import (
    Area,
    AreaConfig,
    BreakRule,
    EventStaffing,
    LabourLawProfile,
    OpeningHours,
    PlanningScope,
    ShiftTemplate,
    ShortenedRest,
    Venue,
    VenueType,
    Weekday,
)
from shift_planner.domain.staff import (
    Absence,
    AbsenceKind,
    ContractType,
    Employee,
    Wish,
    WishKind,
)

__all__ = [
    "Absence",
    "AbsenceKind",
    "Area",
    "AreaConfig",
    "BreakRule",
    "ContractType",
    "Employee",
    "EventStaffing",
    "LabourLawProfile",
    "OpeningHours",
    "PlanningScope",
    "ShiftTemplate",
    "ShortenedRest",
    "Venue",
    "VenueType",
    "Weekday",
    "Wish",
    "WishKind",
]
