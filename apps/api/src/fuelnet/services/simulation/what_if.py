"""Interactive What-If Station Simulator with cached baseline matrices (Phase 3).

Single source of truth: reuses Phase 1 `evaluate_station_pools`, Phase 2 `huff`,
`economics`, `DirectedRoadGraph`, and PostGIS `snap_point_to_road`.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.data_loaders import load_demand_cells, load_stations_for_analytics
from fuelnet.domain.geography.road_graph import (
    DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    DEFAULT_URBAN_CONGESTION_MULTIPLIER,
    DirectedRoadGraph,
)
from fuelnet.domain.geography.snapping import snap_point_to_road
from fuelnet.services.economics import DEFAULT_OPTION_COSTS, EconomicsInputs, evaluate_investment_economics
from fuelnet.services.gravity import (
    HuffParams,
    calibrate_cell_potential_weekly_l,
    evaluate_huff_intervention,
    station_attractiveness,
)
from fuelnet.services.queueing import PoolSpec, evaluate_station_pools

MODEL_VERSION = "simulator-1.0.0"
DEFAULT_MEAN_GAS_SERVICE_MIN = 7.5
DEFAULT_MEAN_DIESEL_SERVICE_MIN = 9.0
TANKER_EFFECTIVE_FILL_FACTOR = 0.85


def compute_open_hours_per_day(days: list[int], open_hhmm: str, close_hhmm: str) -> float:
    """Compute effective average open hours/day (supports overnight windows like 05:00-01:00)."""
    unique_days = {int(d) for d in days if 0 <= int(d) <= 6}
    if not unique_days:
        return 0.0
    oh, om = (int(x) for x in open_hhmm.split(":"))
    ch, cm = (int(x) for x in close_hhmm.split(":"))
    open_min = oh * 60 + om
    close_min = ch * 60 + cm
    if open_min == close_min:
        daily_hours = 24.0
    elif close_min > open_min:
        daily_hours = (close_min - open_min) / 60.0
    else:
        # Overnight window (e.g., 05:00 -> 01:00 next day = 20h)
        daily_hours = ((24 * 60 - open_min) + close_min) / 60.0
    return round(daily_hours * (len(unique_days) / 7.0), 3)


@dataclass
class SimulationBaselineCache:
    scenario_id: str
    cells: list[dict[str, Any]]
    cell_xy: list[tuple[float, float]]
    demand_indices: np.ndarray
    stations: list[dict[str, Any]]
    station_xy: list[tuple[float, float]]
    baseline_attractiveness: np.ndarray
    baseline_t_mat: np.ndarray  # computed at DEFAULT_URBAN_CONGESTION_MULTIPLIER (1.6)
    total_network_weekly_l: float
    depot_xy: tuple[float, float]
    fleet_mean_effective_payload_l: float
    weekly_fleet_trip_capacity: float
    grade_shares: dict[str, float]


def build_simulation_baseline_cache(
    session: Session,
    graph: DirectedRoadGraph,
    scenario_id: str = "demo-42017",
) -> SimulationBaselineCache | None:
    """Build in-memory baseline matrices at API startup for sub-second What-If queries."""
    if not graph.is_loaded:
        return None
    cells = load_demand_cells(session)
    stations = load_stations_for_analytics(session, scenario_id)
    if not cells or not stations:
        return None

    cell_xy = [(float(c["cx"]), float(c["cy"])) for c in cells]
    station_xy = [(float(s["x"]), float(s["y"])) for s in stations]
    demand_indices = np.array([float(c["demand_index"] or 0.0) for c in cells], dtype=np.float64)
    baseline_t_mat = graph.reverse_travel_time_matrix_xy(
        station_xy,
        cell_xy,
        congestion_multiplier=DEFAULT_URBAN_CONGESTION_MULTIPLIER,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    )
    baseline_attr = np.array(
        [station_attractiveness(float(s["total_servers"]), 3, 20.0) for s in stations],
        dtype=np.float64,
    )
    total_weekly_l = sum(float(s["weekly_liters_sold"]) for s in stations)

    depot_row = session.execute(
        text("SELECT ST_X(geom) AS x, ST_Y(geom) AS y FROM fnp.depots ORDER BY depot_code LIMIT 1")
    ).mappings().first()
    depot_xy = (float(depot_row["x"]), float(depot_row["y"])) if depot_row else station_xy[0]

    fleet_row = session.execute(
        text(
            """
            SELECT AVG(total_capacity_l) AS avg_cap, SUM(max_trips_per_shift) AS daily_trips
            FROM fnp.fleet_vehicles
            """
        )
    ).mappings().first()
    avg_cap = float(fleet_row["avg_cap"] or 28_000.0)
    daily_trips = float(fleet_row["daily_trips"] or 12.0)

    mix_rows = session.execute(
        text(
            """
            SELECT fg.code AS grade, SUM(sh.liters_sold) AS total_l
            FROM fnp.station_hourly_grade sh
            JOIN fnp.fuel_grades fg ON fg.id = sh.fuel_grade_id
            GROUP BY fg.code
            """
        )
    ).mappings().all()
    grand_l = sum(float(r["total_l"] or 0.0) for r in mix_rows) or 1.0
    grade_shares = {r["grade"]: round(float(r["total_l"] or 0.0) / grand_l, 4) for r in mix_rows}

    return SimulationBaselineCache(
        scenario_id=scenario_id,
        cells=cells,
        cell_xy=cell_xy,
        demand_indices=demand_indices,
        stations=stations,
        station_xy=station_xy,
        baseline_attractiveness=baseline_attr,
        baseline_t_mat=baseline_t_mat,
        total_network_weekly_l=total_weekly_l,
        depot_xy=depot_xy,
        fleet_mean_effective_payload_l=avg_cap * TANKER_EFFECTIVE_FILL_FACTOR,
        weekly_fleet_trip_capacity=daily_trips * 7.0,
        grade_shares=grade_shares,
    )


def estimate_fast_marginal_tanker_impact(
    weekly_candidate_l: float,
    cannibalized_weekly_l: float,
    net_new_weekly_l: float,
    depot_to_candidate_min: float,
    mean_effective_payload_l: float,
    weekly_fleet_trip_capacity: float,
    grade_shares: dict[str, float],
    selected_grades: list[str],
) -> dict[str, Any]:
    """Fast deterministic marginal tanker estimator (NEVER pretends to be exact OR-Tools)."""
    gross = max(0.0, float(weekly_candidate_l))
    inc_reduction = max(0.0, float(cannibalized_weekly_l))
    net_delta = float(net_new_weekly_l)
    recon_err = abs(gross - (inc_reduction + net_delta))
    recon_ok = recon_err <= 1e-6 * max(1.0, gross)

    payload = max(1_000.0, float(mean_effective_payload_l))
    d_factor = 1.0 + 0.15 * (max(0.0, float(depot_to_candidate_min)) / 20.0)
    extra_trips = round((max(0.0, net_delta) / payload) * d_factor + 0.15 * (gross / payload), 2)
    util_delta_pct = round((extra_trips / max(1.0, float(weekly_fleet_trip_capacity))) * 100.0, 2)

    sel_sum = sum(grade_shares.get(g, 0.0) for g in selected_grades) or 1.0
    grade_gross = {
        g: round(gross * (grade_shares.get(g, 0.0) / sel_sum), 1)
        for g in selected_grades
    }

    return {
        "new_station_gross_weekly_delivery_l": round(gross, 1),
        "incumbent_delivery_reduction_l": round(inc_reduction, 1),
        "net_depot_throughput_delta_l": round(net_delta, 1),
        "reconciliation_check": "PASS" if recon_ok else "FAIL",
        "grade_gross_weekly_delivery_l": grade_gross,
        "depot_to_candidate_minutes": round(float(depot_to_candidate_min), 2),
        "mean_effective_payload_l": round(payload, 1),
        "extra_weekly_trips_estimate": extra_trips,
        "fleet_utilization_delta_pct": util_delta_pct,
        "estimation_method": "FAST_MARGINAL_ROUTE_ESTIMATE",
        "exact_vrp_reoptimization": "NOT_RUN",
    }


def _compute_peak_queue(pools: list[PoolSpec], hourly_arrivals: list[dict[str, float]]) -> dict[str, Any]:
    worst_u = -1.0
    worst_hr = 7
    worst_state = "IDLE"
    worst_wait: float | None = None
    worst_status = "GREEN"
    unstable_hours = 0
    for hr, arr in enumerate(hourly_arrivals):
        q = evaluate_station_pools(pools, arr, active_grade_filter="ALL")
        if q.queue_state == "UNSTABLE":
            unstable_hours += 1
        u = q.utilization if q.utilization is not None else -1.0
        if u > worst_u:
            worst_u = u
            worst_hr = hr
            worst_state = q.queue_state
            worst_wait = q.wait_time_minutes
            worst_status = q.status
    return {
        "peak_hour_local": worst_hr,
        "peak_utilization": round(max(0.0, worst_u), 5),
        "peak_utilization_pct": round(max(0.0, worst_u) * 100.0, 2),
        "status": worst_status,
        "queue_state": worst_state,
        "estimated_wait_min": round(worst_wait, 3) if worst_wait is not None else None,
        "unstable_hours_per_day": unstable_hours,
    }


def run_what_if_simulation(
    session: Session,
    graph: DirectedRoadGraph,
    cache: SimulationBaselineCache,
    req_dict: dict[str, Any],
    upda_portal_url: str = "https://planning.bh/en/",
) -> dict[str, Any]:
    """Execute full synchronous What-If simulation using cached SCC baseline matrices."""
    site = req_dict["candidate_site"]
    design = req_dict["design"]
    opts = req_dict["model_options"]

    input_hash = hashlib.sha256(
        json.dumps({"model_version": MODEL_VERSION, "request": req_dict}, sort_keys=True).encode("utf-8")
    ).hexdigest()

    snap = snap_point_to_road(
        session,
        longitude=float(site["longitude"]),
        latitude=float(site["latitude"]),
        max_distance_m=float(site.get("snap_max_distance_m", 150.0)),
        require_truck_access=True,
    )
    if not snap.snapped or snap.snapped_x is None or snap.snapped_y is None:
        return {
            "status": "REJECTED",
            "input_hash": input_hash,
            "candidate_site": {
                "snapped": False,
                "input_location": {"longitude": float(site["longitude"]), "latitude": float(site["latitude"])},
                "snapped_location": None,
                "snap_offset_m": None,
                "road_class": None,
                "road_name": None,
                "confidence": None,
                "routing_accessible": False,
                "rejection_reason": snap.rejection_reason,
            },
            "demand_shift": None,
            "queue_relief": None,
            "tanker_impact": None,
            "economics": None,
            "zoning": {"status": "Unverified", "upda_portal_url": upda_portal_url},
            "assumptions": {"model_version": MODEL_VERSION, "all_values_are_estimates": True},
        }

    cong_mult = float(opts.get("urban_congestion_multiplier", DEFAULT_URBAN_CONGESTION_MULTIPLIER))
    huff_params = HuffParams(
        alpha=float(opts.get("huff_alpha", 1.0)),
        travel_time_half_decay_minutes=float(opts.get("travel_time_half_decay_minutes", 5.0)),
        urban_congestion_multiplier=cong_mult,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
        outside_option_attractiveness=float(opts.get("outside_option_attractiveness", 0.65)),
    )

    # Reuse cached baseline travel-time matrix at default congestion multiplier (1.6).
    if abs(cong_mult - DEFAULT_URBAN_CONGESTION_MULTIPLIER) < 1e-6:
        baseline_t_mat = cache.baseline_t_mat
    else:
        baseline_t_mat = graph.reverse_travel_time_matrix_xy(
            cache.station_xy,
            cache.cell_xy,
            congestion_multiplier=cong_mult,
            local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
        )

    # Single reverse Dijkstra on adjacency.T for candidate -> 539 cells.
    cand_xy = (snap.snapped_x, snap.snapped_y)
    cand_t_vec = graph.reverse_travel_time_matrix_xy(
        [cand_xy],
        cache.cell_xy,
        congestion_multiplier=cong_mult,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    )[0]

    oh = design["operating_hours"]
    open_hours_per_day = compute_open_hours_per_day(oh["days"], oh["open"], oh["close"])
    gas_servers = int(design["gasoline_servers"])
    diesel_servers = int(design["diesel_servers"])
    fuel_grades: list[str] = list(design["fuel_grades"])
    cand_attr = station_attractiveness(
        effective_servers=float(gas_servers + diesel_servers),
        grade_count=len(fuel_grades),
        open_hours_per_day=open_hours_per_day,
    )

    m_i = calibrate_cell_potential_weekly_l(
        cache.demand_indices,
        baseline_t_mat,
        cache.baseline_attractiveness,
        cache.total_network_weekly_l,
        huff_params,
    )
    huff_res = evaluate_huff_intervention(
        cell_potential_weekly_l=m_i,
        baseline_t_mat=baseline_t_mat,
        baseline_attractiveness=cache.baseline_attractiveness,
        candidate_t_vec=cand_t_vec,
        candidate_attractiveness=cand_attr,
        params=huff_params,
    )

    # Affected incumbent impacts (with coordinates for MapLibre demand-shift flow lines).
    station_impacts = sorted(
        [
            {
                "station_code": st["station_code"],
                "name": st["name"],
                "longitude": float(st["lon"]),
                "latitude": float(st["lat"]),
                "volume_before_weekly_l": round(float(bef), 1),
                "volume_after_weekly_l": round(float(aft), 1),
                "volume_change_weekly_l": round(float(delta), 1),
                "volume_change_pct": round((float(delta) / float(bef) * 100.0) if bef > 0 else 0.0, 2),
                "post_volume_ratio": round((float(aft) / float(bef)) if bef > 0 else 1.0, 5),
            }
            for st, bef, aft, delta in zip(
                cache.stations,
                huff_res.incumbent_volume_before_l,
                huff_res.incumbent_volume_after_l,
                huff_res.incumbent_volume_deltas_l,
            )
        ],
        key=lambda r: r["volume_change_weekly_l"],
    )

    # Exact Phase 1 M/M/c queue recalculation for top affected incumbents + new station.
    affected_queues: list[dict[str, Any]] = []
    for st, bef, aft in zip(cache.stations, huff_res.incumbent_volume_before_l, huff_res.incumbent_volume_after_l):
        if bef <= 0:
            continue
        ratio = float(aft) / float(bef)
        if abs(1.0 - ratio) < 0.005:
            continue
        q_before = _compute_peak_queue(st["pools"], st["weekday_hourly_arrivals"])
        post_arrivals = [{g: v * ratio for g, v in hr.items()} for hr in st["weekday_hourly_arrivals"]]
        q_after = _compute_peak_queue(st["pools"], post_arrivals)
        wait_change = (
            round(q_after["estimated_wait_min"] - q_before["estimated_wait_min"], 3)
            if (q_before["estimated_wait_min"] is not None and q_after["estimated_wait_min"] is not None)
            else None
        )
        affected_queues.append(
            {
                "station_code": st["station_code"],
                "name": st["name"],
                "before_peak_utilization_pct": q_before["peak_utilization_pct"],
                "after_peak_utilization_pct": q_after["peak_utilization_pct"],
                "utilization_change_pct": round(q_after["peak_utilization_pct"] - q_before["peak_utilization_pct"], 2),
                "before_queue_state": q_before["queue_state"],
                "after_queue_state": q_after["queue_state"],
                "before_wait_min": q_before["estimated_wait_min"],
                "after_wait_min": q_after["estimated_wait_min"],
                "wait_change_min": wait_change,
                "stabilized_from_unstable": q_before["queue_state"] == "UNSTABLE" and q_after["queue_state"] != "UNSTABLE",
            }
        )
    affected_queues.sort(key=lambda x: x["utilization_change_pct"])

    # New station pool specification (AD-006 shared gasoline pool + optional dedicated Diesel pool).
    new_pools: list[PoolSpec] = []
    gas_grades = tuple(g for g in ("91", "95") if g in fuel_grades)
    if gas_grades and gas_servers > 0:
        new_pools.append(
            PoolSpec(
                pool_code="GASOLINE_SHARED",
                pool_type="SHARED_MULTI_GRADE" if len(gas_grades) > 1 else "DEDICATED_GRADE",
                effective_servers=gas_servers,
                mean_service_minutes=DEFAULT_MEAN_GAS_SERVICE_MIN,
                fuel_grades=gas_grades,
            )
        )
    if "DIESEL" in fuel_grades and diesel_servers > 0:
        new_pools.append(
            PoolSpec(
                pool_code="DIESEL_DEDICATED",
                pool_type="DEDICATED_GRADE",
                effective_servers=diesel_servers,
                mean_service_minutes=DEFAULT_MEAN_DIESEL_SERVICE_MIN,
                fuel_grades=("DIESEL",),
            )
        )

    avg_station_weekly = cache.total_network_weekly_l / max(1, len(cache.stations))
    cand_scale = (huff_res.candidate_weekly_volume_l / avg_station_weekly) if avg_station_weekly > 0 else 0.0
    # Scale hourly arrival shape to open hours factor so shorter hours concentrate or reduce arrivals properly.
    hours_active_ratio = max(0.25, open_hours_per_day / 20.0)
    cand_hourly = [
        {
            g: (
                float(np.mean([st["weekday_hourly_arrivals"][h].get(g, 0.0) for st in cache.stations]))
                * (cand_scale / hours_active_ratio)
                if g in fuel_grades
                else 0.0
            )
            for g in ("91", "95", "DIESEL")
        }
        for h in range(24)
    ]
    new_station_q = _compute_peak_queue(new_pools, cand_hourly)

    # Fast depot -> candidate drive time via SCC road graph.
    pair_t, _ = graph.pair_time_and_distance_matrices_xy(
        [cache.depot_xy, cand_xy],
        congestion_multiplier=cong_mult,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    )
    depot_to_cand_min = float(pair_t[0, 1])

    tanker_impact = estimate_fast_marginal_tanker_impact(
        weekly_candidate_l=huff_res.candidate_weekly_volume_l,
        cannibalized_weekly_l=huff_res.cannibalized_weekly_volume_l,
        net_new_weekly_l=huff_res.net_new_weekly_volume_l,
        depot_to_candidate_min=depot_to_cand_min,
        mean_effective_payload_l=cache.fleet_mean_effective_payload_l,
        weekly_fleet_trip_capacity=cache.weekly_fleet_trip_capacity,
        grade_shares=cache.grade_shares,
        selected_grades=fuel_grades,
    )

    econ_out = None
    if opts.get("include_economics", True):
        cap_c, opex_c, maint_c = DEFAULT_OPTION_COSTS["NEW_STATION"]
        econ = evaluate_investment_economics(
            incremental_weekly_liters=max(0.0, huff_res.net_new_weekly_volume_l),
            inputs=EconomicsInputs(cap_c, opex_c, maint_c),
            volume_basis_note="STRICTLY net-new captured litres (cannibalized incumbent volume excluded).",
        )
        econ_out = asdict(econ)

    return {
        "status": "COMPLETED",
        "input_hash": input_hash,
        "candidate_site": {
            "snapped": True,
            "input_location": {"longitude": float(site["longitude"]), "latitude": float(site["latitude"])},
            "snapped_location": {"longitude": snap.snapped_longitude, "latitude": snap.snapped_latitude},
            "snap_offset_m": snap.offset_m,
            "road_class": snap.road_class,
            "road_name": snap.road_name,
            "confidence": snap.confidence,
            "routing_accessible": snap.routing_accessible,
            "rejection_reason": None,
        },
        "demand_shift": {
            "weekly_candidate_volume_l": round(huff_res.candidate_weekly_volume_l, 1),
            "cannibalized_weekly_volume_l": round(huff_res.cannibalized_weekly_volume_l, 1),
            "net_new_weekly_volume_l": round(huff_res.net_new_weekly_volume_l, 1),
            "outside_option_share_before": round(huff_res.outside_option_share_before, 4),
            "outside_option_share_after": round(huff_res.outside_option_share_after, 4),
            "conservation_error_rel": huff_res.conservation_error_rel,
            "conservation_check": huff_res.conservation_check,
            "open_hours_per_day": open_hours_per_day,
            "candidate_attractiveness": round(cand_attr, 4),
            "station_impacts": station_impacts[:10],
            "all_station_ratios": {r["station_code"]: r["post_volume_ratio"] for r in station_impacts},
        },
        "queue_relief": {
            "affected_stations": affected_queues[:8],
            "new_station": new_station_q,
        },
        "tanker_impact": tanker_impact,
        "economics": econ_out,
        "zoning": {"status": "Unverified", "upda_portal_url": upda_portal_url},
        "assumptions": {
            "model_version": MODEL_VERSION,
            "queue_model": "M/M/c (AD-006 shared gasoline pool)",
            "gravity_model": "Huff_with_outside_option (AD-002)",
            "urban_congestion_multiplier": cong_mult,
            "local_access_speed_kph": DEFAULT_LOCAL_ACCESS_SPEED_KPH,
            "huff_alpha": huff_params.alpha,
            "travel_time_half_decay_minutes": huff_params.travel_time_half_decay_minutes,
            "outside_option_attractiveness": huff_params.outside_option_attractiveness,
            "open_hours_per_day": open_hours_per_day,
            "tanker_estimation": "FAST_MARGINAL_ROUTE_ESTIMATE",
            "economics_basis": {
                "margin_bhd_per_l": econ_out["contribution_margin_bhd_per_l"] if econ_out else None,
                "new_station_break_even_weekly_l": econ_out["break_even_weekly_liters"] if econ_out else None,
            },
            "all_values_are_estimates": True,
        },
    }
