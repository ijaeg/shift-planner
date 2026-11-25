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
from shift_planner.domain.planning import (
    Assignment,
    Event,
    Rota,
    RotaStatus,
    ShiftInstance,
    ShiftSource,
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
    "Assignment",
    "BreakRule",
    "ContractType",
    "Employee",
    "Event",
    "EventStaffing",
    "LabourLawProfile",
    "OpeningHours",
    "PlanningScope",
    "Rota",
    "RotaStatus",
    "ShiftInstance",
    "ShiftSource",
    "ShiftTemplate",
    "ShortenedRest",
    "Venue",
    "VenueType",
    "Weekday",
    "Wish",
    "WishKind",
]
