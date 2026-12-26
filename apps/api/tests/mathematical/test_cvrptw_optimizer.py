"""Mathematical & constraint tests for OR-Tools multi-trip multi-compartment CVRPTW."""
from __future__ import annotations

from datetime import date

import numpy as np

from fuelnet.services.routing import (
    CompartmentSpec,
    DeliveryOrderSpec,
    VehicleSpec,
    solve_multi_compartment_cvrptw,
)


def _sample_vehicles() -> list[VehicleSpec]:
    return [
        VehicleSpec(
            vehicle_id="veh-1",
            vehicle_code="TANKER-001",
            max_stops=4,
            max_trips_per_shift=3,
            shift_start_min=5 * 60,
            shift_end_min=18 * 60,
            compartments=(
                CompartmentSpec("c1", 1, 8000, ("91", "95")),
                CompartmentSpec("c2", 2, 8000, ("91", "95")),
                CompartmentSpec("c3", 3, 6000, ("DIESEL",)),
            ),
        ),
        VehicleSpec(
            vehicle_id="veh-2",
            vehicle_code="TANKER-002",
            max_stops=4,
            max_trips_per_shift=2,
            shift_start_min=5 * 60,
            shift_end_min=18 * 60,
            compartments=(
                CompartmentSpec("c4", 1, 8000, ("91", "95")),
                CompartmentSpec("c5", 2, 7000, ("91", "95")),
                CompartmentSpec("c6", 3, 6000, ("95", "DIESEL")),
            ),
        ),
    ]


def test_discrete_compartment_binding_prevents_infeasible_split_load():
    # Single tanker has two 8,000 L compartments for 91/95 -> cannot carry 9,000 L 91 + 7,000 L 95
    # even though total = 16,000 L! One discrete compartment can only hold one grade.
    single_tanker = [
        VehicleSpec(
            vehicle_id="veh-1",
            vehicle_code="TANKER-001",
            max_stops=3,
            max_trips_per_shift=1,
            shift_start_min=5 * 60,
            shift_end_min=17 * 60,
            compartments=(
                CompartmentSpec("c1", 1, 8000, ("91", "95")),
                CompartmentSpec("c2", 2, 8000, ("91", "95")),
            ),
        )
    ]
    orders = [
        DeliveryOrderSpec(
            station_id="s1",
            station_code="SYN-001",
            station_name="Synthetic 01",
            point_index=1,
            demands_l={"91": 9000, "95": 7000},
            urgency="CRITICAL",
        )
    ]
    t_mat = np.array([[0.0, 10.0], [10.0, 0.0]])
    d_mat = np.array([[0.0, 5.0], [5.0, 0.0]])
    res = solve_multi_compartment_cvrptw(date(2026, 4, 5), single_tanker, orders, t_mat, d_mat, maximum_runtime_seconds=2)
    assert res.validation["status"] == "PASS"
    assert res.validation["compartment_compatibility_violations"] == 0
    assert res.validation["capacity_violations"] == 0
    # Must explicitly report order unserved because 9k/7k cannot fit in two 8k discrete compartments!
    assert len(res.unserved_orders) == 1
    assert res.unserved_orders[0]["station_code"] == "SYN-001"


def test_multi_trip_non_overlap_and_two_peak_band_preference():
    # Single tanker with 3 allowed trips serving 4 orders forces multiple reload trips.
    one_tanker = [_sample_vehicles()[0]]
    orders = [
        DeliveryOrderSpec(
            station_id=f"s{i}",
            station_code=f"SYN-00{i}",
            station_name=f"Synthetic 0{i}",
            point_index=i,
            demands_l={"91": 7000, "95": 6000, "DIESEL": 4000},
            urgency="CRITICAL",
        )
        for i in range(1, 5)
    ]
    n = 5
    t_mat = np.full((n, n), 12.0)
    np.fill_diagonal(t_mat, 0.0)
    d_mat = np.full((n, n), 6.0)
    np.fill_diagonal(d_mat, 0.0)

    reload_min = 35
    res = solve_multi_compartment_cvrptw(
        date(2026, 4, 5), one_tanker, orders, t_mat, d_mat,
        reload_duration_minutes=reload_min, maximum_runtime_seconds=3, peak_penalty_enabled=True,
    )
    assert res.status == "COMPLETED"
    assert res.solver_status == "FEASIBLE"
    assert res.validation["status"] == "PASS"
    assert res.validation["multi_trip_overlap_violations"] == 0
    assert res.validation["compartment_compatibility_violations"] == 0
    assert res.validation["capacity_violations"] == 0
    assert res.validation["time_window_violations"] == 0

    # Assert explicitly zero temporal overlap between trips of same physical vehicle_id
    by_vid: dict[str, list[dict]] = {}
    for rt in res.routes:
        by_vid.setdefault(rt["vehicle_id"], []).append(rt)
    assert len(by_vid["veh-1"]) >= 2, "Expected solver to schedule at least 2 reload trips"
    ordered = sorted(by_vid["veh-1"], key=lambda r: r["trip_number"])
    for prev_t, next_t in zip(ordered, ordered[1:]):
        assert next_t["trip_start_minute"] >= prev_t["trip_end_minute"] + reload_min

    # Off-peak preference: with wide shift & slack, stops should avoid AM/PM peaks.
    assert res.summary["peak_stops_count"] == 0


def test_excess_demand_reports_unserved_orders_explicitly():
    vehicles = _sample_vehicles()
    # 12 large orders exceed 2-tanker shift capacity -> unserved orders MUST be reported explicitly
    orders = [
        DeliveryOrderSpec(
            station_id=f"s{i}",
            station_code=f"SYN-{i:03d}",
            station_name=f"Synthetic {i:02d}",
            point_index=i,
            demands_l={"91": 8000, "95": 7000, "DIESEL": 5000},
            urgency="CRITICAL" if i <= 3 else "SCHEDULE_SOON",
        )
        for i in range(1, 13)
    ]
    n = 13
    t_mat = np.full((n, n), 18.0)
    np.fill_diagonal(t_mat, 0.0)
    d_mat = np.full((n, n), 9.0)
    np.fill_diagonal(d_mat, 0.0)

    res = solve_multi_compartment_cvrptw(date(2026, 4, 5), vehicles, orders, t_mat, d_mat, maximum_runtime_seconds=3)
    assert res.validation["status"] == "PASS"
    assert res.summary["total_stations_served"] + len(res.unserved_orders) == 12
    assert len(res.unserved_orders) > 0
