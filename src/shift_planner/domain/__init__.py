"""Domain model: venues, shift templates, areas and the labour-law profile (spec §4)."""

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

__all__ = [
    "Area",
    "AreaConfig",
    "BreakRule",
    "EventStaffing",
    "LabourLawProfile",
    "OpeningHours",
    "PlanningScope",
    "ShiftTemplate",
    "ShortenedRest",
    "Venue",
    "VenueType",
    "Weekday",
]
