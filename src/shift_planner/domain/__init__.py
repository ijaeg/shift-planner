"""Domain model: venues, shift templates, areas, employees, absences and manager rules
(spec §4)."""

from shift_planner.domain.models import (
    Area,
    AreaConfig,
    BreakRule,
    EventAreaStaffing,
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
from shift_planner.domain.rules import (
    ManagerRule,
    ManagerRuleKind,
    StoredManagerRule,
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
    "EventAreaStaffing",
    "EventStaffing",
    "LabourLawProfile",
    "ManagerRule",
    "ManagerRuleKind",
    "OpeningHours",
    "PlanningScope",
    "Rota",
    "RotaStatus",
    "ShiftInstance",
    "ShiftSource",
    "ShiftTemplate",
    "ShortenedRest",
    "StoredManagerRule",
    "Venue",
    "VenueType",
    "Weekday",
    "Wish",
    "WishKind",
]
