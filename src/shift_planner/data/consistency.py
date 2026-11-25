"""Consistency checks between generated staff data and the planning config (HR-2, HR-4)."""

from __future__ import annotations

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.staff import Absence, Employee


class StaffDataError(Exception):
    """Raised with every problem found, listed on separate lines (NFR-6)."""


def check_staff_data(
    config: PlanningConfig, employees: list[Employee], absences: list[Absence]
) -> None:
    problems: list[str] = []

    seen_ids: set[str] = set()
    seen_pseudonyms: set[str] = set()
    for employee in employees:
        if employee.id in seen_ids:
            problems.append(f"employee id {employee.id!r} is not unique")
        seen_ids.add(employee.id)
        if employee.pseudonym in seen_pseudonyms:
            problems.append(f"employee pseudonym {employee.pseudonym!r} is not unique")
        seen_pseudonyms.add(employee.pseudonym)

    own_area_roles = {area_config.area: set(area_config.roles) for area_config in config.areas}
    known_extra_qualifications = set(config.extra_qualifications)
    known_venue_ids = {venue.id for venue in config.venues}

    for employee in employees:
        area_roles = own_area_roles.get(employee.area, set())
        known_qualifications = area_roles | known_extra_qualifications
        for qualification in employee.qualifications:
            if qualification not in known_qualifications:
                problems.append(
                    f"employee {employee.id!r}: qualification {qualification!r} is "
                    f"neither a role of area {employee.area!r} nor an extra qualification"
                )
        if not (set(employee.qualifications) & area_roles):
            problems.append(
                f"employee {employee.id!r}: has no qualification that is a role of "
                f"their own area {employee.area!r}"
            )

        for venue_id in employee.allowed_venues:
            if venue_id not in known_venue_ids:
                problems.append(
                    f"employee {employee.id!r}: allowed_venues contains unknown venue id "
                    f"{venue_id!r}"
                )

    known_employee_ids = {employee.id for employee in employees}
    absences_by_employee: dict[str, list[Absence]] = {}
    for absence in absences:
        if absence.employee_id not in known_employee_ids:
            problems.append(f"absence references unknown employee id {absence.employee_id!r}")
        absences_by_employee.setdefault(absence.employee_id, []).append(absence)

    for employee_id, employee_absences in absences_by_employee.items():
        ordered = sorted(employee_absences, key=lambda absence: absence.start_date)
        for earlier, later in zip(ordered, ordered[1:], strict=False):
            if later.start_date <= earlier.end_date:
                problems.append(
                    f"employee {employee_id!r}: absences {earlier.start_date}..{earlier.end_date} "
                    f"and {later.start_date}..{later.end_date} overlap"
                )

    if problems:
        raise StaffDataError("\n".join(problems))


__all__ = [
    "StaffDataError",
    "check_staff_data",
]
