"""Coverage Gap Index endpoint (`GET /api/v1/network/coverage`)."""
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
from fuelnet.repositories.db import get_db
from fuelnet.schemas.phase2 import CoverageResponse
from fuelnet.services.coverage import MODEL_VERSION as COVERAGE_MODEL_VERSION
from fuelnet.services.coverage import CoverageParams, compute_coverage_gap

router = APIRouter(prefix="/network", tags=["coverage"])


@router.get("/coverage", response_model=CoverageResponse)
def network_coverage(
    request: Request,
    scenario_id: str | None = Query(None),
    population_weight: float = Query(0.65, ge=0.0, le=1.0),
    road_weight: float = Query(0.35, ge=0.0, le=1.0),
    travel_time_half_decay_minutes: float = Query(5.0, gt=0.5, le=30.0),
    catchment_cutoff_minutes: float = Query(10.0, gt=1.0, le=45.0),
    urban_congestion_multiplier: float = Query(DEFAULT_URBAN_CONGESTION_MULTIPLIER, gt=0.5, le=4.0),
    db: Session = Depends(get_db),
) -> CoverageResponse:
    if abs((population_weight + road_weight) - 1.0) > 1e-3:
        raise HTTPException(status_code=400, detail="population_weight + road_weight must equal 1.0")

    graph: DirectedRoadGraph | None = getattr(request.app.state, "road_graph", None)
    if graph is None or not graph.is_loaded:
        raise HTTPException(status_code=503, detail="In-memory directed road graph is not loaded")

    settings = get_settings()
    sid = scenario_id or settings.default_scenario_id
    cells = load_demand_cells(db)
    stations = load_stations_for_analytics(db, sid)
    if not cells or not stations:
        raise HTTPException(status_code=404, detail="Demand cells or stations not found; run seed-demo.")

    params = CoverageParams(
        population_weight=population_weight,
        road_weight=road_weight,
        urban_congestion_multiplier=urban_congestion_multiplier,
        local_access_speed_kph=DEFAULT_LOCAL_ACCESS_SPEED_KPH,
        travel_time_half_decay_minutes=travel_time_half_decay_minutes,
        catchment_cutoff_minutes=catchment_cutoff_minutes,
    )

    station_xy = [(float(s["x"]), float(s["y"])) for s in stations]
    cell_xy = [(float(c["cx"]), float(c["cy"])) for c in cells]
    t_mat = graph.reverse_travel_time_matrix_xy(
        station_xy,
        cell_xy,
        congestion_multiplier=params.urban_congestion_multiplier,
        local_access_speed_kph=params.local_access_speed_kph,
    )

    res = compute_coverage_gap(
        population_density=np.array([float(c["population_density"] or 0.0) for c in cells]),
        road_exposure_index=np.array([float(c["road_exposure_index"] or 0.0) for c in cells]),
        station_effective_servers=np.array([float(s["total_servers"]) for s in stations]),
        travel_time_station_to_cell_min=t_mat,
        params=params,
    )

    features = []
    for i, c in enumerate(cells):
        features.append(
            {
                "type": "Feature",
                "geometry": c["geometry"],
                "properties": {
                    "cell_id": c["cell_code"],
                    "governorate_code": c["governorate_code"],
                    "area_km2": float(c["area_km2"]),
                    "population_estimate": float(c["population_estimate"]),
                    "population_rank": round(float(res.population_rank[i]), 4),
                    "road_rank": round(float(res.road_rank[i]), 4),
                    "demand_index": round(float(res.demand_index[i]), 4),
                    "coverage_index": round(float(res.coverage_index[i]), 4),
                    "coverage_gap_index": round(float(res.coverage_gap_index[i]), 2),
                    "nearest_station_minutes": round(float(res.nearest_station_minutes[i]), 2),
                    "classification": res.classifications[i],
                    "confidence": float(c["confidence"] or 0.45),
                },
            }
        )

    return CoverageResponse(
        meta=build_meta(
            db,
            model_version=COVERAGE_MODEL_VERSION,
            scenario_id=sid,
            extra_assumptions={
                "coverage_model": "CGI = 100 * D_g * (1 - C_g)",
                "population_weight": params.population_weight,
                "road_weight": params.road_weight,
                "travel_time_half_decay_minutes": params.travel_time_half_decay_minutes,
                "catchment_cutoff_minutes": params.catchment_cutoff_minutes,
                "urban_congestion_multiplier": params.urban_congestion_multiplier,
                "local_access_speed_kph": params.local_access_speed_kph,
                "single_station_cap": params.single_station_cap,
                "routing_graph_scc_nodes": graph.metadata().scc_node_count,
            },
        ),
        summary={
            "cell_count": len(cells),
            "counts": res.counts,
            "max_cgi": round(float(np.max(res.coverage_gap_index)), 2) if cells else 0.0,
            "mean_cgi": round(float(np.mean(res.coverage_gap_index)), 2) if cells else 0.0,
        },
        features=features,
    )
