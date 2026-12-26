"""Expand vs. Build Advisor & Low-Sales Reality Check endpoints."""
from __future__ import annotations

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from fuelnet.api.v1.data_loaders import load_demand_cells, load_stations_for_analytics
from fuelnet.api.v1.helpers import build_meta
from fuelnet.config.settings import get_settings
from fuelnet.domain.geography.road_graph import (
    DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    DEFAULT_URBAN_CONGESTION_MULTIPLIER,
    DirectedRoadGraph,
)
from fuelnet.domain.geography.snapping import snap_point_to_road
from fuelnet.repositories.db import get_db
from fuelnet.schemas.phase2 import (
    AdvisorAlternativesResponse,
    AdvisorCompareRequest,
    AdvisorCompareResponse,
)
from fuelnet.services.advisor import MODEL_VERSION as ADVISOR_MODEL_VERSION
from fuelnet.services.advisor import compare_three_options, evaluate_reality_check
from fuelnet.services.coverage import CoverageParams, compute_coverage_gap
from fuelnet.services.gravity import HuffParams
from fuelnet.services.queueing import evaluate_station_pools

router = APIRouter(prefix="/advisor", tags=["advisor"])


def _get_graph(request: Request) -> DirectedRoadGraph:
    graph: DirectedRoadGraph | None = getattr(request.app.state, "road_graph", None)
    if graph is None or not graph.is_loaded:
        raise HTTPException(status_code=503, detail="In-memory directed road graph is not loaded")
    return graph


@router.get("/alternatives", response_model=AdvisorAlternativesResponse)
def advisor_alternatives(
    request: Request,
    scenario_id: str | None = Query(None),
    urban_congestion_multiplier: float = Query(DEFAULT_URBAN_CONGESTION_MULTIPLIER, gt=0.5, le=4.0),
    station_low_demand_threshold: float = Query(0.40, ge=0.0, le=1.0),
    db: Session = Depends(get_db),
) -> AdvisorAlternativesResponse:
    graph = _get_graph(request)
    settings = get_settings()
    sid = scenario_id or settings.default_scenario_id
    cells = load_demand_cells(db)
    stations = load_stations_for_analytics(db, sid)
    if not cells or not stations:
        raise HTTPException(status_code=404, detail="Seeded cells or stations not found")

    cov_params = CoverageParams(
        urban_congestion_multiplier=urban_congestion_multiplier,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
    )
    station_xy = [(float(s["x"]), float(s["y"])) for s in stations]
    cell_xy = [(float(c["cx"]), float(c["cy"])) for c in cells]
    t_mat = graph.reverse_travel_time_matrix_xy(
        station_xy, cell_xy,
        congestion_multiplier=cov_params.urban_congestion_multiplier,
        local_access_speed_kph=cov_params.local_access_speed_kph,
    )
    cov = compute_coverage_gap(
        population_density=np.array([float(c["population_density"] or 0.0) for c in cells]),
        road_exposure_index=np.array([float(c["road_exposure_index"] or 0.0) for c in cells]),
        station_effective_servers=np.array([float(s["total_servers"]) for s in stations]),
        travel_time_station_to_cell_min=t_mat,
        params=cov_params,
    )

    reality_inputs = []
    for i, st in enumerate(stations):
        # Nearest demand cell to station gives local demand & coverage context.
        nearest_cell_idx = int(np.argmin(t_mat[i]))
        peak_util = -1.0
        peak_state = "IDLE"
        peak_wait = None
        for hr in range(24):
            q = evaluate_station_pools(st["pools"], st["weekday_hourly_arrivals"][hr], active_grade_filter="ALL")
            u = q.utilization if q.utilization is not None else -1.0
            if u > peak_util:
                peak_util = u
                peak_state = q.queue_state
                peak_wait = q.wait_time_minutes
        reality_inputs.append(
            {
                "station_code": st["station_code"],
                "name": st["name"],
                "cluster": st["cluster"],
                "governorate_code": st["governorate_code"],
                "weekly_liters_sold": round(float(st["weekly_liters_sold"]), 1),
                "demand_index": round(float(cov.demand_index[nearest_cell_idx]), 3),
                "coverage_index": round(float(cov.coverage_index[nearest_cell_idx]), 3),
                "nearest_cell_code": cells[nearest_cell_idx]["cell_code"],
                "peak_utilization": round(max(0.0, peak_util), 4),
                "peak_utilization_pct": round(max(0.0, peak_util) * 100.0, 1),
                "peak_queue_state": peak_state,
                "peak_wait_min": round(peak_wait, 2) if peak_wait is not None else None,
            }
        )

    reality_checks = evaluate_reality_check(
        reality_inputs,
        cov_params,
        station_low_demand_threshold=station_low_demand_threshold,
    )

    top_order = np.argsort(-cov.coverage_gap_index)[:10]
    top_cells = [
        {
            "cell_code": cells[int(idx)]["cell_code"],
            "governorate_code": cells[int(idx)]["governorate_code"],
            "demand_index": round(float(cov.demand_index[int(idx)]), 3),
            "coverage_index": round(float(cov.coverage_index[int(idx)]), 3),
            "coverage_gap_index": round(float(cov.coverage_gap_index[int(idx)]), 2),
            "classification": cov.classifications[int(idx)],
            "longitude": round(float(cells[int(idx)]["lon"]), 6),
            "latitude": round(float(cells[int(idx)]["lat"]), 6),
        }
        for idx in top_order
    ]

    return AdvisorAlternativesResponse(
        meta=build_meta(
            db,
            model_version=ADVISOR_MODEL_VERSION,
            scenario_id=sid,
            extra_assumptions={
                "urban_congestion_multiplier": cov_params.urban_congestion_multiplier,
                "local_access_speed_kph": cov_params.local_access_speed_kph,
                "coverage_half_decay_minutes": cov_params.travel_time_half_decay_minutes,
                "low_demand_threshold": cov_params.low_demand_threshold,
                "station_low_demand_threshold": station_low_demand_threshold,
                "high_demand_threshold": cov_params.high_demand_threshold,
                "low_coverage_threshold": cov_params.low_coverage_threshold,
            },
        ),
        data={
            "reality_checks": reality_checks,
            "top_underserved_cells": top_cells,
            "coverage_counts": cov.counts,
        },
    )


