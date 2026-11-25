"""Root planning configuration schema, validated as a whole (FR-14, FR-20, FR-21)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, model_validator

from shift_planner.domain.models import (
    Area,
    AreaConfig,
    EventStaffing,
    LabourLawProfile,
    PlanningScope,
    Venue,
    VenueType,
)


class PlanningConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    areas: list[AreaConfig]
    extra_qualifications: list[str]
    venues: list[Venue]
    planning_scopes: list[PlanningScope]
    event_staffing: EventStaffing
    labour_law: LabourLawProfile

    @model_validator(mode="after")
    def _check_areas(self) -> PlanningConfig:
        area_counts: dict[Area, int] = {}
        for area_config in self.areas:
            area_counts[area_config.area] = area_counts.get(area_config.area, 0) + 1
        for area in Area:
            if area_counts.get(area, 0) != 1:
                raise ValueError(f"area {area!r} must appear exactly once in areas")

        role_owner: dict[str, Area] = {}
        for area_config in self.areas:
            for role in area_config.roles:
                if role in role_owner:
                    raise ValueError(
                        f"role {role!r} is declared in both "
                        f"{role_owner[role]!r} and {area_config.area!r}"
                    )
                role_owner[role] = area_config.area
        for qualification in self.extra_qualifications:
            if qualification in role_owner:
                raise ValueError(
                    f"extra_qualification {qualification!r} collides with a role of the "
                    f"same name in area {role_owner[qualification]!r}"
                )
        return self

    @model_validator(mode="after")
    def _check_venues(self) -> PlanningConfig:
        known_roles = {role for area_config in self.areas for role in area_config.roles}
        known_qualifications = known_roles | set(self.extra_qualifications)

        seen_ids: set[str] = set()
        seen_names: set[str] = set()
        for venue in self.venues:
            if venue.id in seen_ids:
                raise ValueError(f"venue id {venue.id!r} is not unique")
            seen_ids.add(venue.id)
            if venue.name in seen_names:
                raise ValueError(f"venue name {venue.name!r} is not unique")
            seen_names.add(venue.name)

            if venue.type == VenueType.event_only:
                if venue.opening_hours:
                    raise ValueError(f"venue {venue.id!r}: event_only venues have no opening hours")
                if venue.shift_templates:
                    raise ValueError(f"venue {venue.id!r}: event_only venues have no templates")
            else:
                if not venue.opening_hours:
                    raise ValueError(
                        f"venue {venue.id!r}: {venue.type!r} venues must have opening hours"
                    )
                if not venue.shift_templates:
                    raise ValueError(
                        f"venue {venue.id!r}: {venue.type!r} venues must have shift templates"
                    )

            seen_template_ids: set[str] = set()
            for template in venue.shift_templates:
                if template.id in seen_template_ids:
                    raise ValueError(
                        f"venue {venue.id!r}: shift template id {template.id!r} is not unique"
                    )
                seen_template_ids.add(template.id)

                area_config = next((a for a in self.areas if a.area == template.area), None)
                if area_config is None or template.role not in area_config.roles:
                    raise ValueError(
                        f"venue {venue.id!r}, template {template.id!r}: role "
                        f"{template.role!r} does not belong to area {template.area!r}"
                    )
                if (
                    template.requires_qualification is not None
                    and template.requires_qualification not in known_qualifications
                ):
                    raise ValueError(
                        f"venue {venue.id!r}, template {template.id!r}: "
                        f"requires_qualification {template.requires_qualification!r} "
                        "is not a known role or extra qualification"
                    )
                for weekday in template.weekdays:
                    if weekday not in venue.opening_hours:
                        raise ValueError(
                            f"venue {venue.id!r}, template {template.id!r}: weekday "
                            f"{weekday!r} has no opening hours"
                        )
        return self

    @model_validator(mode="after")
    def _check_planning_scopes(self) -> PlanningConfig:
        seen_ids: set[str] = set()
        area_owner: dict[Area, str] = {}
        for scope in self.planning_scopes:
            if scope.id in seen_ids:
                raise ValueError(f"planning scope id {scope.id!r} is not unique")
            seen_ids.add(scope.id)
            for area in scope.areas:
                if area in area_owner:
                    raise ValueError(
                        f"area {area!r} is assigned to both planning scopes "
                        f"{area_owner[area]!r} and {scope.id!r}"
                    )
                area_owner[area] = scope.id
        for area in Area:
            if area not in area_owner:
                raise ValueError(f"area {area!r} is not assigned to any planning scope")
        return self

    @model_validator(mode="after")
    def _check_event_staffing(self) -> PlanningConfig:
        area_roles = {area_config.area: set(area_config.roles) for area_config in self.areas}

        lead_area_roles = area_roles.get(self.event_staffing.lead_area)
        if lead_area_roles is None or self.event_staffing.lead_role not in lead_area_roles:
            raise ValueError(
                f"event_staffing.lead_role {self.event_staffing.lead_role!r} does not "
                f"belong to lead_area {self.event_staffing.lead_area!r}"
            )
        known_areas = set(area_roles)
        for area in self.event_staffing.area_shares:
            if area not in known_areas:
                raise ValueError(f"event_staffing.area_shares key {area!r} is not a known area")

        for area, share in self.event_staffing.area_shares.items():
            if share > 0 and area not in self.event_staffing.staff_roles:
                raise ValueError(
                    f"event_staffing.area_shares[{area!r}] > 0 but staff_roles has no entry "
                    f"for {area!r}"
                )
        for area, role in self.event_staffing.staff_roles.items():
            if area not in area_roles or role not in area_roles[area]:
                raise ValueError(
                    f"event_staffing.staff_roles[{area!r}] role {role!r} does not belong "
                    f"to area {area!r}"
                )

        for role in self.event_staffing.lead_excluded_roles:
            if lead_area_roles is None or role not in lead_area_roles:
                raise ValueError(
                    f"event_staffing.lead_excluded_roles entry {role!r} is not a role of "
                    f"lead_area {self.event_staffing.lead_area!r}"
                )
        return self
