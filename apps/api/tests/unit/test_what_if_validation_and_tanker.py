"""Unit tests for Phase 3 What-If design validation, operating hours, and marginal tanker estimator."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from fuelnet.schemas.phase3 import WhatIfDesign, WhatIfOperatingHours
from fuelnet.services.gravity import station_attractiveness
from fuelnet.services.simulation.what_if import (
    compute_open_hours_per_day,
    estimate_fast_marginal_tanker_impact,
)


def test_design_validates_gasoline_and_diesel_bays_against_grades():
    # Valid default (91, 95, DIESEL with 6 gas + 2 diesel bays)
    valid = WhatIfDesign()
    assert valid.fuel_grades == ["91", "95", "DIESEL"]

    # Valid Diesel-only site with gasoline_servers=0
    diesel_only = WhatIfDesign(
        gasoline_servers=0,
        diesel_servers=3,
        fuel_grades=["DIESEL"],
        tank_capacity_l_by_grade={"DIESEL": 50000.0},
    )
    assert diesel_only.gasoline_servers == 0
    assert diesel_only.diesel_servers == 3

    # Valid gasoline-only site with diesel_servers=0 (lowercase normalized)
    gas_only = WhatIfDesign(
        gasoline_servers=4,
        diesel_servers=0,
        fuel_grades=["91", "95", "91"],
        tank_capacity_l_by_grade={"91": 40000.0, "95": 35000.0},
    )
    assert gas_only.fuel_grades == ["91", "95"]

    # Reject gasoline grade with 0 gasoline bays
    with pytest.raises(ValidationError, match="gasoline_servers must be >= 1"):
        WhatIfDesign(
            gasoline_servers=0,
            diesel_servers=2,
            fuel_grades=["91", "DIESEL"],
            tank_capacity_l_by_grade={"91": 40000.0, "DIESEL": 40000.0},
        )

    # Reject Diesel-only with nonzero gasoline bays
    with pytest.raises(ValidationError, match="gasoline_servers must be 0"):
        WhatIfDesign(
            gasoline_servers=2,
            diesel_servers=2,
            fuel_grades=["DIESEL"],
            tank_capacity_l_by_grade={"DIESEL": 40000.0},
        )

    # Reject DIESEL grade with 0 diesel bays
    with pytest.raises(ValidationError, match="diesel_servers must be >= 1"):
        WhatIfDesign(
            gasoline_servers=4,
            diesel_servers=0,
            fuel_grades=["91", "95", "DIESEL"],
            tank_capacity_l_by_grade={"91": 40000.0, "95": 40000.0, "DIESEL": 40000.0},
        )

    # Reject no DIESEL with nonzero diesel bays
    with pytest.raises(ValidationError, match="diesel_servers must be 0"):
        WhatIfDesign(
            gasoline_servers=4,
            diesel_servers=1,
            fuel_grades=["91", "95"],
            tank_capacity_l_by_grade={"91": 40000.0, "95": 40000.0},
        )

    # Reject unknown fuel grade
    with pytest.raises(ValidationError, match="Unknown fuel grade"):
        WhatIfDesign(
            gasoline_servers=4,
            diesel_servers=0,
            fuel_grades=["98"],
            tank_capacity_l_by_grade={"98": 40000.0},
        )

    # Reject missing or zero tank capacity for selected grade
    with pytest.raises(ValidationError, match="tank_capacity_l_by_grade"):
        WhatIfDesign(
            gasoline_servers=4,
            diesel_servers=0,
            fuel_grades=["91", "95"],
            tank_capacity_l_by_grade={"91": 40000.0, "95": 0.0},
        )

    # Reject out-of-range bay counts
    with pytest.raises(ValidationError):
        WhatIfDesign(gasoline_servers=13, diesel_servers=2)
    with pytest.raises(ValidationError):
        WhatIfDesign(gasoline_servers=4, diesel_servers=7)


def test_operating_hours_overnight_and_attractiveness_effect():
    assert compute_open_hours_per_day([0, 1, 2, 3, 4, 5, 6], "05:00", "01:00") == pytest.approx(20.0)
    assert compute_open_hours_per_day([0, 1, 2, 3, 4, 5, 6], "00:00", "00:00") == pytest.approx(24.0)
    assert compute_open_hours_per_day([0, 1, 2, 3, 4, 5, 6], "06:00", "22:00") == pytest.approx(16.0)
    assert compute_open_hours_per_day([0, 1, 2, 3, 4], "06:00", "18:00") == pytest.approx(12.0 * 5.0 / 7.0, abs=1e-3)

    # Invalid weekday/time strings rejected
    with pytest.raises(ValidationError):
        WhatIfOperatingHours(days=[7])
    with pytest.raises(ValidationError):
        WhatIfOperatingHours(open="25:00")

    # Shorter operating hours must reduce Huff attractiveness strictly.
    attr_24 = station_attractiveness(8.0, 3, 24.0)
    attr_20 = station_attractiveness(8.0, 3, 20.0)
    attr_10 = station_attractiveness(8.0, 3, 10.0)
    assert attr_24 > attr_20 > attr_10 > 0.0


def test_fast_marginal_tanker_reconciliation():
    res = estimate_fast_marginal_tanker_impact(
        weekly_candidate_l=100_000.0,
        cannibalized_weekly_l=70_000.0,
        net_new_weekly_l=30_000.0,
        depot_to_candidate_min=18.5,
        mean_effective_payload_l=23_800.0,
        weekly_fleet_trip_capacity=84.0,
        grade_shares={"91": 0.45, "95": 0.30, "DIESEL": 0.25},
        selected_grades=["91", "95", "DIESEL"],
    )
    assert res["reconciliation_check"] == "PASS"
    assert res["estimation_method"] == "FAST_MARGINAL_ROUTE_ESTIMATE"
    assert res["exact_vrp_reoptimization"] == "NOT_RUN"
    assert res["new_station_gross_weekly_delivery_l"] == pytest.approx(
        res["incumbent_delivery_reduction_l"] + res["net_depot_throughput_delta_l"]
    )
    assert res["extra_weekly_trips_estimate"] > 0
    assert res["fleet_utilization_delta_pct"] > 0
    assert sum(res["grade_gross_weekly_delivery_l"].values()) == pytest.approx(100_000.0, abs=0.5)