@router.post("/compare", response_model=AdvisorCompareResponse)
def advisor_compare(
    payload: AdvisorCompareRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AdvisorCompareResponse:
    graph = _get_graph(request)
    settings = get_settings()
    sid = settings.default_scenario_id
    cells = load_demand_cells(db)
    stations = load_stations_for_analytics(db, sid)
    if not cells or not stations:
        raise HTTPException(status_code=404, detail="Seeded cells or stations not found")

    target_idx = next(
        (i for i, s in enumerate(stations) if s["station_code"].upper() == payload.station_code.upper()),
        None,
    )
    if target_idx is None:
        raise HTTPException(status_code=404, detail=f"Station '{payload.station_code}' not found")

    huff_params = HuffParams(
        alpha=payload.huff_alpha,
        travel_time_half_decay_minutes=payload.travel_time_half_decay_minutes,
        urban_congestion_multiplier=payload.urban_congestion_multiplier,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
        outside_option_attractiveness=payload.outside_option_attractiveness,
    )
    cov_params = CoverageParams(
        urban_congestion_multiplier=payload.urban_congestion_multiplier,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
        travel_time_half_decay_minutes=payload.travel_time_half_decay_minutes,
    )

    station_xy = [(float(s["x"]), float(s["y"])) for s in stations]
    cell_xy = [(float(c["cx"]), float(c["cy"])) for c in cells]
    baseline_t_mat = graph.reverse_travel_time_matrix_xy(
        station_xy, cell_xy,
        congestion_multiplier=huff_params.urban_congestion_multiplier,
        local_access_speed_kph=huff_params.local_access_speed_kph,
    )
    cov = compute_coverage_gap(
        population_density=np.array([float(c["population_density"] or 0.0) for c in cells]),
        road_exposure_index=np.array([float(c["road_exposure_index"] or 0.0) for c in cells]),
        station_effective_servers=np.array([float(s["total_servers"]) for s in stations]),
        travel_time_station_to_cell_min=baseline_t_mat,
        params=cov_params,
    )

    # Determine candidate site for Option C (explicit coords -> explicit cell -> top CGI cell)
    if payload.candidate_longitude is not None and payload.candidate_latitude is not None:
        cand_lon, cand_lat = payload.candidate_longitude, payload.candidate_latitude
        cell_ref = "CUSTOM_COORDS"
    elif payload.candidate_cell_code:
        match_cell = next((c for c in cells if c["cell_code"] == payload.candidate_cell_code), None)
        if match_cell is None:
            raise HTTPException(status_code=404, detail=f"Cell '{payload.candidate_cell_code}' not found")
        cand_lon, cand_lat = float(match_cell["lon"]), float(match_cell["lat"])
        cell_ref = match_cell["cell_code"]
    else:
        best_idx = int(np.argmax(cov.coverage_gap_index))
        cand_lon, cand_lat = float(cells[best_idx]["lon"]), float(cells[best_idx]["lat"])
        cell_ref = cells[best_idx]["cell_code"]

    snap = snap_point_to_road(db, cand_lon, cand_lat, max_distance_m=600.0, require_truck_access=True)
    if not snap.snapped or snap.snapped_x is None or snap.snapped_y is None:
        raise HTTPException(status_code=422, detail=f"Candidate site could not snap to road: {snap.rejection_reason}")

    cand_t_vec = graph.reverse_travel_time_matrix_xy(
        [(snap.snapped_x, snap.snapped_y)],
        cell_xy,
        congestion_multiplier=huff_params.urban_congestion_multiplier,
        local_access_speed_kph=huff_params.local_access_speed_kph,
    )[0]

    result = compare_three_options(
        target_idx=target_idx,
        station_records=stations,
        demand_indices=cov.demand_index,
        baseline_t_mat=baseline_t_mat,
        candidate_t_vec=cand_t_vec,
        candidate_site_meta={
            "source_cell_code": cell_ref,
            "snapped_longitude": snap.snapped_longitude,
            "snapped_latitude": snap.snapped_latitude,
            "road_class": snap.road_class,
            "road_name": snap.road_name,
            "snap_offset_m": snap.offset_m,
            "snap_confidence": snap.confidence,
        },
        huff_params=huff_params,
        service_time_reduction_pct=payload.service_time_reduction_pct,
        extra_gasoline_servers=payload.extra_gasoline_servers,
        extra_diesel_servers=payload.extra_diesel_servers,
        extra_tank_capacity_l_by_grade=payload.extra_tank_capacity_l_by_grade,
        candidate_gasoline_servers=payload.candidate_gasoline_servers,
        candidate_diesel_servers=payload.candidate_diesel_servers,
        margin_bhd_per_l=payload.margin_bhd_per_l,
        discount_rate=payload.discount_rate,
        horizon_years=payload.horizon_years,
        target_max_utilization=payload.target_max_utilization,
        target_max_wait_minutes=payload.target_max_wait_minutes,
    )

    return AdvisorCompareResponse(
        meta=build_meta(
            db,
            model_version=ADVISOR_MODEL_VERSION,
            scenario_id=sid,
            extra_assumptions={
                **result["shared_assumptions"],
                "travel_time_consistency": "Coverage Gap and Huff Gravity share the exact same SCC road matrix, urban_congestion_multiplier, and local_access_speed_kph.",
                "npv_basis": "Option C NPV uses strictly net-new captured litres (cannibalized volume excluded).",
            },
        ),
        data=result,
    )
