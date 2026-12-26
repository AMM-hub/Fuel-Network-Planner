"""Phase 1 network endpoints: metadata, governorates, roads, and station load map."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from fuelnet.api.v1.helpers import (
    build_meta,
    load_station_pools,
    pool_result_to_schema,
    summary_grades_to_schema,
)
from fuelnet.config.settings import get_settings
from fuelnet.repositories.db import get_db
from fuelnet.schemas.network import (
    GeoJSONFeatureCollection,
    GeoJSONPoint,
    NetworkLoadResponse,
    NetworkLoadSummary,
    NetworkMetadataResponse,
    StationLoadFeature,
    StationLoadProperties,
)
from fuelnet.services.queueing import evaluate_station_pools

router = APIRouter(prefix="/network", tags=["network"])
LOCAL_TZ = ZoneInfo("Asia/Bahrain")
VALID_GRADES = {"ALL", "91", "95", "DIESEL"}
VALID_DAY_TYPES = {"weekday", "weekend"}


@router.get("/metadata", response_model=NetworkMetadataResponse)
def network_metadata(
    request: Request,
    scenario_id: str | None = Query(None),
    db: Session = Depends(get_db),
) -> NetworkMetadataResponse:
    meta = build_meta(db, scenario_id=scenario_id)
    road_graph = getattr(request.app.state, "road_graph", None)
    graph_meta = road_graph.metadata_dict() if road_graph is not None else {"loaded": False}

    cluster_rows = db.execute(
        text(
            """
            SELECT cluster_code, COUNT(*) AS station_count
            FROM fnp.stations
            GROUP BY cluster_code
            ORDER BY cluster_code
            """
        )
    ).mappings().all()

    gov_count = db.execute(text("SELECT COUNT(*) FROM fnp.governorates")).scalar_one()
    hex_count = db.execute(text("SELECT COUNT(*) FROM fnp.demand_cells")).scalar_one()
    fleet_count = db.execute(text("SELECT COUNT(*) FROM fnp.fleet_vehicles")).scalar_one()
    depot_count = db.execute(text("SELECT COUNT(*) FROM fnp.depots")).scalar_one()

    return NetworkMetadataResponse(
        meta=meta,
        data={
            "road_graph": graph_meta,
            "governorate_count": int(gov_count),
            "demand_cell_count": int(hex_count),
            "depot_count": int(depot_count),
            "fleet_vehicle_count": int(fleet_count),
            "clusters": [
                {"cluster_code": r["cluster_code"], "station_count": int(r["station_count"])}
                for r in cluster_rows
            ],
            "osm_attribution": "© OpenStreetMap contributors (ODbL 1.0)",
        },
    )


@router.get("/governorates", response_model=GeoJSONFeatureCollection)
def network_governorates(db: Session = Depends(get_db)) -> GeoJSONFeatureCollection:
    rows = db.execute(
        text(
            """
            SELECT
                code,
                display_name,
                population_reference,
                is_synthetic_boundary,
                ST_AsGeoJSON(ST_Transform(geom, 4326))::jsonb AS geometry
            FROM fnp.governorates
            ORDER BY code
            """
        )
    ).mappings().all()

    features = [
        {
            "type": "Feature",
            "geometry": r["geometry"],
            "properties": {
                "code": r["code"],
                "display_name": r["display_name"],
                "population_reference": float(r["population_reference"]),
                "is_synthetic_boundary": bool(r["is_synthetic_boundary"]),
            },
        }
        for r in rows
    ]
    return GeoJSONFeatureCollection(
        meta=build_meta(
            db,
            model_version="geo-1.0.0",
            extra_assumptions={"boundary_note": "Bahrain ADM1 governorate land coastlines from geoBoundaries gbOpen (ODbL 1.0, OpenStreetMap-derived)."},
        ),
        features=features,
    )


@router.get("/roads", response_model=GeoJSONFeatureCollection)
def network_roads(
    road_class: str | None = Query(None, description="Comma-separated road classes"),
    bbox: str | None = Query(None, description="minLon,minLat,maxLon,maxLat"),
    limit: int = Query(5000, ge=1, le=20000),
    db: Session = Depends(get_db),
) -> GeoJSONFeatureCollection:
    conditions = ["1=1"]
    params: dict[str, Any] = {"limit": limit}

    if road_class:
        classes = [c.strip() for c in road_class.split(",") if c.strip()]
        if classes:
            conditions.append("rs.road_class = ANY(:classes)")
            params["classes"] = classes

    if bbox:
        try:
            min_lon, min_lat, max_lon, max_lat = (float(p.strip()) for p in bbox.split(","))
        except Exception as exc:
            raise HTTPException(status_code=400, detail="bbox must be minLon,minLat,maxLon,maxLat") from exc
        conditions.append(
            "rs.geom && ST_Transform(ST_MakeEnvelope(:min_lon, :min_lat, :max_lon, :max_lat, 4326), 32639)"
        )
        params.update(min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat)

    sql = text(
        f"""
        SELECT
            rs.id,
            rs.road_class,
            rs.road_name,
            rs.speed_kph,
            rs.length_m,
            rs.one_way,
            rs.truck_access,
            ST_AsGeoJSON(ST_Transform(rs.geom, 4326))::jsonb AS geometry
        FROM fnp.road_segments rs
        WHERE {' AND '.join(conditions)}
        ORDER BY rs.id
        LIMIT :limit
        """
    )
    rows = db.execute(sql, params).mappings().all()
    features = [
        {
            "type": "Feature",
            "geometry": r["geometry"],
            "properties": {
                "id": int(r["id"]),
                "road_class": r["road_class"],
                "road_name": r["road_name"],
                "speed_kph": float(r["speed_kph"]),
                "length_m": float(r["length_m"]),
                "one_way": int(r["one_way"]),
                "truck_access": bool(r["truck_access"]),
            },
        }
        for r in rows
    ]
    return GeoJSONFeatureCollection(
        meta=build_meta(
            db,
            model_version="osm-roads-1.0.0",
            extra_assumptions={
                "attribution": "© OpenStreetMap contributors (ODbL 1.0)",
                "fuel_station_pois_imported": False,
            },
        ),
        features=features,
    )


@router.get("/load", response_model=NetworkLoadResponse)
def network_load(
    scenario_id: str | None = Query(None),
    at: datetime | None = Query(None, description="ISO timestamp in Asia/Bahrain or UTC"),
    hour: int | None = Query(None, ge=0, le=23),
    day_type: str | None = Query(None, description="weekday or weekend"),
    fuel_grade: str = Query("ALL", description="ALL, 91, 95, or DIESEL"),
    cluster: str | None = Query(None),
    db: Session = Depends(get_db),
) -> NetworkLoadResponse:
    settings = get_settings()
    sid = scenario_id or settings.default_scenario_id

    grade_filter = fuel_grade.upper()
    if grade_filter not in VALID_GRADES:
        raise HTTPException(status_code=400, detail=f"fuel_grade must be one of {sorted(VALID_GRADES)}")

    # Derive Asia/Bahrain hour and weekday/weekend cohort from `at` or explicit params.
    if at is not None:
        local_dt = at.astimezone(LOCAL_TZ) if at.tzinfo is not None else at.replace(tzinfo=LOCAL_TZ)
        target_hour = local_dt.hour if hour is None else hour
        derived_day_type = "weekend" if local_dt.weekday() in (4, 5) else "weekday"
        target_day_type = day_type.lower() if day_type else derived_day_type
    else:
        target_hour = 8 if hour is None else hour
        target_day_type = day_type.lower() if day_type else "weekday"

    if target_day_type not in VALID_DAY_TYPES:
        raise HTTPException(status_code=400, detail="day_type must be 'weekday' or 'weekend'")

    station_conds = ["s.scenario_id = :sid"]
    station_params: dict[str, Any] = {"sid": sid}
    if cluster:
        station_conds.append("s.cluster_code = :cluster")
        station_params["cluster"] = cluster.upper()

    station_rows = db.execute(
        text(
            f"""
            SELECT
                s.id::text AS id,
                s.station_code,
                s.display_name,
                s.cluster_code,
                s.governorate_code,
                s.snap_offset_m,
                s.snap_confidence,
                rs.road_class AS snapped_road_class,
                rs.road_name AS snapped_road_name,
                ST_X(ST_Transform(s.geom, 4326)) AS lon,
                ST_Y(ST_Transform(s.geom, 4326)) AS lat
            FROM fnp.stations s
            LEFT JOIN fnp.road_segments rs ON rs.id = s.snapped_road_segment_id
            WHERE {' AND '.join(station_conds)}
            ORDER BY s.station_code
            """
        ),
        station_params,
    ).mappings().all()

    if not station_rows:
        raise HTTPException(status_code=404, detail=f"No stations found for scenario_id='{sid}'")

    station_ids = [r["id"] for r in station_rows]
    pools_by_station = load_station_pools(db, station_ids)

    # PostgreSQL DOW: 0=Sun, 5=Fri, 6=Sat -> Bahrain weekend is Fri(5)/Sat(6).
    is_weekend_sql = (
        "EXTRACT(DOW FROM (sh.hour_start AT TIME ZONE 'Asia/Bahrain')) IN (5, 6)"
        if target_day_type == "weekend"
        else "EXTRACT(DOW FROM (sh.hour_start AT TIME ZONE 'Asia/Bahrain')) NOT IN (5, 6)"
    )

    arrival_rows = db.execute(
        text(
            f"""
            SELECT
                sh.station_id::text AS station_id,
                fg.code AS fuel_grade,
                AVG(sh.arrivals_vehicles) AS mean_arrivals
            FROM fnp.station_hourly_grade sh
            JOIN fnp.fuel_grades fg ON fg.id = sh.fuel_grade_id
            WHERE sh.station_id = ANY(CAST(:sids AS uuid[]))
              AND EXTRACT(HOUR FROM (sh.hour_start AT TIME ZONE 'Asia/Bahrain')) = :target_hour
              AND {is_weekend_sql}
            GROUP BY sh.station_id, fg.code
            """
        ),
        {"sids": station_ids, "target_hour": target_hour},
    ).mappings().all()

    arrivals_map: dict[str, dict[str, float]] = {}
    for ar in arrival_rows:
        arrivals_map.setdefault(ar["station_id"], {})[ar["fuel_grade"]] = float(ar["mean_arrivals"])

    features: list[StationLoadFeature] = []
    green = amber = red = unstable = unavailable = 0

    for st in station_rows:
        sid_str = st["id"]
        pools = pools_by_station.get(sid_str, [])
        arr_by_grade = arrivals_map.get(sid_str, {})
        summary = evaluate_station_pools(pools, arr_by_grade, active_grade_filter=grade_filter)

        if summary.queue_state == "UNSTABLE":
            unstable += 1
        if summary.status == "GREEN":
            green += 1
        elif summary.status == "AMBER":
            amber += 1
        elif summary.status == "RED":
            red += 1
        else:
            unavailable += 1

        props = StationLoadProperties(
            station_id=sid_str,
            station_code=st["station_code"],
            name=st["display_name"],
            cluster=st["cluster_code"],
            governorate_code=st["governorate_code"],
            snapped_road_class=st["snapped_road_class"],
            snapped_road_name=st["snapped_road_name"],
            snap_offset_m=float(st["snap_offset_m"]) if st["snap_offset_m"] is not None else None,
            snap_confidence=float(st["snap_confidence"]) if st["snap_confidence"] is not None else None,
            limiting_pool_code=summary.limiting_pool_code,
            utilization=round(summary.utilization, 5) if summary.utilization is not None else None,
            utilization_pct=round(summary.utilization * 100.0, 2) if summary.utilization is not None else None,
            status=summary.status,
            arrival_rate_vehicles_per_hour=round(summary.total_arrival_rate_vehicles_per_hour, 3),
            service_capacity_vehicles_per_hour=round(summary.limiting_pool_capacity_vehicles_per_hour, 4),
            queue_state=summary.queue_state,
            wait_time_minutes=round(summary.wait_time_minutes, 3) if summary.wait_time_minutes is not None else None,
            pool_metrics=[pool_result_to_schema(p) for p in summary.pools],
            fuel_grade_metrics=summary_grades_to_schema(summary),
        )
        features.append(
            StationLoadFeature(
                geometry=GeoJSONPoint(coordinates=[float(st["lon"]), float(st["lat"])]),
                properties=props,
            )
        )

    return NetworkLoadResponse(
        meta=build_meta(
            db,
            scenario_id=sid,
            extra_assumptions={
                "selected_hour_local": target_hour,
                "selected_day_type": target_day_type,
                "fuel_grade_filter": grade_filter,
            },
        ),
        summary=NetworkLoadSummary(
            station_count=len(features),
            green_count=green,
            amber_count=amber,
            red_count=red,
            unstable_count=unstable,
            unavailable_count=unavailable,
            hour_local=target_hour,
            day_type=target_day_type,
            fuel_grade_filter=grade_filter,
        ),
        features=features,
    )
