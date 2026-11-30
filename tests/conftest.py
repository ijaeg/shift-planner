from __future__ import annotations

from datetime import date

import pytest

from shift_planner.config.schema import PlanningConfig
from shift_planner.domain.planning import Event
from shift_planner.domain.staff import Employee


@pytest.fixture(autouse=True)
def _no_langsmith_tracing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "false")


# --- fixed test case spec §10 / AC-4.4 (D-37) ----------------------------------------


@pytest.fixture
def ac44_config() -> PlanningConfig:
    """Fixture config of the AC-4.4 solver and checker tests plus a Monday station
    shift; the sample configs have no early shift a service lead may take (HR-6)."""
    return PlanningConfig.model_validate(
        {
            "areas": [
                {"area": "kitchen", "roles": ["cook"]},
                {"area": "service", "roles": ["service_lead", "runner", "station"]},
                {"area": "dishwashing", "roles": ["dishwasher"]},
            ],
            "extra_qualifications": ["event_lead"],
            "venues": [
                {
                    "id": "evhall",
                    "name": "Fixture Event Hall",
                    "type": "event_only",
                    "opening_hours": {},
                    "shift_templates": [],
                },
                {
                    "id": "venue2",
                    "name": "Fixture Venue",
                    "type": "fixed_hours",
                    "opening_hours": {
                        "mon": {"open": "08:00", "close": "18:00"},
                        "fri": {"open": "08:00", "close": "18:00"},
                    },
                    "shift_templates": [
                        {
                            "id": "station_mon",
                            "weekdays": ["mon"],
                            "start": "10:00",
                            "end": "15:00",
                            "area": "service",
                            "role": "station",
                            "headcount": 1,
                        },
                        {
                            "id": "runner_fri",
                            "weekdays": ["fri"],
                            "start": "10:00",
                            "end": "15:00",
                            "area": "service",
                            "role": "runner",
                            "headcount": 1,
                        },
                    ],
                },
            ],
            "planning_scopes": [
                {"id": "service", "name": "Service", "areas": ["service"]},
                {"id": "kitchen", "name": "Kitchen", "areas": ["kitchen", "dishwashing"]},
            ],
            "event_staffing": {
                "areas": {
                    "kitchen": {"role": "cook", "fixed_headcount": 1},
                    "service": {"role": "runner", "guests_per_staff": 30},
                    "dishwashing": {"role": "dishwasher", "fixed_headcount": 1},
                },
                "lead_area": "service",
                "lead_role": "service_lead",
                "lead_qualification": "event_lead",
                "lead_excluded_roles": ["station"],
                "latest_end": "02:00",
            },
            "labour_law": {
                "daily_max_min": 600,
                "rest_min": 660,
                "shortened_rest": None,
                "breaks": [
                    {"worked_more_than_min": 360, "break_min": 30},
                    {"worked_more_than_min": 540, "break_min": 45},
                ],
                "split_break_max_min": 180,
                "split_span_max_min": 540,
                "split_span_includes_break": False,
                "mini_job_monthly_cap_eur": 603,
            },
        }
    )


@pytest.fixture
def ac44_event() -> Event:
    """An event on Thursday 10 Dec 2026 until 02:00 (A-2)."""
    return Event(
        id="ev1",
        venue_id="evhall",
        on_date=date(2026, 12, 10),
        start="18:00",
        end="02:00",
        guests=30,
        kind="wedding",
    )


@pytest.fixture
def ac44_lead() -> Employee:
    """The only person with the event lead qualification, available Thu and Fri."""
    return Employee.model_validate(
        {
            "id": "lead1",
            "pseudonym": "Lead One",
            "area": "service",
            "qualifications": ["service_lead", "runner", "event_lead"],
            "allowed_venues": ["evhall", "venue2"],
            "contract_type": "full_time",
            "contract_hours_per_month": 20,
            "hourly_wage_eur": None,
            "hour_balance_min": 0,
            "available_weekdays": ["thu", "fri"],
            "wishes": [],
        }
    )
